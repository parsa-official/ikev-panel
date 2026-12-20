"""Part B: one customer, two logins (username + password and a certificate file), shared limits."""
import time
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from vpn.models import GB, DisconnectRequest, UnmanagedLogin, VPNUser

from .base import HTMX, S, Base


class CreateFormTests(Base):
    def test_three_login_types(self):
        self.assertEqual(self.create(username="a", login_type="eap").status_code, 302)
        self.assertEqual(self.create(username="b", login_type="cert").status_code, 302)
        self.assertEqual(self.create(username="c", login_type="both").status_code, 302)
        a, b, c = self.get("a"), self.get("b"), self.get("c")
        self.assertEqual((a.has_eap, a.has_cert, len(a.password), a.password.isdigit()), (True, False, 6, True))  # default: 6 digits
        self.assertEqual((b.has_eap, b.has_cert, b.password), (False, True, ""))
        self.assertEqual((c.has_eap, c.has_cert, len(c.password)), (True, True, 6))
        self.assertEqual(len({a.token, b.token, c.token}), 3)

    def test_typed_password_ignored_for_cert_only(self):
        self.create(username="b", login_type="cert", password="not valid!!")
        self.assertEqual(self.get("b").password, "")

    def test_validation(self):
        bad = ({"username": "CA", "login_type": "cert"}, {"username": "ca", "login_type": "both"}, {"login_type": "bogus"},
               {"username": "bad name"}, {"username": ".."}, {"username": "x" * 65}, {"password": "short"}, {"max_devices": "0"})
        for data in bad:
            self.assertEqual(self.create(**data).status_code, 200, data)
        self.assertEqual(VPNUser.objects.count(), 0)
        # brooog's own name rule: letters, digits . _ @ - up to 64
        self.assertEqual(self.create(username="Ali.Reza_1@home-x").status_code, 302)
        self.assertEqual(self.create(username="y" * 64).status_code, 302)
        # "ca" is only reserved when a certificate would be made
        self.assertEqual(self.create(username="ca", login_type="eap").status_code, 302)

    def test_cert_option_disabled_when_server_has_no_cert_login(self):
        self.backend.configure_server(auth=["eap", "psk"])
        self.cycle()
        sheet = self.client.get(reverse("user_create"), **HTMX)
        self.assertContains(sheet, "brooog-ikev2 --auth eap,psk,cert")
        self.assertContains(sheet, "connections drop for a moment")
        html = sheet.content.decode()
        for value in ("cert", "both"):
            tag = html[html.index('value="%s"' % value) - 40:html.index('value="%s"' % value) + 400]
            self.assertIn("disabled", tag.split("</label>")[0], value)
        self.assertNotIn("disabled", html[html.index('value="eap"'):html.index('value="eap"') + 200].split("</label>")[0])
        self.assertEqual(sheet.context["form"].initial["login_type"], "eap")  # the default falls back to what works
        for t in ("cert", "both"):  # and the server refuses them too
            self.assertEqual(self.create(username="x" + t, login_type=t).status_code, 200)
        self.assertFalse(VPNUser.objects.exists())
        self.assertEqual(self.create(username="ok", login_type="eap").status_code, 302)

    def test_cert_on_again_re_enables_it(self):
        self.backend.configure_server(auth=["eap", "psk"])
        self.cycle()
        self.backend.configure_server(auth=["eap", "psk", "cert"])
        self.cycle()  # AUTH is re-read every cycle
        self.assertEqual(self.create(username="b", login_type="both").status_code, 302)


class EapOnlyTests(Base):
    def test_lifecycle(self):
        self.create(username="ali", password="12345678", traffic_gb="1")
        self.cycle()
        self.assertEqual(self.server()["users"], {"ali": "12345678"})
        self.assertEqual(self.server()["certs"], {})
        self.backend.connect("ali", 2000)
        self.cycle()
        u = self.get("ali")
        self.assertEqual((u.used_bytes, u.online, u.in_sync), (2000, 1, True))
        r = self.client.post(reverse("user_detail", args=[u.pk]), {
            "login_type": "eap", "password": "87654321", "days": "", "traffic_gb": "1", "max_devices": "", "reset_interval": "none",
            "note": "", "enabled": "on"})
        self.assertEqual(r.status_code, 302)
        self.cycle()
        self.assertEqual(self.server()["users"], {"ali": "87654321"})
        self.assertEqual(self.sessions(), [])  # new password: devices reconnect

    def test_delete_when_already_gone_on_server(self):
        self.create(username="ali")
        self.cycle()
        state = self.backend._load()
        state["users"].clear()  # removed by hand on the server
        self.backend._save(state)
        VPNUser.objects.update(status=S.DELETING)
        self.cycle()
        self.assertEqual(VPNUser.objects.count(), 0)


class CertOnlyTests(Base):
    def test_quota_revokes_and_renewal_issues_a_new_file(self):
        self.create(username="phone1", login_type="cert", traffic_gb="1")
        u = self.get("phone1")
        self.assertFalse(u.in_sync)
        self.cycle()
        u = self.get("phone1")
        self.assertTrue(u.cert_provisioned and u.files_ready and u.in_sync)
        self.assertEqual((u.cert_generation, u.android_file_changed, len(u.p12_password)), (1, False, 12))
        first_password = u.p12_password
        self.assertTrue((self.tmp / "certs/phone1/phone1.p12").is_file())
        self.assertEqual(self.server()["users"], {})

        self.backend.connect("phone1", 300, kind="psk")  # a PSK device calling itself phone1 is nobody
        self.cycle()
        self.assertEqual((self.get("phone1").used_bytes, self.get("phone1").online), (0, 0))
        self.backend.connect("phone1", 1000, kind="cert")
        self.cycle()
        self.backend.connect("phone1", 5000, kind="cert")
        self.cycle()
        self.assertEqual((self.get("phone1").used_bytes, self.get("phone1").online), (5000, 1))

        self.backend.connect("phone1", int(1.5 * GB), kind="cert")
        self.cycle(2)
        u = self.get("phone1")
        self.assertEqual(u.status, S.QUOTA)
        self.assertFalse(u.cert_provisioned or u.files_ready)
        self.assertEqual(u.p12_password, "")
        self.assertNotIn("phone1", self.server()["certs"])
        self.assertFalse((self.tmp / "certs/phone1").exists())
        self.assertEqual([s["kind"] for s in self.sessions()], ["psk"])

        u.traffic_limit = None
        u.status = S.ACTIVE
        u.save()
        self.cycle()
        u = self.get("phone1")
        self.assertTrue(u.cert_provisioned and u.files_ready)
        self.assertEqual((u.cert_generation, u.android_file_changed), (2, True))
        self.assertNotEqual(u.p12_password, first_password)

    def test_expiry_disable_delete(self):
        self.create(username="tab1", login_type="cert", days="5")
        self.cycle()
        u = self.get("tab1")
        VPNUser.objects.filter(pk=u.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        self.backend.connect("tab1", 10, kind="cert")
        self.cycle()
        u.refresh_from_db()
        self.assertEqual((u.status, u.cert_provisioned), (S.EXPIRED, False))
        self.assertEqual([s for s in self.sessions() if s["username"] == "tab1"], [])
        self.client.post(reverse("user_quick", args=[u.pk, "extend30"]))
        self.cycle()
        u.refresh_from_db()
        self.assertEqual((u.status, u.files_ready), (S.ACTIVE, True))
        self.client.post(reverse("user_quick", args=[u.pk, "toggle"]))
        self.cycle()
        u.refresh_from_db()
        self.assertEqual((u.status, u.cert_provisioned), (S.DISABLED, False))
        self.client.post(reverse("user_delete", args=[u.pk]))
        self.cycle()
        self.assertFalse(VPNUser.objects.filter(username="tab1").exists())
        self.assertEqual(self.server()["certs"], {})
        self.assertFalse((self.tmp / "certs/tab1").exists())


class TwoLoginTests(Base):
    def test_shared_traffic_from_both_logins(self):
        self.create(username="ali", login_type="both", password="12345678", traffic_gb="1")
        self.cycle()
        self.assertEqual(self.server()["users"], {"ali": "12345678"})
        self.assertIn("ali", self.server()["certs"])
        self.backend.connect("ali", 1000, kind="eap")
        self.backend.connect("ali", 4000, kind="cert")
        self.cycle()
        u = self.get("ali")
        self.assertEqual((u.used_bytes, u.online), (5000, 2))
        self.backend.connect("ali", 3000, kind="eap")
        self.backend.connect("ali", 9000, kind="cert")
        self.cycle()
        self.assertEqual(self.get("ali").used_bytes, 3000 + 9000)
        self.backend.connect("ali", int(0.7 * GB), kind="eap")
        self.backend.connect("ali", int(0.7 * GB), kind="cert")
        self.cycle(2)
        u = self.get("ali")
        self.assertEqual(u.status, S.QUOTA)  # 0.7 + 0.7 GB: neither login alone reaches the 1 GB limit
        self.assertEqual(self.server()["users"], {})
        self.assertEqual(self.server()["certs"], {})
        self.assertEqual(self.sessions(), [])

    def test_device_limit_counts_both_logins_and_revokes_nothing(self):
        self.create(username="ali", login_type="both", max_devices="2")
        self.cycle()
        now = time.time()
        a = self.backend.connect("ali", 10, kind="eap", new=True, started=now - 300)
        b = self.backend.connect("ali", 10, kind="cert", new=True, started=now - 200)
        c = self.backend.connect("ali", 10, kind="eap", new=True, started=now - 10)
        self.cycle()
        self.assertEqual(sorted(s["ike_id"] for s in self.sessions()), sorted([a, b]))
        u = self.get("ali")
        self.assertEqual(u.online, 2)
        self.assertTrue(u.eap_provisioned and u.cert_provisioned)  # still allowed to connect later
        self.assertIn("ali", self.server()["certs"])
        self.assertEqual([r["ike_id"] for r in self.live()["sessions"] if str(r["ike_id"]) == str(c)], [])
        self.assertContains(self.client.get(reverse("users")), "2 of 2 devices")
        # the freed slot can be used again
        self.backend.connect("ali", 10, kind="cert", new=True, started=now - 5)
        self.cycle()
        self.assertEqual(len(self.sessions()), 2)

    def test_expiry_removes_both_and_renewal_brings_them_back(self):
        self.create(username="ali", login_type="both", password="12345678", days="30")
        self.cycle()
        first = self.get("ali")
        self.backend.connect("ali", 10, kind="eap")
        self.backend.connect("ali", 10, kind="cert")
        VPNUser.objects.filter(pk=first.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        self.cycle()
        u = self.get("ali")
        self.assertEqual(u.status, S.EXPIRED)
        self.assertEqual((self.server()["users"], self.server()["certs"], self.sessions()), ({}, {}, []))
        self.assertFalse(u.eap_provisioned or u.cert_provisioned)

        self.client.post(reverse("user_quick", args=[u.pk, "extend30"]))
        self.cycle()
        u = self.get("ali")
        self.assertEqual(u.status, S.ACTIVE)
        self.assertEqual(self.server()["users"], {"ali": "12345678"})  # the same password comes back
        self.assertIn("ali", self.server()["certs"])
        self.assertEqual((u.cert_generation, u.android_file_changed), (2, True))  # NEW certificate, flag raised
        self.assertNotEqual(u.p12_password, first.p12_password)
        self.assertTrue(u.files_ready and u.in_sync)

    def test_extending_an_active_user_never_touches_the_certificate(self):
        self.create(username="ali", login_type="both", days="10")
        self.cycle()
        before = self.get("ali")
        calls = {"add": 0, "del": 0}
        orig_add, orig_del = self.backend.add_cert, self.backend.del_cert
        self.backend.add_cert = lambda n: (calls.__setitem__("add", calls["add"] + 1), orig_add(n))[1]
        self.backend.del_cert = lambda n: (calls.__setitem__("del", calls["del"] + 1), orig_del(n))[1]
        self.client.post(reverse("user_quick", args=[before.pk, "extend30"]))
        self.client.post(reverse("user_quick", args=[before.pk, "traffic10"]))
        self.cycle(2)
        after = self.get("ali")
        self.assertEqual(calls, {"add": 0, "del": 0})
        self.assertEqual((after.cert_generation, after.p12_password, after.android_file_changed),
                         (before.cert_generation, before.p12_password, False))

    def test_enable_after_disable_issues_a_new_certificate(self):
        self.create(username="ali", login_type="both")
        self.cycle()
        pk = self.get("ali").pk
        self.client.post(reverse("user_quick", args=[pk, "toggle"]))
        self.cycle()
        self.assertEqual(self.server()["certs"], {})
        self.client.post(reverse("user_quick", args=[pk, "toggle"]))
        self.cycle()
        u = self.get("ali")
        self.assertEqual((u.cert_generation, u.android_file_changed, u.status), (2, True, S.ACTIVE))

    def test_flag_is_cleared_when_the_admin_opens_the_delivery_card_or_downloads(self):
        self.create(username="ali", login_type="both")
        self.cycle()
        pk = self.get("ali").pk
        for kind in ("toggle", "toggle"):
            self.client.post(reverse("user_quick", args=[pk, kind]))
            self.cycle()
        self.assertTrue(self.get("ali").android_file_changed)
        self.assertContains(self.client.get(reverse("users")), "New file")
        card = self.client.get(reverse("user_delivery", args=[pk]), **HTMX)
        self.assertContains(card, "The Android file changed")  # shown once, so the admin sees why it matters
        self.assertFalse(self.get("ali").android_file_changed)

        for kind in ("toggle", "toggle"):
            self.client.post(reverse("user_quick", args=[pk, kind]))
            self.cycle()
        self.assertTrue(self.get("ali").android_file_changed)
        self.assertEqual(self.client.get(reverse("cert_download", args=[pk, "ali.p12"])).status_code, 200)
        self.assertFalse(self.get("ali").android_file_changed)

    def test_adding_and_removing_a_login_on_the_edit_page(self):
        self.create(username="ali", login_type="eap", password="12345678")
        self.cycle()
        pk = self.get("ali").pk
        edit = {"password": "12345678", "days": "", "traffic_gb": "", "max_devices": "", "reset_interval": "none", "note": "", "enabled": "on"}
        self.assertEqual(self.client.post(reverse("user_detail", args=[pk]), dict(edit, login_type="both")).status_code, 302)
        self.cycle()
        self.assertEqual((list(self.server()["certs"]), self.get("ali").has_cert), (["ali"], True))

        self.backend.connect("ali", 10, kind="cert")
        self.backend.connect("ali", 10, kind="eap")
        self.client.post(reverse("user_detail", args=[pk]), dict(edit, login_type="eap"))
        self.cycle()
        u = self.get("ali")
        self.assertEqual((self.server()["certs"], self.server()["users"]), ({}, {"ali": "12345678"}))
        self.assertEqual([s["kind"] for s in self.sessions()], ["eap"])  # only the cert device was cut
        self.assertEqual((u.has_cert, u.cert_provisioned, u.files_ready, u.p12_password), (False, False, False, ""))
        self.assertFalse((self.tmp / "certs/ali").exists())

        self.client.post(reverse("user_detail", args=[pk]), dict(edit, login_type="cert"))
        self.cycle()
        self.assertEqual(self.server()["users"], {})  # the password login is gone, the file login is back (new certificate)
        self.assertEqual(self.get("ali").cert_generation, 2)

    def test_delete_removes_both(self):
        self.create(username="ali", login_type="both")
        self.cycle()
        self.backend.connect("ali", 10, kind="cert")
        self.client.post(reverse("user_delete", args=[self.get("ali").pk]))
        self.cycle()
        self.assertEqual((VPNUser.objects.count(), self.server()["users"], self.server()["certs"], self.sessions()), (0, {}, {}, []))
        self.assertFalse((self.tmp / "certs/ali").exists())


class ImportAndLiveTests(Base):
    def test_import_unmanaged_logins(self):
        self.backend.add_unmanaged("eap", "vpnuser", "PwFromInstall1")
        self.backend.add_unmanaged("cert", "oldphone", "p12passw0rd")
        self.create(username="ali")
        self.cycle()
        self.assertEqual(sorted(UnmanagedLogin.objects.values_list("kind", "name")), [("cert", "oldphone"), ("eap", "vpnuser")])
        self.assertContains(self.client.get(reverse("dashboard")), "Logins on the server that are not in the panel")

        eap = UnmanagedLogin.objects.get(name="vpnuser")
        self.client.post(reverse("unmanaged_import", args=[eap.pk]))
        u = self.get("vpnuser")
        self.assertEqual((u.has_eap, u.has_cert, u.password, u.eap_provisioned, u.in_sync, u.expires_at, u.traffic_limit),
                         (True, False, "PwFromInstall1", True, True, None, None))
        before = dict(self.server()["users"])
        self.cycle()
        self.assertEqual(self.server()["users"], before)  # nothing re-added
        self.assertEqual(self.get("vpnuser").last_error, "")

        cert = UnmanagedLogin.objects.get(name="oldphone")
        self.client.post(reverse("unmanaged_import", args=[cert.pk]))
        self.cycle()
        c = self.get("oldphone")
        self.assertEqual((c.has_cert, c.p12_password, c.cert_provisioned, c.files_ready, c.cert_generation), (True, "p12passw0rd", True, True, 1))
        self.assertEqual(list(self.server()["certs"]), ["oldphone"])  # not re-issued
        self.assertTrue((self.tmp / "certs/oldphone/oldphone.p12").is_file())
        self.assertEqual(UnmanagedLogin.objects.count(), 0)

    def test_import_attaches_the_other_login_to_the_same_customer(self):
        self.create(username="same", login_type="eap", password="12345678")
        self.cycle()
        self.backend.add_unmanaged("cert", "same", "p12pass12345")
        self.cycle()
        row = UnmanagedLogin.objects.get(name="same")
        self.assertContains(self.client.get(reverse("dashboard")), "Add to existing user")
        self.client.post(reverse("unmanaged_import", args=[row.pk]))
        self.cycle()
        u = self.get("same")
        self.assertEqual((VPNUser.objects.count(), u.has_eap, u.has_cert, u.cert_provisioned, u.files_ready, u.p12_password),
                         (1, True, True, True, True, "p12pass12345"))
        self.assertEqual(list(self.server()["certs"]), ["same"])
        # importing a login the customer already has is refused
        self.backend.add_unmanaged("eap", "same", "Other12345678")  # overwrites the server password, panel still manages it
        self.cycle()
        self.assertFalse(UnmanagedLogin.objects.filter(name="same", kind="eap").exists())

    def test_imported_odd_password_still_editable(self):
        self.backend.add_unmanaged("eap", "odd", "pa ss!word#1")
        self.cycle()
        self.client.post(reverse("unmanaged_import", args=[UnmanagedLogin.objects.get(name="odd").pk]))
        u = self.get("odd")
        r = self.client.post(reverse("user_detail", args=[u.pk]), {
            "login_type": "eap", "password": "pa ss!word#1", "days": "", "traffic_gb": "", "max_devices": "2", "reset_interval": "none",
            "note": "x", "enabled": "on"})
        self.assertEqual(r.status_code, 302)
        u.refresh_from_db()
        self.assertEqual((u.max_devices, u.note), (2, "x"))

    def test_live_page_and_disconnect_requests(self):
        self.create(username="ali")
        self.create(username="phone1", login_type="cert")
        self.cycle()
        self.backend.connect("ali", 1000)
        self.backend.connect("phone1", 2000, kind="cert")
        self.backend.connect("", 3000, kind="psk", remote_host="198.51.100.9")
        self.backend.connect("", 4000, kind="other")
        self.cycle()
        time.sleep(0.05)
        self.backend.connect("ali", 5_001_000)
        self.cycle()
        ali = [s for s in self.live()["sessions"] if s["login"] == "ali"][0]
        self.assertGreater(ali["speed"], 0)
        page = self.client.get(reverse("live"))
        self.assertContains(page, 'http-equiv="refresh"')
        for text in ("ali", "phone1", "PSK", "Unknown", "198.51.100.9", "10.10.10."):
            self.assertContains(page, text)
        self.assertEqual((page.context["pool_used"], page.context["pool_size"]), (4, 254))

        self.client.post(reverse("live_disconnect"), {"ike_id": str(ali["ike_id"]), "started": str(ali["started"])})
        self.assertEqual(DisconnectRequest.objects.count(), 1)
        self.cycle()
        self.assertEqual((DisconnectRequest.objects.count(), len(self.sessions())), (0, 3))
        other = self.backend.connect("ali", 1, new=True)
        self.client.post(reverse("live_disconnect"), {"ike_id": str(other), "started": str(int(time.time()) - 5000)})
        self.cycle()
        self.assertIn(other, [s["ike_id"] for s in self.sessions()])  # a request for an older connection with that id is ignored
        self.assertEqual(self.client.post(reverse("live_disconnect"), {"ike_id": "1; rm", "started": "1"}).status_code, 404)

    def test_psk_flow(self):
        self.assertEqual(self.client.get(reverse("psk")).status_code, 200)
        self.cycle()
        from vpn.models import PSKState

        first = PSKState.get().key
        self.assertEqual(len(first), 24)
        self.assertContains(self.client.get(reverse("psk")), first)
        self.assertEqual(self.client.get(reverse("psk_regenerate")).status_code, 405)
        self.backend.connect("", 10, kind="psk", remote_host="198.51.100.5")
        self.cycle()
        self.assertContains(self.client.get(reverse("psk")), "198.51.100.5")
        self.client.post(reverse("psk_regenerate"))
        self.cycle()
        state = PSKState.get()
        self.assertFalse(state.regenerate_requested)
        self.assertNotEqual(state.key, first)
        self.assertEqual(self.sessions(), [])

    def test_no_public_ip_in_database(self):
        from django.db import connection

        self.create(username="ali")
        self.cycle()
        self.backend.connect("ali", 10, remote_host="198.51.100.77")
        self.backend.connect("", 10, kind="psk", remote_host="198.51.100.78")
        self.cycle(2)
        self.assertNotIn("198.51.100", "\n".join(connection.connection.iterdump()))
        self.assertIn("198.51.100.77", (self.tmp / "run/live.json").read_text())

    def test_server_info_and_hints(self):
        self.cycle()
        from vpn.models import ServerInfo

        info = ServerInfo.get()
        self.assertEqual((info.host, info.cert_type, info.pool_size, info.strongswan_active), ("vpn.example.test", "own-ca", 254, True))
        self.backend.configure_server(auth=["eap", "cert"])
        self.cycle()
        self.assertContains(self.client.get(reverse("psk")), "brooog-ikev2 --auth eap,psk,cert")
        self.assertNotContains(self.client.get(reverse("dashboard")), 'href="%s"' % reverse("psk"))
        self.assertEqual(self.client.post(reverse("psk_regenerate")).status_code, 404)
