"""Per-source-address rate limit on NEW IKE connections, to slow down password guessing.

The rule goes in the iptables RAW table (PREROUTING), so brooog's own filter rules and their order cannot affect it:

    iptables -t raw -I PREROUTING -p udp --dport 500 -m hashlimit --hashlimit-mode srcip \\
        --hashlimit-name ikevpanel-ike --hashlimit-above <N>/minute --hashlimit-burst <B> \\
        -m comment --comment ikevpanel -j DROP

Only rules tagged with the comment "ikevpanel" in raw/PREROUTING are ever read, added or removed here. brooog's
rules (and Docker's) are never touched.

`sync` is written against a tiny runner, `run(args) -> (returncode, output)`, so the same logic drives the real
iptables, the fake backend, and the tests.
"""
import shlex

TABLE = "raw"
CHAIN = "PREROUTING"
HASHLIMIT_NAME = "ikevpanel-ike"
COMMENT = "ikevpanel"
IKE_PORT = "500"


def rule_spec(rate, burst):
    """The match and target of the rule (everything after the chain name)."""
    return [
        "-p", "udp", "--dport", IKE_PORT,
        "-m", "hashlimit", "--hashlimit-mode", "srcip", "--hashlimit-name", HASHLIMIT_NAME,
        "--hashlimit-above", "%d/minute" % int(rate), "--hashlimit-burst", str(int(burst)),
        "-m", "comment", "--comment", COMMENT,
        "-j", "DROP",
    ]


def build(action, rate, burst):
    """The iptables command for one action: "-C" (does it exist?), "-D" (delete) or "-I" (insert at the top)."""
    if action not in ("-C", "-D", "-I"):
        raise ValueError("unsupported action %r" % action)
    return ["iptables", "-t", TABLE, action, CHAIN] + rule_spec(rate, burst)


def list_command():
    return ["iptables", "-t", TABLE, "-S", CHAIN]


def tagged_deletions(output):
    """From `iptables -t raw -S PREROUTING`: the delete command of every rule we made (comment "ikevpanel")."""
    commands = []
    for line in output.splitlines():
        try:
            words = shlex.split(line)
        except ValueError:
            continue
        if words[:2] != ["-A", CHAIN]:
            continue
        for i, word in enumerate(words[:-1]):
            if word == "--comment" and words[i + 1] == COMMENT:
                commands.append(["iptables", "-t", TABLE, "-D", CHAIN] + words[2:])
                break
    return commands


class LimitError(Exception):
    pass


def remove(run):
    """Delete every rule we made. Returns how many."""
    rc, out = run(list_command())
    if rc != 0:
        raise LimitError(out.strip() or "could not list the raw table")
    removed = 0
    for command in tagged_deletions(out):
        rc, out = run(command)
        if rc != 0:
            raise LimitError(out.strip() or "could not delete a rule")
        removed += 1
    return removed


def sync(run, enabled, rate, burst):
    """Make the raw table match the settings. Returns "active" or "off"; raises LimitError."""
    rc, out = run(list_command())
    if rc != 0:
        raise LimitError(out.strip() or "could not list the raw table")
    ours = tagged_deletions(out)
    if not enabled:
        for command in ours:
            run(command)
        return "off"
    if len(ours) == 1 and run(build("-C", rate, burst))[0] == 0:
        return "active"  # exactly our rule with the current numbers: nothing to do
    for command in ours:  # old numbers, or a duplicate: start clean
        run(command)
    rc, out = run(build("-I", rate, burst))
    if rc != 0:
        hint = " (the kernel module xt_hashlimit may be missing)" if "hashlimit" in out.lower() else ""
        raise LimitError((out.strip() or "iptables refused the rule") + hint)
    return "active"
