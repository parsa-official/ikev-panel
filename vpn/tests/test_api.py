"""The admin JSON API (/api/): login + lockout, CSRF, permissions, validation and every endpoint (fake backend)."""
import json

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse

from vpn.models import GB, DisconnectRequest, PanelRequest, PanelSettings, PSKState, UnmanagedLogin, VPNUser

from .base import S, Base

GETS = ["api_meta", "api_stats", "api_dashboard", "api_users", "api_next_username", "api_bulk_create", "api_live", "api_psk",
        "api_settings"]


class ApiBase(Base):
    def api(self, method, name, data=None, args=None, client=None, **extra):
        client = client or self.client
        url = name if name.startswith("/") else reverse(name, args=args or [])
        fn = getattr(client, method)
        if method == "get":
            return fn(url, data or {}, **extra)
        return fn(url, json.dumps(data or {}), content_type="application/json", **extra)

    def csrf_client(self, login=True):
        """A client that enforces CSRF like a browser, with the token from the session endpoint."""
        c = Client(enforce_csrf_checks=True)
        if login:
            c.login(username="admin", password="x" * 12)
        c.get(reverse("api_session"))
        return c, c.cookies["csrftoken"].value


class AuthTests(ApiBase):
    def test_everything_needs_a_login(self):
        self.client.logout()
        u = self.make("ali")
        for name in GETS:
            r = self.api("get", name)
            self.assertEqual(r.status_code, 401, name)
            self.assertEqual(r.json()["code"], "not_authenticated")
        for name, args in (("api_user", [u.pk]), ("api_user_delivery", [u.pk]), ("api_user_message", [u.pk]), ("api_user_qr", [u.pk])):
            self.assertEqual(self.api("get", name, args=args).status_code, 401, name)
        for name, args in (("api_users", []), ("api_user_action", [u.pk]), ("api_users_bulk_action", []), ("api_bulk_create", []),
                           ("api_live_disconnect", []), ("api_psk", []), ("api_settings_section", ["display"]), ("api_logout", [])):
            self.assertIn(self.api("post", name, {}, args=args).status_code, (401, 403), name)
        self.assertEqual(self.client.delete(reverse("api_user", args=[u.pk])).status_code, 401)
        self.assertEqual(self.get("ali").status, S.ACTIVE)
        # the files need the login too
        self.assertEqual(self.client.get(reverse("api_client_download", args=["ca.pem"])).status_code, 302)

    def test_session_sets_the_csrf_cookie(self):
        self.client.logout()
        r = self.api("get", "api_session")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["authenticated"])
        self.assertIn("csrftoken", r.cookies)

    def test_login_logout(self):
        c, token = self.csrf_client(login=False)
        r = self.api("post", "api_login", {"username": "admin", "password": "x" * 12}, client=c, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["authenticated"])
        token = c.cookies["csrftoken"].value  # rotated at login
        self.assertEqual(self.api("get", "api_meta", client=c).status_code, 200)
        self.assertEqual(self.api("post", "api_logout", client=c, HTTP_X_CSRFTOKEN=token).status_code, 200)
        self.assertEqual(self.api("get", "api_meta", client=c).status_code, 401)

    def test_login_needs_csrf(self):
        c, token = self.csrf_client(login=False)
        r = self.api("post", "api_login", {"username": "admin", "password": "x" * 12}, client=c)
        self.assertEqual(r.status_code, 403)
        self.assertIn("CSRF", r.json()["detail"])

    def test_writes_need_csrf(self):
        u = self.make("ali")
        c, token = self.csrf_client()
        self.assertEqual(self.api("post", "api_user_action", {"action": "disable"}, args=[u.pk], client=c).status_code, 403)
        self.assertEqual(self.get("ali").status, S.ACTIVE)
        self.assertEqual(c.delete(reverse("api_user", args=[u.pk])).status_code, 403)
        r = self.api("post", "api_user_action", {"action": "disable"}, args=[u.pk], client=c, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.get("ali").status, S.DISABLED)

    @override_settings(LOGIN_FAIL_LIMIT=3, LOGIN_LOCK_SECONDS=600)
    def test_lockout_per_address(self):
        cache.clear()
        c, token = self.csrf_client(login=False)
        for i in range(2):
            r = self.api("post", "api_login", {"username": "admin", "password": "wrong"}, client=c, HTTP_X_CSRFTOKEN=token)
            self.assertEqual(r.status_code, 400)
        r = self.api("post", "api_login", {"username": "admin", "password": "wrong"}, client=c, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.json()["code"], "locked")
        self.assertEqual(r["Retry-After"], "600")
        # even the right password is refused while locked
        r = self.api("post", "api_login", {"username": "admin", "password": "x" * 12}, client=c, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 429)
        # another address is not locked
        r = self.api("post", "api_login", {"username": "admin", "password": "x" * 12}, client=c, HTTP_X_CSRFTOKEN=token,
                     REMOTE_ADDR="10.9.8.7")
        self.assertEqual(r.status_code, 200)

    @override_settings(LOGIN_FAIL_LIMIT=2)
    def test_legacy_login_is_locked_too(self):
        cache.clear()
        self.client.logout()
        for _ in range(2):
            self.client.post(reverse("login"), {"username": "admin", "password": "nope"})
        r = self.client.post(reverse("login"), {"username": "admin", "password": "x" * 12})
        self.assertEqual(r.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_language_is_saved_per_admin(self):
        c, token = self.csrf_client()
        r = self.api("post", "api_language", {"language": "fa"}, client=c, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.api("get", "api_meta", client=c).json()["language"], "fa")
        self.assertEqual(self.api("get", "api_session", client=c).json()["language"], "fa")
        self.assertEqual(self.api("post", "api_language", {"language": "de"}, client=c, HTTP_X_CSRFTOKEN=token).status_code, 400)
        # error messages follow the language
        r = self.api("post", "api_users", {"username": "", "login_type": "eap"}, client=c, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 400)
        self.assertIn("لطفاً", r.json()["detail"])


class UserApiTests(ApiBase):
    def test_meta(self):
        d = self.api("get", "api_meta").json()
        self.assertEqual(d["username"], "admin")
        self.assertIn("eap", d["create_methods"])
        self.assertEqual(d["settings"]["days_presets"][:1], [7])
        self.assertIn("all", [f["key"] for f in d["filters"]])

    def test_create_each_login_type(self):
        for name, login in (("ali", "eap"), ("bob", "cert"), ("cyrus", "both")):
            r = self.api("post", "api_users", {"username": name, "login_type": login, "password": "", "days": 30, "traffic_gb": 10,
                                               "first_use": False, "max_devices": 2, "reset_interval": "none", "note": "n"})
            self.assertEqual(r.status_code, 201, r.content)
            d = r.json()
            self.assertEqual(d["user"]["username"], name)
            self.assertEqual(d["user"]["login_type"], login)
            self.assertTrue(d["message"].startswith("🔐 "))
            self.assertIn(name, d["messages"]["en"]["telegram"])
            self.assertIn("<svg", d["qr"])
            u = self.get(name)
            self.assertEqual((u.traffic_limit, u.max_devices, u.days_left), (10 * GB, 2, 30))
            if login != "cert":
                self.assertTrue(u.password.isdigit())  # numeric passwords by default

    def test_create_validation(self):
        self.make("ali")
        r = self.api("post", "api_users", {"username": "ali", "login_type": "eap"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("username", r.json()["errors"])
        r = self.api("post", "api_users", {"username": "bad name!", "login_type": "eap", "days": 0, "traffic_gb": -1})
        errors = r.json()["errors"]
        self.assertEqual(set(errors) >= {"username", "days", "traffic_gb"}, True, errors)
        r = self.api("post", "api_users", {"username": "x1", "login_type": "eap", "password": "abc"})
        self.assertIn("password", r.json()["errors"])
        self.backend.configure_server(auth=["eap", "psk"])
        self.cycle()
        r = self.api("post", "api_users", {"username": "x2", "login_type": "cert"})
        self.assertIn("login_type", r.json()["errors"])

    def test_list_filters_search_sort_pages(self):
        for i in range(30):
            self.make("u%02d" % i, used_bytes=i * GB)
        VPNUser.objects.filter(username="u03").update(status=S.DISABLED, note="vip")
        d = self.api("get", "api_users", {"page_size": 10}).json()
        self.assertEqual((d["count"], len(d["results"])), (30, 10))
        self.assertEqual(self.api("get", "api_users", {"page": 3, "page_size": 10}).json()["results"][-1]["username"], "u00")
        self.assertEqual(self.api("get", "api_users", {"f": "disabled"}).json()["count"], 1)
        self.assertEqual(self.api("get", "api_users", {"q": "vip"}).json()["results"][0]["username"], "u03")
        self.assertEqual(self.api("get", "api_users", {"ordering": "-used"}).json()["results"][0]["username"], "u29")
        self.assertEqual(self.api("get", "api_users", {"ordering": "username"}).json()["results"][0]["username"], "u00")
        self.assertEqual(self.api("get", "api_users", {"page_size": 100000}).json()["page_size"], 200)
        self.assertEqual(self.api("get", "api_users", {"page": "x"}).status_code, 200)
        self.assertEqual(d["filter_counts"]["disabled"], 1)
        self.assertNotIn("password", d["results"][0])  # the list never carries passwords

    def test_detail_edit_delete(self):
        self.api("post", "api_users", {"username": "ali", "login_type": "eap", "password": "123456"})
        u = self.get("ali")
        d = self.api("get", "api_user", args=[u.pk]).json()
        self.assertEqual(d["secrets"]["password"], "123456")
        self.assertEqual(len(d["chart"]["days"]), 30)
        self.assertEqual(d["initial"]["login_type"], "eap")
        body = dict(d["initial"], days=60, traffic_gb=5, note="hello", enabled=False)
        r = self.client.put(reverse("api_user", args=[u.pk]), json.dumps(body), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        u.refresh_from_db()
        self.assertEqual((u.days_left, u.traffic_limit, u.note, u.status), (60, 5 * GB, "hello", S.DISABLED))
        r = self.client.put(reverse("api_user", args=[u.pk]), json.dumps(dict(body, max_devices=0)), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("max_devices", r.json()["errors"])
        self.assertEqual(self.client.delete(reverse("api_user", args=[u.pk])).status_code, 200)
        self.assertEqual(self.get("ali").status, S.DELETING)
        self.assertEqual(self.api("get", "api_user", args=[u.pk]).status_code, 404)

    def test_actions(self):
        u = self.make("ali", traffic_limit=GB)
        act = lambda **kw: self.api("post", "api_user_action", kw, args=[u.pk])  # noqa: E731
        self.assertEqual(act(action="extend", days=10).json()["user"]["days_left"], 10)
        self.assertEqual(act(action="extend", days=0).status_code, 400)
        self.assertEqual(act(action="traffic", gb=2).json()["user"]["traffic_limit"], 3 * GB)
        self.assertEqual(act(action="traffic", gb="x").status_code, 400)
        VPNUser.objects.filter(pk=u.pk).update(used_bytes=GB)
        self.assertEqual(act(action="reset_usage").json()["user"]["used_bytes"], 0)
        self.assertEqual(act(action="disable").json()["user"]["status"], S.DISABLED)
        self.assertEqual(act(action="enable").json()["user"]["status"], S.ACTIVE)
        old = self.get("ali").token
        self.assertEqual(act(action="regenerate_link").status_code, 200)
        self.assertNotEqual(self.get("ali").token, old)
        self.assertEqual(act(action="explode").status_code, 400)
        self.assertEqual(self.api("post", "api_user_action", {"action": "enable"}, args=[99999]).status_code, 404)

    def test_bulk_actions(self):
        ids = [self.make("u%d" % i, traffic_limit=GB).pk for i in range(4)]
        unlimited = self.make("free").pk
        r = self.api("post", "api_users_bulk_action", {"ids": ids + [unlimited], "action": "traffic", "gb": 1})
        self.assertEqual((r.json()["done"], r.json()["skipped"]), (4, 1))
        self.assertTrue(all(u.traffic_limit == 2 * GB for u in VPNUser.objects.filter(pk__in=ids)))
        self.assertEqual(self.api("post", "api_users_bulk_action", {"ids": ids, "action": "extend", "days": 5}).json()["done"], 4)
        self.assertEqual(self.api("post", "api_users_bulk_action", {"ids": ids, "action": "extend", "days": -5}).status_code, 400)
        self.api("post", "api_users_bulk_action", {"ids": ids[:2], "action": "disable"})
        self.assertEqual(VPNUser.objects.filter(status=S.DISABLED).count(), 2)
        self.api("post", "api_users_bulk_action", {"ids": ids[:2], "action": "enable"})
        self.assertEqual(VPNUser.objects.filter(status=S.DISABLED).count(), 0)
        self.api("post", "api_users_bulk_action", {"ids": ids, "action": "delete"})
        self.assertEqual(VPNUser.objects.filter(status=S.DELETING).count(), 4)
        for bad in ({"ids": [], "action": "delete"}, {"ids": "1", "action": "delete"}, {"ids": ["a"], "action": "delete"},
                    {"ids": [unlimited], "action": "nuke"}):
            self.assertEqual(self.api("post", "api_users_bulk_action", bad).status_code, 400, bad)

    def test_delivery_and_android_file_changed(self):
        self.api("post", "api_users", {"username": "bob", "login_type": "both", "password": "123456"})
        self.cycle()
        u = self.get("bob")
        VPNUser.objects.filter(pk=u.pk).update(android_file_changed=True)
        d = self.api("get", "api_user_delivery", args=[u.pk]).json()
        self.assertEqual([t["key"] for t in d["tabs"]], ["apple", "android", "windows"])
        self.assertTrue([t for t in d["tabs"] if t["key"] == "android"][0]["changed"])
        self.assertFalse(self.get("bob").android_file_changed)  # opening the card counts as sent
        self.assertIn("📲 راه‌اندازی: http://testserver/i/%s?lang=fa" % u.token, d["message"])  # the setup page has the .p12
        self.assertEqual(d["setup_link"], "http://testserver/i/%s?lang=fa" % u.token)
        self.assertEqual(d["tabs"][0]["profile"]["name"], "bob.mobileconfig")
        fa = self.api("get", "api_user_message", {"lang": "fa", "format": "plain"}, args=[u.pk]).json()["text"]
        self.assertIn("سرور", fa)
        self.assertIn("<svg", self.api("get", "api_user_qr", args=[u.pk]).json()["svg"])

    def test_next_name_and_bulk_create(self):
        self.make("user01")
        self.assertEqual(self.api("get", "api_next_username").json()["username"], "user02")
        init = self.api("get", "api_bulk_create").json()
        self.assertEqual((init["prefix"], init["start"], init["padding"]), ("user", 2, 2))
        r = self.api("post", "api_bulk_create", {"prefix": "t", "count": 10, "start": 1, "padding": 2, "login_type": "eap", "days": 30})
        self.assertEqual(r.status_code, 201, r.content)
        batch = r.json()["batch"]
        d = self.api("get", "api_batch", args=[batch]).json()
        self.assertEqual([x["username"] for x in d["rows"]][:2], ["t01", "t02"])
        self.assertEqual(d["count"], 10)
        self.assertIn("t10", d["all_text"])
        self.assertEqual(self.client.get(reverse("api_bulk_csv", args=[batch])).status_code, 200)
        r = self.api("post", "api_bulk_create", {"prefix": "t", "count": 3, "start": 1, "padding": 2, "login_type": "eap"})
        self.assertIn("prefix", r.json()["errors"])  # taken
        self.assertEqual(self.api("get", "api_batch", args=["zzzzzzzz"]).status_code, 404)

    def test_dashboard_and_import(self):
        row = UnmanagedLogin.objects.create(name="old", kind="eap", password="pw-123456")
        d = self.api("get", "api_dashboard").json()
        self.assertEqual(d["unmanaged"][0]["name"], "old")
        self.assertNotIn("password", d["unmanaged"][0])
        self.assertEqual(len(d["chart"]["days"]), 30)
        self.assertEqual(self.api("post", "api_unmanaged_import", args=[row.pk]).status_code, 200)
        self.assertTrue(self.get("old").has_eap)
        row = UnmanagedLogin.objects.create(name="old", kind="eap", password="x")
        self.assertEqual(self.api("post", "api_unmanaged_import", args=[row.pk]).status_code, 409)

    def test_stats(self):
        d = self.api("get", "api_stats").json()
        self.assertIn("cpu_percent", d["system"])
        self.assertIn("total", d["counts"])


class LivePskSettingsTests(ApiBase):
    def test_live_and_disconnect(self):
        self.make("ali")
        self.cycle()
        self.backend.connect("ali", 1000, remote_host="203.0.113.5")
        self.cycle()
        d = self.api("get", "api_live").json()
        self.assertEqual(d["rows"][0]["login"], "ali")
        self.assertEqual(d["rows"][0]["remote_host"], "203.0.113.5")
        row = d["rows"][0]
        r = self.api("post", "api_live_disconnect", {"ike_id": row["ike_id"], "started": row["started"]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(DisconnectRequest.objects.count(), 1)
        self.assertEqual(self.api("post", "api_live_disconnect", {"ike_id": "1; rm", "started": 1}).status_code, 400)
        self.assertFalse(VPNUser.objects.filter(note__contains="203.0.113.5").exists())

    def test_psk(self):
        self.cycle()
        d = self.api("get", "api_psk").json()
        self.assertTrue(d["enabled"])
        self.assertTrue(d["key"])
        self.assertEqual(self.api("post", "api_psk").status_code, 200)
        self.assertTrue(PSKState.get().regenerate_requested)
        self.backend.configure_server(auth=["eap"])
        self.cycle()
        self.assertEqual(self.api("post", "api_psk").status_code, 400)

    def test_settings_sections(self):
        d = self.api("get", "api_settings").json()
        self.assertEqual(d["account"]["username"], "admin")
        self.assertIn(80, d["reserved_ports"])
        r = self.api("post", "api_settings_section", {"message_iphone": True}, args=["message"])
        self.assertEqual(r.status_code, 200, r.content)
        ps = PanelSettings.get()
        self.assertTrue(ps.message_iphone)
        self.assertFalse(ps.message_android)  # untouched by a partial save (off by default since v2.2)
        r = self.api("post", "api_settings_section", {"ike_limit_rate": 0}, args=["ratelimit"])
        self.assertEqual(r.status_code, 400)
        self.assertIn("ike_limit_rate", r.json()["errors"])
        r = self.api("post", "api_settings_section", {"time_zone": "Mars/Base"}, args=["display"])
        self.assertIn("time_zone", r.json()["errors"])
        r = self.api("post", "api_settings_section", {"jalali": True, "time_zone": "Asia/Tehran"}, args=["display"])
        self.assertEqual(r.status_code, 200)
        r = self.api("post", "api_settings_section", {"days_presets": "7,30,x"}, args=["defaults"])
        self.assertIn("days_presets", r.json()["errors"])
        r = self.api("post", "api_settings_section", {"port": 443}, args=["access"])
        self.assertIn("port", r.json()["errors"])
        r = self.api("post", "api_settings_section", {"port": 8443, "address": "panel.example.com"}, args=["access"])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(PanelRequest.objects.get().port, 8443)
        self.assertEqual(self.api("post", "api_settings_section", {}, args=["nope"]).status_code, 404)

    def test_change_account(self):
        r = self.api("post", "api_settings_section", {"current_password": "bad", "username": "boss"}, args=["account"])
        self.assertIn("current_password", r.json()["errors"])
        r = self.api("post", "api_settings_section", {"current_password": "x" * 12, "username": "boss", "new_password": "Tr0ub4dor&3x",
                                                      "new_password2": "Tr0ub4dor&3x"}, args=["account"])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(User.objects.get(username="boss").check_password("Tr0ub4dor&3x"))
        self.assertEqual(self.api("get", "api_meta").status_code, 200)  # still logged in


class ShellTests(ApiBase):
    def test_shell_routes_and_404(self):
        from vpn import views_spa

        orig = views_spa.MANIFEST
        try:
            views_spa.MANIFEST = self.tmp / "manifest.json"
            views_spa._cache.update({"mtime": None, "data": None})
            (self.tmp / "manifest.json").write_text(json.dumps({
                "src/main.js": {"file": "assets/main-abc12345.js", "css": ["assets/main-abc12345.css"], "imports": ["_vendor-x.js"]},
                "_vendor-x.js": {"file": "assets/vendor-x1234567.js"},
            }))
            for path in ("/", "/users", "/users/5", "/live", "/psk", "/settings", "/bulk/abcd1234", "/login"):
                r = self.client.get(path)
                self.assertEqual(r.status_code, 200, path)
                self.assertContains(r, "/static/vpn/app/assets/main-abc12345.js")
                self.assertContains(r, 'rel="modulepreload" href="/static/vpn/app/assets/vendor-x1234567.js"')
                self.assertContains(r, "window.__PANEL__")
                self.assertIn("csrftoken", r.cookies)
            r = self.client.get("/")
            self.assertIn('"basePath": "/"', r.content.decode())
            self.assertIn('"legacyPath": "/legacy/"', r.content.decode())
            for path in ("/nope", "/wp-admin/", "/static-x", "/.env"):
                self.assertEqual(self.client.get(path).status_code, 404, path)
            self.assertEqual(self.client.get("/legacy/").status_code, 200)
        finally:
            views_spa.MANIFEST = orig
            views_spa._cache.update({"mtime": None, "data": None})


class OnlineOrderingTests(ApiBase):
    def test_online_sort_puts_inactive_users_last_both_ways(self):
        for name, status, online in (("a1", S.ACTIVE, 2), ("a2", S.ACTIVE, 0), ("a3", S.ACTIVE, 1),
                                     ("x1", S.EXPIRED, 3), ("x2", S.QUOTA, 0), ("x3", S.DISABLED, 1)):
            self.make(name, status=status, online=online)
        names = lambda o: [u["username"] for u in self.api("get", "api_users", {"ordering": o}).json()["results"]]  # noqa: E731
        self.assertEqual(names("-online")[:3], ["a1", "a3", "a2"])
        self.assertEqual(set(names("-online")[3:]), {"x1", "x2", "x3"})
        self.assertEqual(names("online")[:3], ["a2", "a3", "a1"])
        self.assertEqual(set(names("online")[3:]), {"x1", "x2", "x3"})
        self.assertEqual([u["username"] for u in self.api("get", "api_users", {"f": "expired"}).json()["results"]], ["x1"])
