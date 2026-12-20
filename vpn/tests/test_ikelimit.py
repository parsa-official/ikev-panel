"""The per-source-IP rate limit on new IKE connections (iptables raw table). Nothing here runs iptables."""
import shlex
from io import StringIO

from django.core.management import call_command
from django.urls import reverse

from vpn import ikelimit, prefs
from vpn.backend import BackendError
from vpn.models import PanelSettings, ServerInfo

from .base import Base

SPEC_FROM_THE_REQUIREMENT = (
    "iptables -t raw -I PREROUTING -p udp --dport 500 -m hashlimit --hashlimit-mode srcip --hashlimit-name ikevpanel-ike "
    "--hashlimit-above 12/minute --hashlimit-burst 24 -m comment --comment ikevpanel -j DROP"
)
# what `iptables -t raw -S PREROUTING` prints for it (iptables rewrites it: adds -m udp, "12/min", its own option order)
LISTED = ("-A PREROUTING -p udp -m udp --dport 500 -m hashlimit --hashlimit-above 12/min --hashlimit-mode srcip --hashlimit-burst 24 "
          "--hashlimit-name ikevpanel-ike -m comment --comment ikevpanel -j DROP")
BROOOG_OR_DOCKER = [
    "-A PREROUTING -d 172.17.0.2/32 ! -i docker0 -j DROP",
    "-A PREROUTING -p udp --dport 4500 -m comment --comment brooog-ikev2 -j ACCEPT",
    "-A PREROUTING -p udp --dport 500 -m comment --comment ikevpanel-web -j ACCEPT",  # a look-alike tag: not ours
]


class FakeIptables:
    """Just enough of iptables -t raw: -S, -C, -I, -D on one chain, with the rules kept as plain strings."""

    def __init__(self, rules=()):
        self.rules = list(rules)
        self.calls = []
        self.fail_insert = ""

    def __call__(self, args):
        self.calls.append(args)
        assert args[:3] == ["iptables", "-t", "raw"], args
        action = args[3]
        if action == "-S":
            return 0, "-P PREROUTING ACCEPT\n" + "".join(r + "\n" for r in self.rules)
        spec = " ".join(args[5:] if action == "-C" or action == "-D" else args[5:])
        if action == "-I":
            if self.fail_insert:
                return 2, self.fail_insert
            self.rules.insert(0, "-A PREROUTING " + spec)
            return 0, ""
        # -C / -D compare the same rule, ignoring how iptables prints it
        want = [r for r in self.rules if self._same(r, args[5:])]
        if not want:
            return 1, "iptables: Bad rule (does a matching rule exist in that chain?)."
        if action == "-D":
            self.rules.remove(want[0])
        return 0, ""

    @staticmethod
    def _same(listed, spec):
        listed_words = shlex.split(listed)[2:]
        # a rule we inserted ourselves is stored verbatim; one in iptables' own print format has the same numbers
        return listed_words == spec or ("--hashlimit-name" in listed_words and "--hashlimit-name" in spec
                                        and "ikevpanel" in listed_words and "ikevpanel" in spec
                                        and _number(listed_words, "--hashlimit-burst") == _number(spec, "--hashlimit-burst")
                                        and _rate(listed_words) == _rate(spec))


def _number(words, option):
    return words[words.index(option) + 1]


def _rate(words):
    return _number(words, "--hashlimit-above").replace("/min", "/minute").replace("/minuteute", "/minute")


class BuilderTests(Base):
    def test_the_insert_command_is_exactly_the_required_rule(self):
        self.assertEqual(" ".join(ikelimit.build("-I", 12, 24)), SPEC_FROM_THE_REQUIREMENT)

    def test_check_and_delete_use_the_same_rule(self):
        spec = ikelimit.build("-I", 30, 60)[5:]
        self.assertEqual(ikelimit.build("-C", 30, 60)[5:], spec)
        self.assertEqual(ikelimit.build("-D", 30, 60)[5:], spec)
        self.assertIn("30/minute", spec)
        self.assertEqual(spec[spec.index("--hashlimit-burst") + 1], "60")

    def test_the_rule_lives_in_the_raw_table_and_only_touches_ike(self):
        cmd = ikelimit.build("-I", 12, 24)
        self.assertEqual(cmd[:5], ["iptables", "-t", "raw", "-I", "PREROUTING"])
        self.assertEqual(cmd[cmd.index("--dport") + 1], "500")
        self.assertEqual(cmd[cmd.index("-p") + 1], "udp")
        self.assertEqual(cmd[-2:], ["-j", "DROP"])
        self.assertEqual(cmd[cmd.index("--comment") + 1], "ikevpanel")
        self.assertEqual(cmd[cmd.index("--hashlimit-mode") + 1], "srcip")

    def test_numbers_must_be_numbers_and_actions_are_a_closed_list(self):
        with self.assertRaises(ValueError):
            ikelimit.build("-A", 12, 24)
        with self.assertRaises(ValueError):
            ikelimit.build("-I", "12; rm -rf /", 24)
        self.assertEqual(ikelimit.build("-I", "12", "24"), ikelimit.build("-I", 12, 24))

    def test_only_our_tagged_rules_are_found(self):
        out = "-P PREROUTING ACCEPT\n" + "\n".join(BROOOG_OR_DOCKER + [LISTED]) + "\n"
        found = ikelimit.tagged_deletions(out)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][:5], ["iptables", "-t", "raw", "-D", "PREROUTING"])
        self.assertIn("--comment", found[0])
        self.assertEqual(ikelimit.tagged_deletions("-P PREROUTING ACCEPT\n" + "\n".join(BROOOG_OR_DOCKER)), [])


class SyncTests(Base):
    def test_adds_the_rule_once(self):
        ipt = FakeIptables()
        self.assertEqual(ikelimit.sync(ipt, True, 12, 24), "active")
        self.assertEqual(len(ipt.rules), 1)
        before = len(ipt.calls)
        self.assertEqual(ikelimit.sync(ipt, True, 12, 24), "active")  # nothing to do the second time
        self.assertEqual(len(ipt.rules), 1)
        self.assertFalse([c for c in ipt.calls[before:] if c[3] in ("-I", "-D")])

    def test_new_numbers_replace_the_old_rule(self):
        ipt = FakeIptables()
        ikelimit.sync(ipt, True, 12, 24)
        ikelimit.sync(ipt, True, 30, 50)
        self.assertEqual(len(ipt.rules), 1)
        self.assertIn("30/minute", ipt.rules[0])
        self.assertIn("--hashlimit-burst 50", ipt.rules[0])

    def test_turning_it_off_removes_only_our_rule(self):
        ipt = FakeIptables(BROOOG_OR_DOCKER)
        ikelimit.sync(ipt, True, 12, 24)
        self.assertEqual(len(ipt.rules), 4)
        self.assertEqual(ikelimit.sync(ipt, False, 12, 24), "off")
        self.assertEqual(ipt.rules, BROOOG_OR_DOCKER)  # exactly what was there before, in the same order

    def test_other_peoples_rules_are_never_touched(self):
        ipt = FakeIptables(BROOOG_OR_DOCKER)
        for enabled, rate in ((True, 12), (True, 40), (False, 40), (True, 12)):
            ikelimit.sync(ipt, enabled, rate, 24)
        for rule in BROOOG_OR_DOCKER:
            self.assertIn(rule, ipt.rules)
        deleted = [c for c in ipt.calls if c[3] == "-D"]
        self.assertTrue(all("ikevpanel" in c for c in deleted))
        self.assertFalse([c for c in ipt.calls if c[3] in ("-F", "-X", "-P", "-A")])  # never flushes a chain

    def test_duplicates_are_cleaned_up(self):
        ipt = FakeIptables([LISTED, LISTED])
        ikelimit.sync(ipt, True, 12, 24)
        self.assertEqual(len([r for r in ipt.rules if "ikevpanel" in r.split()]), 1)

    def test_remove_deletes_every_rule_we_made(self):
        ipt = FakeIptables(BROOOG_OR_DOCKER + [LISTED, LISTED])
        self.assertEqual(ikelimit.remove(ipt), 2)
        self.assertEqual(ipt.rules, BROOOG_OR_DOCKER)

    def test_a_missing_hashlimit_module_is_explained(self):
        ipt = FakeIptables()
        ipt.fail_insert = "iptables: No chain/target/match by that name. Couldn't load match `hashlimit'"
        with self.assertRaises(ikelimit.LimitError) as ctx:
            ikelimit.sync(ipt, True, 12, 24)
        self.assertIn("xt_hashlimit", str(ctx.exception))

    def test_a_failing_iptables_is_an_error_not_a_crash(self):
        with self.assertRaises(ikelimit.LimitError):
            ikelimit.sync(lambda args: (1, "iptables v1.8: Permission denied (you must be root)"), True, 12, 24)


class PanelIntegrationTests(Base):
    def raw_rules(self):
        return self.backend._load().get("raw_rules", [])

    def test_the_worker_installs_the_rule_and_reports_it(self):
        self.cycle()
        self.assertEqual(ServerInfo.get().ike_limit_state, "active")
        self.assertEqual(len(self.raw_rules()), 1)
        self.assertIn("12/minute", self.raw_rules()[0])
        page = self.client.get(reverse("settings"))
        self.assertContains(page, "Active: 12 new connections per minute per address, burst 24")

    def test_settings_change_numbers_and_turn_it_off_and_on(self):
        self.cycle()
        r = self.client.post(reverse("settings"), {"form": "ratelimit", "ike_limit_enabled": "on", "ike_limit_rate": "30", "ike_limit_burst": "60"})
        self.assertEqual(r.status_code, 302)
        self.cycle()
        self.assertEqual((len(self.raw_rules()), "30/minute" in self.raw_rules()[0], "--hashlimit-burst 60" in self.raw_rules()[0]), (1, True, True))
        self.client.post(reverse("settings"), {"form": "ratelimit", "ike_limit_rate": "30", "ike_limit_burst": "60"})  # box unchecked
        self.cycle()
        self.assertEqual((ServerInfo.get().ike_limit_state, self.raw_rules()), ("off", []))
        self.assertContains(self.client.get(reverse("settings")), "Off")
        self.client.post(reverse("settings"), {"form": "ratelimit", "ike_limit_enabled": "on", "ike_limit_rate": "12", "ike_limit_burst": "24"})
        self.cycle()
        self.assertEqual(ServerInfo.get().ike_limit_state, "active")

    def test_defaults(self):
        ps = PanelSettings.get()
        self.assertEqual((ps.ike_limit_enabled, ps.ike_limit_rate, ps.ike_limit_burst), (True, 12, 24))

    def test_bad_numbers_are_refused(self):
        for rate, burst in (("0", "24"), ("601", "24"), ("12", "0"), ("12", "1001"), ("x", "24")):
            r = self.client.post(reverse("settings"), {"form": "ratelimit", "ike_limit_enabled": "on", "ike_limit_rate": rate, "ike_limit_burst": burst})
            self.assertEqual(r.status_code, 200, (rate, burst))
        self.assertEqual(PanelSettings.get().ike_limit_rate, 12)

    def test_an_error_is_shown_on_the_settings_page_and_does_not_stop_the_worker(self):
        def broken(enabled, rate, burst):
            raise BackendError("IKE rate limit: Couldn't load match `hashlimit' (the kernel module xt_hashlimit may be missing)")

        self.backend.ike_limit_sync = broken
        self.cycle()
        info = ServerInfo.get()
        self.assertEqual(info.ike_limit_state, "error")
        self.assertIn("xt_hashlimit", info.ike_limit_error)
        page = self.client.get(reverse("settings"))
        self.assertContains(page, "Error:")
        self.assertContains(page, "xt_hashlimit")
        self.assertTrue(ServerInfo.get().updated_at)  # the rest of the cycle still ran

    def test_brooogs_own_rules_survive_the_whole_flow(self):
        state = self.backend._load()
        state["raw_rules"] = [r[len("-A PREROUTING "):] for r in BROOOG_OR_DOCKER]
        self.backend._save(state)
        self.cycle()
        self.client.post(reverse("settings"), {"form": "ratelimit", "ike_limit_rate": "30", "ike_limit_burst": "60"})
        self.cycle()
        remaining = self.raw_rules()
        self.assertEqual(sorted(remaining), sorted(r[len("-A PREROUTING "):] for r in BROOOG_OR_DOCKER))

    def test_management_command(self):
        out = StringIO()
        call_command("ike_limit", "print", stdout=out)
        self.assertIn(SPEC_FROM_THE_REQUIREMENT, out.getvalue())
        out = StringIO()
        call_command("ike_limit", "apply", stdout=out)
        self.assertIn("rate limit is active", out.getvalue())
        self.assertEqual(len(self.raw_rules()), 1)
        call_command("ike_limit", "apply", stdout=StringIO())
        self.assertEqual(len(self.raw_rules()), 1)  # at boot or by hand, running it twice is harmless
        out = StringIO()
        call_command("ike_limit", "remove", stdout=out)
        self.assertIn("removed 1 rule", out.getvalue())
        self.assertEqual(self.raw_rules(), [])
        out = StringIO()
        call_command("ike_limit", "status", stdout=out)
        self.assertIn("ON, 12 new connections/minute", out.getvalue())

    def test_the_command_follows_the_settings_even_at_boot(self):
        PanelSettings.objects.update_or_create(pk=1, defaults={"ike_limit_enabled": False})
        prefs.invalidate()
        out = StringIO()
        call_command("ike_limit", "apply", stdout=out)
        self.assertIn("rate limit is off", out.getvalue())
        self.assertEqual(self.raw_rules(), [])


class RealIptablesTests(Base):
    """The same code against the REAL iptables, inside a throw-away user + network namespace (`unshare -Urn`), where an
    unprivileged user is "root" of a private, empty firewall. Skipped where that is not allowed."""

    SCRIPT = r'''
import json, subprocess, sys
sys.path.insert(0, %(root)r)
from vpn import ikelimit

def run(args):
    p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return p.returncode, p.stdout.decode()

def raw():
    return run(["iptables", "-t", "raw", "-S", "PREROUTING"])[1]

def is_ours(line):
    return "--comment ikevpanel " in line + " "

def ours(text):
    return [l for l in text.splitlines() if is_ours(l)]

out = {}
# other people's rules, which must never change
for rule in (["-d", "172.17.0.2/32", "!", "-i", "docker0", "-j", "DROP"],
             ["-p", "udp", "--dport", "4500", "-m", "comment", "--comment", "brooog-ikev2", "-j", "ACCEPT"],
             ["-p", "udp", "--dport", "500", "-m", "comment", "--comment", "ikevpanel-web", "-j", "ACCEPT"]):
    assert run(["iptables", "-t", "raw", "-A", "PREROUTING"] + rule)[0] == 0
foreign_before = [l for l in raw().splitlines() if l.startswith("-A") and not is_ours(l)]
out["on"] = ikelimit.sync(run, True, 12, 24)
out["after_on"] = ours(raw())
snapshot = raw()
out["again"] = ikelimit.sync(run, True, 12, 24)
out["unchanged"] = raw() == snapshot
out["new_numbers"] = ikelimit.sync(run, True, 30, 50)
out["after_new"] = ours(raw())
out["off"] = ikelimit.sync(run, False, 30, 50)
out["after_off"] = ours(raw())
out["foreign_same"] = [l for l in raw().splitlines() if l.startswith("-A")] == foreign_before
ikelimit.sync(run, True, 12, 24)
out["removed"] = ikelimit.remove(run)
out["after_remove"] = ours(raw())
out["foreign_same_after_remove"] = [l for l in raw().splitlines() if l.startswith("-A")] == foreign_before
print(json.dumps(out))
'''

    def test_against_real_iptables(self):
        import json
        import shutil
        import subprocess
        import sys

        from django.conf import settings

        if not (shutil.which("unshare") and shutil.which("iptables")):
            self.skipTest("unshare or iptables is not installed")
        probe = subprocess.run(["unshare", "-Urn", "iptables", "-t", "raw", "-S"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if probe.returncode != 0:
            self.skipTest("an unprivileged network namespace with iptables is not available here: %s" % probe.stdout.decode()[:80])
        code = self.SCRIPT % {"root": str(settings.BASE_DIR)}
        proc = subprocess.run(["unshare", "-Urn", sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        r = json.loads(proc.stdout.decode().strip().splitlines()[-1])
        self.assertEqual((r["on"], len(r["after_on"])), ("active", 1))
        self.assertIn("12/min", r["after_on"][0])
        self.assertIn("--hashlimit-burst 24", r["after_on"][0])
        self.assertIn("--dport 500", r["after_on"][0])
        self.assertIn("-j DROP", r["after_on"][0])
        self.assertEqual((r["again"], r["unchanged"]), ("active", True))  # a second run changes nothing at all
        self.assertEqual(len(r["after_new"]), 1)
        self.assertIn("30/min", r["after_new"][0])
        self.assertIn("--hashlimit-burst 50", r["after_new"][0])
        self.assertEqual((r["off"], r["after_off"], r["foreign_same"]), ("off", [], True))
        self.assertEqual((r["removed"], r["after_remove"], r["foreign_same_after_remove"]), (1, [], True))
