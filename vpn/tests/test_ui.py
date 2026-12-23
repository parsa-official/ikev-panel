"""Part A: pages, htmx partials, quick actions, settings, PWA, access control."""
import importlib
import json
import re
import socket
import struct
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
from django.test import override_settings
from django.urls import clear_url_caches, reverse
from django.utils import timezone

from vpn import hostctl, prefs
from vpn.models import GB, PanelRequest, PanelSettings, VPNUser

from .base import HTMX, S, Base


class PageTests(Base):
    def test_every_admin_page_renders(self):
        u = self.make("ali", "both")
        self.cycle()
        for name, args in (("dashboard", []), ("users", []), ("users_list", []), ("status", []), ("settings", []), ("live", []),
                           ("psk", []), ("user_create", []), ("bulk_create", []), ("user_detail", [u.pk])):
            r = self.client.get(reverse(name, args=args))
            self.assertEqual(r.status_code, 200, name)
        for name, args in (("user_create", []), ("user_delivery", [u.pk])):
            self.assertEqual(self.client.get(reverse(name, args=args), **HTMX).status_code, 200, name)

    def test_base_layout_has_both_navs_the_fab_and_the_theme_toggle(self):
        r = self.client.get(reverse("dashboard"))
        for needle in ("bottomnav", 'class="fab"', "data-theme-toggle", 'id="sheet-body"', "htmx.min.js", "panel.js", "manifest.webmanifest",
                       "Live connections", "Settings", "Dashboard", "Users"):
            self.assertContains(r, needle)

    def test_server_status_cards(self):
        r = self.client.get(reverse("status"))
        self.assertContains(r, "gauge")
        self.assertContains(r, "CPU")
        self.assertContains(r, "RAM")
        self.assertContains(r, "Swap")
        self.assertContains(r, "Disk")
        self.assertContains(r, "strongSwan")
        self.assertContains(r, "VPN connections")
        self.assertContains(r, "whole server")  # the note: numbers are for the whole server
        self.assertContains(r, "every 3s [!document.hidden]")  # polls only while the tab is visible
        ctx = r.context
        self.assertTrue(0 <= ctx["s"]["cpu_percent"] <= 100)
        self.assertGreater(ctx["s"]["mem_total"], 0)
        self.assertGreater(ctx["s"]["disk_total"], 0)
        self.assertEqual(self.client.get(reverse("dashboard")).context["levels"].keys(), {"cpu", "mem", "swap", "disk"})

    def test_sysstat_levels_and_rates(self):
        from vpn import sysstat

        self.assertEqual([sysstat.level(x) for x in (10, 70, 89.9, 90, 100)], ["ok", "warn", "warn", "bad", "bad"])
        a = sysstat.snapshot(max_age=0)
        b = sysstat.snapshot(max_age=0)
        self.assertGreaterEqual(b["rx_total"], a["rx_total"])
        self.assertGreaterEqual(b["rx_speed"], 0)
        self.assertEqual(sysstat.snapshot(max_age=60), sysstat.snapshot(max_age=60))  # cached between polls

    def test_users_filter_tabs(self):
        self.make("a", "eap")
        self.make("b", "cert")
        self.make("c", "both")
        for f, expect in (("all", 3), ("eap", 2), ("cert", 2)):
            self.assertEqual(len(self.client.get(reverse("users"), {"f": f}).context["users"]), expect, f)
        self.assertEqual(len(self.client.get(reverse("users"), {"q": "b"}).context["users"]), 1)

    def test_filter_tab_for_a_method_that_is_off_is_hidden(self):
        self.backend.configure_server(auth=["eap", "psk"])
        self.cycle()
        keys = [k for k, _ in self.client.get(reverse("users")).context["filters"]]
        self.assertIn("eap", keys)
        self.assertNotIn("cert", keys)
        self.make("b", "cert")  # ...unless somebody still has that login
        self.assertIn("cert", [k for k, _ in self.client.get(reverse("users")).context["filters"]])


class HtmxFlowTests(Base):
    def test_create_in_the_sheet_returns_the_delivery_card_and_a_toast(self):
        r = self.client.post(reverse("user_create"), {
            "login_type": "both", "username": "ali", "password": "", "days": "30", "traffic_gb": "10", "max_devices": "",
            "reset_interval": "none", "note": ""}, **HTMX)
        self.assertEqual(r.status_code, 200)
        self.assertTemplateUsed(r, "vpn/_delivery_sheet.html")
        self.assertContains(r, "User created")
        for tab in ("pane-apple", "pane-android", "pane-windows"):
            self.assertContains(r, tab)
        self.assertContains(r, "Copy the full message")
        trigger = r["HX-Trigger"]
        self.assertTrue(trigger.isascii())  # headers cannot carry raw Persian; it is JSON-escaped
        data = json.loads(trigger)
        self.assertTrue(data["usersChanged"])
        self.assertIn("ali", data["toast"]["message"])
        self.assertEqual(VPNUser.objects.get().username, "ali")

    def test_create_errors_stay_in_the_sheet(self):
        r = self.client.post(reverse("user_create"), {"login_type": "eap", "username": "bad name"}, **HTMX)
        self.assertEqual(r.status_code, 200)
        self.assertTemplateUsed(r, "vpn/_create_sheet.html")
        self.assertContains(r, "bad name")
        self.assertFalse(VPNUser.objects.exists())
        self.assertNotIn("HX-Trigger", r)

    def test_quick_actions_return_the_list_and_a_toast(self):
        u = self.make("ali", "eap", traffic_limit=10 * GB, used_bytes=3 * GB, expires_at=timezone.now() + timezone.timedelta(days=5))
        days_before = u.days_left

        def act(action, **extra):
            return self.client.post(reverse("user_quick", args=[u.pk, action]), extra, **HTMX)

        r = act("extend30")
        self.assertTemplateUsed(r, "vpn/_user_list.html")
        self.assertIn("toast", json.loads(r["HX-Trigger"]))
        self.assertEqual(self.get("ali").days_left, days_before + 30)
        act("traffic10")
        self.assertEqual(self.get("ali").traffic_limit, 20 * GB)
        act("traffic50")
        self.assertEqual(self.get("ali").traffic_limit, 70 * GB)
        act("reset_usage")
        self.assertEqual(self.get("ali").used_bytes, 0)
        act("toggle")
        self.assertEqual(self.get("ali").status, S.DISABLED)
        act("toggle")
        self.assertEqual(self.get("ali").status, S.ACTIVE)
        self.assertEqual(self.client.post(reverse("user_quick", args=[u.pk, "explode"]), **HTMX).status_code, 404)
        # without htmx the same URL redirects instead of returning a fragment
        self.assertEqual(self.client.post(reverse("user_quick", args=[u.pk, "extend30"])).status_code, 302)

    def test_more_traffic_brings_a_quota_user_back(self):
        u = self.make("ali", "eap", traffic_limit=1 * GB, used_bytes=2 * GB, status=S.QUOTA)
        self.client.post(reverse("user_quick", args=[u.pk, "traffic10"]), **HTMX)
        self.assertEqual(self.get("ali").status, S.ACTIVE)
        self.client.post(reverse("user_quick", args=[u.pk, "reset_usage"]), **HTMX)

    def test_unlimited_traffic_gets_a_warning_not_a_change(self):
        u = self.make("ali", "eap")
        r = self.client.post(reverse("user_quick", args=[u.pk, "traffic10"]), **HTMX)
        self.assertEqual(json.loads(r["HX-Trigger"])["toast"]["level"], "warn")
        self.assertIsNone(self.get("ali").traffic_limit)

    def test_delete_from_the_list(self):
        u = self.make("ali", "eap")
        r = self.client.post(reverse("user_delete", args=[u.pk]), {"from": "list"}, **HTMX)
        self.assertTemplateUsed(r, "vpn/_user_list.html")
        self.assertEqual(self.get("ali").status, S.DELETING)
        self.assertNotContains(r, "ali</a>")

    def test_list_keeps_the_filter_after_an_action(self):
        a = self.make("aaa", "eap")
        self.make("bbb", "cert")
        r = self.client.post(reverse("user_quick", args=[a.pk, "extend30"]), {"f": "eap", "q": "a"}, **HTMX)
        self.assertEqual([u.username for u in r.context["users"]], ["aaa"])
        self.assertContains(r, 'name="f" value="eap"')

    def test_list_marks_logins_state_and_devices(self):
        self.make("ali", "both", max_devices=3, online=2)
        self.make("bob", "eap", last_seen=None)
        page = self.client.get(reverse("users"))
        self.assertContains(page, "📱")
        self.assertContains(page, "🤖")
        self.assertContains(page, "2 of 3 devices")
        self.assertContains(page, "Not connected yet")
        self.assertContains(page, "ucard")  # phone cards are in the page too
        self.assertContains(page, "hx-confirm")  # delete asks first

    def test_delivery_tabs_follow_the_logins(self):
        eap, cert, both = self.make("e", "eap"), self.make("c", "cert"), self.make("b", "both")
        self.cycle()
        card = lambda u: self.client.get(reverse("user_delivery", args=[u.pk]), **HTMX)
        r = card(eap)
        self.assertEqual([t["key"] for t in r.context["d"]["tabs"]], ["apple", "android", "windows"])
        self.assertContains(r, "ca.pem")  # Android with the password login needs the CA file
        r = card(cert)
        self.assertEqual([t["key"] for t in r.context["d"]["tabs"]], ["android"])
        self.assertContains(r, "c.p12")
        self.assertNotContains(r, "ca.cer")
        r = card(both)
        self.assertEqual([t["key"] for t in r.context["d"]["tabs"]], ["apple", "android", "windows"])
        self.assertContains(r, "b.p12")
        self.assertNotContains(r, "ca.pem")  # the .p12 already holds the CA

    def test_android_card_polls_until_the_file_exists(self):
        u = self.make("ali", "cert")
        r = self.client.get(reverse("user_delivery", args=[u.pk]), **HTMX)
        self.assertContains(r, "every 4s")
        self.assertContains(r, "being made")
        self.cycle()
        r = self.client.get(reverse("user_delivery", args=[u.pk]) + "?part=card", **HTMX)
        self.assertNotContains(r, "every 4s")
        self.assertContains(r, "ali.p12")
        self.assertTemplateNotUsed(r, "vpn/_delivery_sheet.html")

    def test_full_text_has_everything_and_the_customer_link(self):
        u = self.make("ali", "both")
        self.cycle()
        d = self.client.get(reverse("user_delivery", args=[self.get("ali").pk]), **HTMX).context["d"]
        text = d["full_text"]
        # since v2.2 the .p12 and its password are on the setup page (/i/<token>), not in the message
        for needle in ("ali", "Abcdefgh1234", "vpn.example.test", "/i/%s?lang=" % u.token):
            self.assertIn(needle, text)
        self.assertTrue(text.startswith("🔐 Account – ali"))

    def test_ca_files_only_with_own_ca(self):
        self.backend.configure_server(cert_type="letsencrypt")
        u = self.make("ali", "eap")
        self.cycle()
        d = self.client.get(reverse("user_delivery", args=[u.pk]), **HTMX).context["d"]
        files = [f["name"] for t in d["tabs"] for f in t["files"]]
        self.assertNotIn("ca.mobileconfig", files)
        self.assertNotIn("ca.pem", files)
        self.assertNotIn("ca.cer", files)
        self.assertIn("windows-setup.ps1", files)

    def test_downloads_are_whitelisted(self):
        u = self.make("phone1", "cert")
        self.make("ali", "eap")
        self.cycle()
        pk = self.get("phone1").pk
        r = self.client.get(reverse("cert_download", args=[pk, "phone1.p12"]))
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "application/x-pkcs12"))
        self.assertIn("attachment", r["Content-Disposition"])
        for bad in ("ali.p12", "phone1.exe", "..%2Fclient%2Fca.pem", "phone1.p12.bak", "phone1.mobileconfig"):
            self.assertEqual(self.client.get(reverse("cert_download", args=[pk, bad])).status_code, 404, bad)
        self.assertEqual(self.client.get("/legacy/users/%d/files/../../client/ca.pem" % pk).status_code, 404)
        self.assertEqual(self.client.get(reverse("cert_download", args=[self.get("ali").pk, "ali.p12"])).status_code, 404)
        for name, ctype in (("ca.pem", "application/x-pem-file"), ("ca.cer", "application/pkix-cert"),
                            ("ca.mobileconfig", "application/x-apple-aspen-config"), ("windows-setup.ps1", "text/plain; charset=utf-8")):
            r = self.client.get(reverse("client_download", args=[name]))
            self.assertEqual((r.status_code, r["Content-Type"]), (200, ctype), name)
        for bad in ("passwd", "..%2Fdb.sqlite3", "phone1.p12", "ca.pem.bak"):
            self.assertEqual(self.client.get("/legacy/client/" + bad).status_code, 404, bad)


class SettingsTests(Base):
    def test_change_admin_account(self):
        url = reverse("settings")
        base = {"form": "account", "username": "boss", "current_password": "x" * 12, "new_password": "", "new_password2": ""}
        wrong = self.client.post(url, dict(base, current_password="nope"))
        self.assertEqual(wrong.status_code, 200)
        self.assertContains(wrong, "current password is wrong")
        self.assertEqual(User.objects.get().username, "admin")
        weak = self.client.post(url, dict(base, new_password="123", new_password2="123"))
        self.assertEqual(weak.status_code, 200)
        mismatch = self.client.post(url, dict(base, new_password="Str0ng-new-pass", new_password2="different-one-x"))
        self.assertContains(mismatch, "do not match")
        self.assertTrue(User.objects.get().check_password("x" * 12))

        ok = self.client.post(url, dict(base, new_password="Str0ng-new-pass", new_password2="Str0ng-new-pass"))
        self.assertEqual(ok.status_code, 302)
        admin = User.objects.get()
        self.assertEqual(admin.username, "boss")
        self.assertTrue(admin.check_password("Str0ng-new-pass"))
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)  # still signed in
        self.client.logout()
        self.assertTrue(self.client.login(username="boss", password="Str0ng-new-pass"))

    def test_username_only_change_keeps_the_password(self):
        self.client.post(reverse("settings"), {"form": "account", "username": "boss", "current_password": "x" * 12, "new_password": "", "new_password2": ""})
        self.assertTrue(User.objects.get().check_password("x" * 12))

    def test_access_request_validation(self):
        def post(port, address=""):
            return self.client.post(reverse("settings"), {"form": "access", "port": str(port), "address": address})

        for port in (80, 443, 3000, 22, 500, 4500):
            self.assertContains(post(port), "reserved", msg_prefix=str(port))
        for port in (0, 1023, 70000):
            self.assertEqual(post(port).status_code, 200)
        with socket.socket() as busy:  # a real listener: the page must notice
            busy.bind(("127.0.0.1", 0))
            busy.listen(1)
            self.assertContains(post(busy.getsockname()[1]), "already used by another program")
        for bad in ("http://x.com", "x.com:8090", "bad host"):
            self.assertContains(post(8443, bad), "without http")
        self.assertEqual(PanelRequest.objects.count(), 0)

        ok = post(8443, "Panel.Example.org")
        self.assertEqual(ok.status_code, 302)
        req = PanelRequest.objects.get()
        self.assertEqual((req.port, req.address, req.state), (8443, "panel.example.org", "pending"))
        post(9443)  # a newer request replaces the one still waiting
        self.assertEqual([r.port for r in PanelRequest.objects.all()], [9443])

    def test_page_shows_the_new_url_before_applying(self):
        r = self.client.get(reverse("settings"))
        self.assertContains(r, 'id="new-url"')
        self.assertContains(r, 'id="access-form"')
        self.assertContains(r, "data-scheme=")
        js = (Path(settings.BASE_DIR) / "vpn/static/vpn/panel.js").read_text()
        self.assertIn("window.confirm", js)
        self.assertIn("new-url", js)

    def test_worker_applies_an_access_change(self):
        env = settings.PANEL_ENV_FILE
        env.write_text("DJANGO_SECRET_KEY=abc\nPANEL_BIND=0.0.0.0:8090\nDJANGO_ALLOWED_HOSTS=80.253.255.177,127.0.0.1,localhost\n"
                       "DJANGO_CSRF_TRUSTED_ORIGINS=https://80.253.255.177:8090\nPANEL_HTTPS=1\nKEEP=me\n")
        self.client.post(reverse("settings"), {"form": "access", "port": "8443", "address": "panel.example.org"})
        self.cycle()
        _l, v = hostctl.read_env(env)
        self.assertEqual(v["PANEL_BIND"], "0.0.0.0:8443")
        self.assertEqual(v["DJANGO_ALLOWED_HOSTS"], "panel.example.org,80.253.255.177,127.0.0.1,localhost")
        self.assertEqual(v["DJANGO_CSRF_TRUSTED_ORIGINS"], "https://panel.example.org:8443,https://80.253.255.177:8443")
        self.assertEqual((v["KEEP"], v["DJANGO_SECRET_KEY"], v["PANEL_HTTPS"]), ("me", "abc", "1"))
        req = PanelRequest.objects.get()
        self.assertEqual((req.state, req.message), ("done", "https://panel.example.org:8443"))
        self.assertEqual(self.server()["web_restarts"], 1)  # the web unit is restarted once, after the change
        self.assertEqual(PanelSettings.get().public_url, "https://panel.example.org:8443")
        self.cycle()
        self.assertEqual(self.server()["web_restarts"], 1)  # nothing pending: no second restart

    def test_worker_refuses_a_bad_request_and_changes_nothing(self):
        env = settings.PANEL_ENV_FILE
        env.write_text("PANEL_BIND=0.0.0.0:8090\n")
        PanelRequest.objects.create(port=80, address="x.example.org")  # a forged row: the worker checks again
        PanelRequest.objects.create(port=8443, address="http://evil")
        self.cycle()
        self.assertEqual(env.read_text(), "PANEL_BIND=0.0.0.0:8090\n")
        self.assertEqual(sorted(PanelRequest.objects.values_list("state", flat=True)), ["failed", "failed"])
        self.assertNotIn("web_restarts", self.server())

    def test_defaults_prefill_the_create_sheet(self):
        r = self.client.post(reverse("settings"), {
            "form": "defaults", "default_login": "eap", "default_days": "45", "default_gb": "25", "default_devices": "2",
            "days_presets": "3, 14,90", "gb_presets": "5,15", "username_prefix": "user", "username_digits": "2",
            "first_use_default": "on", "numeric_passwords": "on", "password_length": "6"})
        self.assertEqual(r.status_code, 302)
        sheet = self.client.get(reverse("user_create"), **HTMX)
        init = sheet.context["form"].initial
        self.assertEqual((init["login_type"], init["days"], init["max_devices"]), ("eap", 45, 2))
        self.assertEqual(str(init["traffic_gb"]), "25.00")
        for chip in ('data-value="3"', 'data-value="14"', 'data-value="90"', 'data-value="5"', 'data-value="15"'):
            self.assertContains(sheet, chip)
        self.assertNotContains(sheet, 'data-value="60"')
        self.assertContains(sheet, 'data-value=""')  # the “No expiry” / “Unlimited” chips
        for bad in ({"days_presets": "a,b"}, {"gb_presets": "1,2,3,4,5,6,7,8,9"}):
            data = {"form": "defaults", "default_login": "both", "days_presets": "7", "gb_presets": "10", "username_prefix": "user",
                    "username_digits": "2", "password_length": "6"}
            data.update(bad)
            self.assertEqual(self.client.post(reverse("settings"), data).status_code, 200)

    def test_default_login_falls_back_when_cert_is_off(self):
        PanelSettings.objects.update_or_create(pk=1, defaults={"default_login": "both"})
        prefs.invalidate()
        self.backend.configure_server(auth=["eap", "psk"])
        self.cycle()
        sheet = self.client.get(reverse("user_create"), **HTMX)
        self.assertEqual(sheet.context["form"].initial["login_type"], "eap")

    def test_display_settings(self):
        u = self.make("ali", "eap", expires_at=timezone.now() + timezone.timedelta(days=3))
        page = lambda: self.client.get(reverse("user_detail", args=[u.pk])).content.decode()
        self.assertRegex(page(), r"\d{4}-\d{2}-\d{2}")  # English: Gregorian with Western digits, even though Jalali is on
        r = self.client.post(reverse("settings"), {"form": "display", "time_zone": "UTC", "public_url": ""})  # jalali box unchecked
        self.assertEqual(r.status_code, 302)
        self.assertFalse(PanelSettings.get().jalali)
        self.assertEqual(str(prefs.tzinfo()), "UTC")
        for bad in ({"time_zone": "Mars/Base"}, {"time_zone": "UTC", "public_url": "ftp://x"}, {"time_zone": "UTC", "public_url": "https://x.com/path"}):
            self.assertEqual(self.client.post(reverse("settings"), dict({"form": "display", "jalali": "on"}, **bad)).status_code, 200)
        self.assertEqual(self.client.post(reverse("settings"), {"form": "display", "jalali": "on", "time_zone": "Asia/Tehran",
                                                                 "public_url": "https://v.example.org:8090/"}).status_code, 302)
        self.assertEqual(PanelSettings.get().public_url, "https://v.example.org:8090")  # trailing slash dropped


class PwaTests(Base):
    def test_manifest(self):
        r = self.client.get(reverse("manifest"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("manifest+json", r["Content-Type"])
        data = json.loads(r.content)
        self.assertEqual((data["display"], data["dir"], data["lang"]), ("standalone", "ltr", "en"))  # English is the default
        self.assertEqual((data["start_url"], data["scope"]), (reverse("dashboard"), reverse("dashboard")))
        sizes = {i["sizes"] for i in data["icons"]}
        self.assertEqual(sizes, {"192x192", "512x512"})
        self.assertTrue(any(i.get("purpose") == "maskable" for i in data["icons"]))
        for icon in data["icons"]:
            path = finders.find(icon["src"].replace(settings.STATIC_URL, "", 1).lstrip("/"))
            self.assertTrue(path, icon["src"])
            with open(path, "rb") as fh:
                head = fh.read(24)
            self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n")
            w, h = struct.unpack(">II", head[16:24])
            self.assertEqual("%dx%d" % (w, h), icon["sizes"])

    def test_service_worker_caches_only_static_files(self):
        r = self.client.get(reverse("sw"))
        self.assertIn("javascript", r["Content-Type"])
        self.assertEqual(r["Service-Worker-Allowed"], reverse("dashboard"))
        body = r.content.decode()
        self.assertIn(json.dumps(settings.STATIC_URL if settings.STATIC_URL.startswith("/") else "/" + settings.STATIC_URL), body)
        self.assertIn("startsWith(STATIC)", body)  # anything else is left to the network
        self.assertIn("e.request.method !== 'GET'", body)
        self.assertNotIn("/live", body)
        self.assertNotIn("/s/", body)

    def test_apple_touch_icon_and_manifest_link_in_pages(self):
        r = self.client.get(reverse("dashboard"))
        self.assertContains(r, 'rel="manifest"')
        self.assertContains(r, "apple-touch-icon")
        self.assertContains(r, 'data-sw="%s"' % reverse("sw"))

    def test_nothing_comes_from_a_cdn(self):
        root = Path(settings.BASE_DIR) / "vpn"
        pattern = re.compile(r"https?://(?!www\.w3\.org|www\.apple\.com|localhost|127\.0\.0\.1|example|brooog\.com)([\w.-]+)", re.I)
        found = []
        for path in list(root.glob("templates/**/*.html")) + [root / "static/vpn/panel.css", root / "static/vpn/panel.js"]:
            for m in pattern.finditer(path.read_text(errors="replace")):
                found.append((path.name, m.group(0)))
        self.assertEqual(found, [])
        for name in ("htmx.min.js", "panel.js", "panel.css", "Vazirmatn.woff2"):
            self.assertTrue(finders.find("vpn/" + name), name)


class AccessTests(Base):
    def test_everything_in_the_admin_area_needs_a_login(self):
        u = self.make("ali", "both")
        self.cycle()
        self.backend.add_unmanaged("eap", "vpnuser", "PwFromInstall1")
        self.cycle()
        from vpn.models import UnmanagedLogin

        row = UnmanagedLogin.objects.get().pk
        self.client.logout()
        gets = [reverse(n) for n in ("dashboard", "status", "users", "users_list", "user_create", "bulk_create", "live", "psk", "settings")]
        gets += [reverse("user_detail", args=[u.pk]), reverse("user_delivery", args=[u.pk]), reverse("cert_download", args=[u.pk, "ali.p12"]),
                 reverse("client_download", args=["ca.pem"]), reverse("bulk_result", args=["abcdef12"])]
        for url in gets:
            r = self.client.get(url, **HTMX)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/login/", r["Location"])
        posts = [reverse("psk_regenerate"), reverse("live_disconnect"), reverse("unmanaged_import", args=[row]), reverse("user_delete", args=[u.pk]),
                 reverse("user_quick", args=[u.pk, "extend30"]), reverse("user_token_regenerate", args=[u.pk]), reverse("settings"), reverse("user_create")]
        for url in posts:
            r = self.client.post(url, {"ike_id": "1", "started": "1", "form": "account"}, **HTMX)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/login/", r["Location"])
        self.assertFalse(VPNUser.objects.filter(username="vpnuser").exists())
        # the PWA manifest and service worker are public on purpose: a browser fetches the manifest without cookies,
        # and neither holds anything secret (icons, a name, the path of /static/)
        self.assertEqual(self.client.get(reverse("manifest")).status_code, 200)
        self.assertEqual(self.client.get(reverse("sw")).status_code, 200)
        self.assertEqual(self.get("ali").token, u.token)
        self.assertEqual(PanelRequest.objects.count(), 0)

    def test_csrf_is_enforced_on_post(self):
        from django.test import Client

        strict = Client(enforce_csrf_checks=True)
        strict.login(username="admin", password="x" * 12)
        u = self.make("ali", "eap")
        self.assertEqual(strict.post(reverse("user_quick", args=[u.pk, "toggle"])).status_code, 403)
        self.assertEqual(self.get("ali").status, S.ACTIVE)

    def test_customer_pages_are_public_but_the_login_page_is_the_only_admin_page_without_login(self):
        u = self.make("ali", "eap")
        self.client.logout()
        self.assertEqual(self.client.get(reverse("customer", args=[u.token])).status_code, 200)
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)

    def test_admin_area_can_move_under_a_secret_prefix_while_customer_links_stay(self):
        u = self.make("ali", "eap")
        import panel.urls

        try:
            with override_settings(PANEL_ADMIN_PREFIX="manage-x7k2"):
                importlib.reload(panel.urls)
                clear_url_caches()
                self.assertEqual(reverse("spa", kwargs={"path": ""}), "/manage-x7k2/")
                self.assertEqual(reverse("dashboard"), "/manage-x7k2/legacy/")
                self.assertEqual(reverse("api_session"), "/manage-x7k2/api/session/")
                self.assertEqual(reverse("customer", args=["t" * 43]), "/s/%s/" % ("t" * 43))
                self.assertEqual(self.client.get("/").status_code, 404)  # nothing at the old address
                self.assertEqual(self.client.get("/users/").status_code, 404)
                self.assertEqual(self.client.get("/api/session/").status_code, 404)
                self.assertEqual(self.client.get("/manage-x7k2/legacy/users/").status_code, 200)
                page = self.client.get("/manage-x7k2/legacy/")
                self.assertContains(page, 'href="/manage-x7k2/legacy/users/"')  # every link is built with {% url %}
                shell = self.client.get("/manage-x7k2/users/")
                self.assertIn('"basePath": "/manage-x7k2/"', shell.content.decode())
                self.assertContains(shell, "/manage-x7k2/manifest.webmanifest", status_code=shell.status_code)
                self.assertEqual(json.loads(self.client.get("/manage-x7k2/manifest.webmanifest").content)["start_url"], "/manage-x7k2/")
                self.client.logout()
                self.assertEqual(self.client.get(reverse("customer", args=[u.token])).status_code, 200)
                login = self.client.get("/manage-x7k2/legacy/users/")
                self.assertEqual(login.status_code, 302)
                self.assertTrue(login["Location"].startswith("/manage-x7k2/legacy/login/"))
                self.assertEqual(self.client.get("/manage-x7k2/api/meta/").status_code, 401)
        finally:
            importlib.reload(panel.urls)
            clear_url_caches()
