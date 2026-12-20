"""Full flow against FakeBackend (no server needed):  VPN_BACKEND=fake python manage.py test"""
import json
import shutil
import tempfile
import time
from datetime import timedelta
from pathlib import Path

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .backend import (
    FakeBackend, cert_username, kind_from_connection, parse_brooog_conf, parse_openssl_end_date, parse_users_file, pool_hosts,
)
from .models import GB, DisconnectRequest, PSKState, ServerInfo, UnmanagedLogin, VPNUser, WorkerState
from .worker import run_cycle

S = VPNUser.Status


class Base(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        o = override_settings(
            VPN_BACKEND="fake",
            VPN_FAKE_STATE=self.tmp / "fake.json",
            VPN_FAKE_CLIENT_DIR=self.tmp / "fake_client",
            CERTS_DIR=self.tmp / "certs",
            CLIENT_FILES_DIR=self.tmp / "client",
            PANEL_LIVE_FILE=self.tmp / "run" / "live.json",
            VPN_SERVER_ADDRESS="",
            PANEL_GROUP="no-such-group-here",
            STORAGES={
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
            },
        )
        o.enable()
        self.addCleanup(o.disable)
        self.backend = FakeBackend()
        User.objects.create_user("admin", password="x" * 12)
        self.client.login(username="admin", password="x" * 12)

    def cycle(self):
        run_cycle(self.backend)

    def create(self, **data):
        base = {"auth_type": "eap", "username": "ali", "password": "", "days": "", "traffic_gb": "", "max_devices": "", "note": ""}
        base.update(data)
        return self.client.post(reverse("user_create"), base)

    def live(self):
        return json.loads((self.tmp / "run" / "live.json").read_text())

    def sessions(self):
        return self.backend._load()["sessions"]


class FlowTests(Base):
    # ------------------------------------------------------------ create form
    def test_create_eap_and_cert(self):
        self.assertEqual(self.create(username="ali").status_code, 302)
        ali = VPNUser.objects.get(username="ali")
        self.assertEqual((ali.auth_type, len(ali.password)), ("eap", 16))

        r = self.create(auth_type="cert", username="phone1", password="not valid!!")  # typed password is ignored
        self.assertEqual(r.status_code, 302)
        phone = VPNUser.objects.get(username="phone1")
        self.assertEqual((phone.auth_type, phone.password), ("cert", ""))

    def test_create_validation(self):
        self.assertEqual(self.create(auth_type="cert", username="CA").status_code, 200)  # reserved by brooog
        self.assertEqual(self.create(auth_type="bogus").status_code, 200)
        self.assertEqual(self.create(username="bad name").status_code, 200)
        self.assertEqual(self.create(username="..").status_code, 200)
        self.assertEqual(self.create(username="x" * 65).status_code, 200)
        self.assertEqual(self.create(password="short").status_code, 200)  # the panel stays stricter than brooog for passwords
        self.assertEqual(self.create(max_devices="0").status_code, 200)
        self.assertEqual(VPNUser.objects.count(), 0)
        # brooog's own name rule: letters, digits . _ @ - up to 64
        self.assertEqual(self.create(username="Ali.Reza_1@home-x").status_code, 302)
        self.assertEqual(self.create(username="y" * 64).status_code, 302)

    # ------------------------------------------------------------ cert users
    def test_cert_user_lifecycle(self):
        self.create(auth_type="cert", username="phone1", traffic_gb="1")
        u = VPNUser.objects.get(username="phone1")
        self.assertFalse(u.in_sync)
        self.cycle()
        u.refresh_from_db()
        self.assertTrue(u.provisioned and u.files_ready and u.in_sync)
        self.assertEqual(len(u.p12_password), 12)
        self.assertTrue((self.tmp / "certs/phone1/phone1.p12").is_file())
        self.assertIn("phone1", self.backend._load()["certs"])

        # traffic counts only for a certificate session, not for a PSK device that calls itself phone1
        self.backend.connect("phone1", 300, kind="psk")
        self.cycle()
        u.refresh_from_db()
        self.assertEqual((u.used_bytes, u.online), (0, 0))
        self.backend.connect("phone1", 1000, kind="cert")
        self.cycle()
        self.backend.connect("phone1", 5000, kind="cert")
        self.cycle()
        u.refresh_from_db()
        self.assertEqual((u.used_bytes, u.online), (5000, 1))

        # quota: revoked, session cut, folder gone; the PSK "phone1" session is not touched
        self.backend.connect("phone1", int(1.5 * GB), kind="cert")
        self.cycle()
        self.cycle()
        u.refresh_from_db()
        self.assertEqual(u.status, S.QUOTA)
        self.assertFalse(u.provisioned or u.files_ready)
        self.assertEqual(u.p12_password, "")
        self.assertNotIn("phone1", self.backend._load()["certs"])
        self.assertFalse((self.tmp / "certs/phone1").exists())
        self.assertEqual([s["kind"] for s in self.sessions()], ["psk"])

        # more traffic allowed -> a NEW certificate is made
        u.traffic_limit = None
        u.status = S.ACTIVE
        u.save()
        self.cycle()
        u.refresh_from_db()
        self.assertTrue(u.provisioned and u.files_ready)
        self.assertTrue((self.tmp / "certs/phone1/phone1.p12").is_file())

    def test_cert_expiry_disable_delete(self):
        self.create(auth_type="cert", username="tab1", days="5")
        self.cycle()
        u = VPNUser.objects.get(username="tab1")
        VPNUser.objects.filter(pk=u.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        self.backend.connect("tab1", 10, kind="cert")
        self.cycle()
        u.refresh_from_db()
        self.assertEqual(u.status, S.EXPIRED)
        self.assertFalse(u.provisioned)
        self.assertEqual([s for s in self.sessions() if s["username"] == "tab1"], [])

        self.client.post(reverse("user_extend", args=[u.pk]))
        self.cycle()
        u.refresh_from_db()
        self.assertEqual(u.status, S.ACTIVE)
        self.assertTrue(u.files_ready)

        self.client.post(reverse("user_detail", args=[u.pk]), {"days": "", "traffic_gb": "", "max_devices": "", "note": ""})  # enabled unchecked
        self.cycle()
        u.refresh_from_db()
        self.assertEqual((u.status, u.provisioned), (S.DISABLED, False))

        self.client.post(reverse("user_delete", args=[u.pk]))
        self.cycle()
        self.assertFalse(VPNUser.objects.filter(username="tab1").exists())
        self.assertEqual(self.backend._load()["certs"], {})
        self.assertFalse((self.tmp / "certs/tab1").exists())

    def test_delete_when_already_gone_on_server(self):
        self.create(username="ali")
        self.cycle()
        state = self.backend._load()
        state["users"].clear()  # removed by hand on the server
        self.backend._save(state)
        VPNUser.objects.update(status=S.DELETING)
        self.cycle()
        self.assertEqual(VPNUser.objects.count(), 0)

    # ------------------------------------------------------------ eap
    def test_eap_still_works(self):
        self.create(username="ali", password="Abcdefgh1234", traffic_gb="1")
        self.cycle()
        self.assertEqual(self.backend._load()["users"], {"ali": "Abcdefgh1234"})
        self.backend.connect("ali", 2000)
        self.cycle()
        u = VPNUser.objects.get(username="ali")
        self.assertEqual((u.used_bytes, u.online, u.in_sync), (2000, 1, True))
        r = self.client.post(reverse("user_detail", args=[u.pk]), {"password": "Zyxwvuts9876", "days": "", "traffic_gb": "1", "max_devices": "", "note": "", "enabled": "on"})
        self.assertEqual(r.status_code, 302)
        self.cycle()
        self.assertEqual(self.backend._load()["users"], {"ali": "Zyxwvuts9876"})
        self.assertEqual(self.sessions(), [])

    def test_unmanaged_counted(self):
        self.backend.connect("someone", 10, kind="psk")
        self.backend.connect("vpnuser", 10, kind="eap")
        self.cycle()
        self.assertEqual(WorkerState.get().unmanaged_online, 2)

    # ------------------------------------------------------------ server info
    def test_server_info(self):
        self.assertEqual(ServerInfo.get().methods, {"eap", "psk", "cert"})  # unknown = nothing hidden
        self.cycle()
        info = ServerInfo.get()
        self.assertEqual((info.host, info.cert_type, info.pool_size, info.strongswan_active), ("vpn.example.test", "own-ca", 254, True))
        self.assertGreater(info.cert_days_left, 3000)
        self.assertContains(self.client.get(reverse("dashboard")), "vpn.example.test")
        with override_settings(VPN_SERVER_ADDRESS="override.example"):
            self.assertEqual(ServerInfo.get().address, "override.example")

    def test_methods_off_are_hidden_with_hint(self):
        self.backend.configure_server(auth=["eap", "psk"])
        self.cycle()
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, "brooog-ikev2 --auth eap,psk,cert")  # keeps what is on, adds cert
        self.assertContains(self.client.get(reverse("user_create")), "--auth eap,psk,cert")
        self.assertNotContains(self.client.get(reverse("user_create")), 'value="cert"')
        self.assertEqual(self.create(auth_type="cert", username="phone1").status_code, 200)  # refused server-side too
        self.assertFalse(VPNUser.objects.exists())
        self.assertNotContains(page, "?f=cert")

        self.backend.configure_server(auth=["eap", "cert"])
        self.cycle()
        self.assertContains(self.client.get(reverse("psk")), "brooog-ikev2 --auth eap,psk,cert")
        self.assertNotContains(self.client.get(reverse("dashboard")), reverse("psk"))  # no nav link
        self.assertEqual(self.client.post(reverse("psk_regenerate")).status_code, 404)

    # ------------------------------------------------------------ import
    def test_import_unmanaged(self):
        self.backend.add_unmanaged("eap", "vpnuser", "PwFromInstall1")
        self.backend.add_unmanaged("cert", "oldphone", "p12passw0rd")
        self.create(username="ali")  # managed: must not be offered
        self.cycle()
        self.assertEqual(sorted(UnmanagedLogin.objects.values_list("kind", "name")), [("cert", "oldphone"), ("eap", "vpnuser")])
        self.assertContains(self.client.get(reverse("dashboard")), "یوزرهای روی سرور که توی پنل نیستن")

        eap = UnmanagedLogin.objects.get(name="vpnuser")
        self.assertEqual(self.client.post(reverse("unmanaged_import", args=[eap.pk])).status_code, 302)
        u = VPNUser.objects.get(username="vpnuser")
        self.assertEqual((u.auth_type, u.password, u.provisioned, u.in_sync, u.expires_at, u.traffic_limit),
                         ("eap", "PwFromInstall1", True, True, None, None))
        add_calls = self.backend._load()["users"]
        self.cycle()
        self.assertEqual(self.backend._load()["users"], add_calls)  # nothing re-added
        self.assertEqual(VPNUser.objects.get(username="vpnuser").last_error, "")

        cert = UnmanagedLogin.objects.get(name="oldphone")
        self.client.post(reverse("unmanaged_import", args=[cert.pk]))
        self.cycle()
        c = VPNUser.objects.get(username="oldphone")
        self.assertEqual((c.auth_type, c.p12_password, c.provisioned, c.files_ready), ("cert", "p12passw0rd", True, True))
        self.assertEqual(list(self.backend._load()["certs"]), ["oldphone"])  # not re-issued
        self.assertTrue((self.tmp / "certs/oldphone/oldphone.p12").is_file())
        self.assertEqual(UnmanagedLogin.objects.count(), 0)

        # it disappears from the list when somebody removes it on the server
        self.backend.add_unmanaged("eap", "temp", "TempPass12345")
        self.cycle()
        self.assertEqual(UnmanagedLogin.objects.count(), 1)
        self.backend.del_user("temp")
        self.cycle()
        self.assertEqual(UnmanagedLogin.objects.count(), 0)

    def test_import_name_conflict(self):
        self.create(auth_type="cert", username="same")
        self.backend.add_unmanaged("eap", "same", "SomePassword123")
        self.cycle()
        row = UnmanagedLogin.objects.get(name="same")
        self.client.post(reverse("unmanaged_import", args=[row.pk]))
        self.assertEqual(VPNUser.objects.filter(username="same").count(), 1)
        self.assertTrue(UnmanagedLogin.objects.filter(name="same").exists())

    def test_imported_odd_password_still_editable(self):
        self.backend.add_unmanaged("eap", "odd", "pa ss!word#1")
        self.cycle()
        self.client.post(reverse("unmanaged_import", args=[UnmanagedLogin.objects.get(name="odd").pk]))
        u = VPNUser.objects.get(username="odd")
        r = self.client.post(reverse("user_detail", args=[u.pk]), {"password": "pa ss!word#1", "days": "", "traffic_gb": "", "max_devices": "2", "note": "x", "enabled": "on"})
        self.assertEqual(r.status_code, 302)
        u.refresh_from_db()
        self.assertEqual((u.max_devices, u.note), (2, "x"))

    # ------------------------------------------------------------ device limit, live page, disconnect
    def test_device_limit_kicks_newest(self):
        self.create(username="ali", max_devices="2")
        self.cycle()
        now = time.time()
        a = self.backend.connect("ali", 10, new=True, started=now - 300)
        b = self.backend.connect("ali", 10, new=True, started=now - 200)
        c = self.backend.connect("ali", 10, new=True, started=now - 10)
        self.cycle()
        self.assertEqual(sorted(s["ike_id"] for s in self.sessions()), sorted([a, b]))
        self.assertEqual(VPNUser.objects.get(username="ali").online, 2)
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, "۲ از ۲ دستگاه")
        self.assertNotIn(str(c), [str(s["ike_id"]) for s in self.sessions()])
        self.assertEqual([r["ike_id"] for r in self.live()["sessions"] if str(r["ike_id"]) == str(c)], [])  # not shown live either

        # another login is not affected; one login on many devices is fine without a limit
        self.create(username="bob")
        self.cycle()
        for _ in range(3):
            self.backend.connect("bob", 5, new=True)
        self.cycle()
        self.assertEqual(VPNUser.objects.get(username="bob").online, 3)

    def test_live_page_and_disconnect(self):
        self.create(username="ali")
        self.create(auth_type="cert", username="phone1")
        self.cycle()
        self.backend.connect("ali", 1000)
        self.backend.connect("phone1", 2000, kind="cert")
        self.backend.connect("", 3000, kind="psk", remote_host="198.51.100.9")
        self.backend.connect("", 4000, kind="other")
        self.cycle()
        time.sleep(0.05)
        self.backend.connect("ali", 5_001_000)
        self.cycle()
        live = self.live()
        ali = [s for s in live["sessions"] if s["login"] == "ali"][0]
        self.assertGreater(ali["speed"], 0)
        self.assertEqual(ali["bytes"], 5_001_000)

        page = self.client.get(reverse("live"))
        self.assertContains(page, "http-equiv=\"refresh\"")
        for text in ("ali", "phone1", "PSK", "ناشناس", "198.51.100.9", "10.10.10."):
            self.assertContains(page, text)
        self.assertEqual(page.context["pool_used"], 4)
        self.assertEqual(page.context["pool_size"], 254)

        # «قطع» only creates a request; the worker does it on its next cycle
        self.client.post(reverse("live_disconnect"), {"ike_id": str(ali["ike_id"]), "started": str(ali["started"])})
        self.assertEqual(DisconnectRequest.objects.count(), 1)
        self.assertEqual(len(self.sessions()), 4)
        self.cycle()
        self.assertEqual(DisconnectRequest.objects.count(), 0)
        self.assertEqual([s["username"] for s in self.sessions() if s["username"] == "ali"], [])
        self.assertEqual(len(self.sessions()), 3)

        # a request for a connection that was replaced by another with the same id is ignored
        other = self.backend.connect("ali", 1, new=True)
        self.client.post(reverse("live_disconnect"), {"ike_id": str(other), "started": str(int(time.time()) - 5000)})
        self.cycle()
        self.assertIn(other, [s["ike_id"] for s in self.sessions()])
        self.assertEqual(DisconnectRequest.objects.count(), 0)

        # junk is refused
        self.assertEqual(self.client.post(reverse("live_disconnect"), {"ike_id": "1; rm", "started": "1"}).status_code, 404)

    def test_no_public_ip_in_database(self):
        self.create(username="ali")
        self.cycle()
        self.backend.connect("ali", 10, remote_host="198.51.100.77")
        self.backend.connect("", 10, kind="psk", remote_host="198.51.100.78")
        self.cycle()
        self.cycle()
        dump = "\n".join(connection.connection.iterdump())
        self.assertNotIn("198.51.100", dump)
        self.assertIn("198.51.100.77", (self.tmp / "run/live.json").read_text())

    # ------------------------------------------------------------ PSK
    def test_psk_flow(self):
        self.assertEqual(self.client.get(reverse("psk")).status_code, 200)
        self.cycle()  # startup read
        first = PSKState.get().key
        self.assertEqual(len(first), 24)
        self.assertContains(self.client.get(reverse("psk")), first)

        self.assertEqual(self.client.get(reverse("psk_regenerate")).status_code, 405)  # POST only
        self.backend.connect("", 10, kind="psk", remote_host="198.51.100.5")
        self.cycle()
        page = self.client.get(reverse("psk"))
        self.assertContains(page, "198.51.100.5")  # live PSK devices are listed
        self.client.post(reverse("psk_regenerate"))
        self.assertTrue(PSKState.get().regenerate_requested)
        self.cycle()
        state = PSKState.get()
        self.assertFalse(state.regenerate_requested)
        self.assertNotEqual(state.key, first)
        self.assertEqual(state.key, self.backend.psk_get())
        self.assertIsNotNone(state.changed_at)
        self.assertEqual(self.sessions(), [])  # PSK devices were cut

    # ------------------------------------------------------------ downloads
    def test_downloads(self):
        self.create(auth_type="cert", username="phone1")
        self.create(username="ali")
        self.cycle()
        phone = VPNUser.objects.get(username="phone1")
        ali = VPNUser.objects.get(username="ali")

        r = self.client.get(reverse("cert_download", args=[phone.pk, "phone1.p12"]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), b"FAKE-P12 phone1")
        self.assertEqual(r["Content-Type"], "application/x-pkcs12")
        self.assertIn("attachment", r["Content-Disposition"])

        for bad in ("ali.p12", "phone1.exe", "..%2Fclient%2Fca.pem", "phone1.p12.bak", "phone1.mobileconfig"):
            self.assertEqual(self.client.get(reverse("cert_download", args=[phone.pk, bad])).status_code, 404, bad)
        self.assertEqual(self.client.get("/users/%d/files/../../client/ca.pem" % phone.pk).status_code, 404)
        self.assertEqual(self.client.get(reverse("cert_download", args=[ali.pk, "ali.p12"])).status_code, 404)  # eap user

        for name, ctype in (("ca.pem", "application/x-pem-file"), ("ca.cer", "application/pkix-cert"),
                            ("ca.mobileconfig", "application/x-apple-aspen-config"), ("windows-setup.ps1", "text/plain; charset=utf-8")):
            r = self.client.get(reverse("client_download", args=[name]))
            self.assertEqual((r.status_code, r["Content-Type"]), (200, ctype), name)
        for bad in ("passwd", "..%2Fdb.sqlite3", "phone1.p12", "ca.pem.bak"):
            self.assertEqual(self.client.get("/client/" + bad).status_code, 404, bad)

        page = self.client.get(reverse("user_detail", args=[phone.pk]))
        self.assertContains(page, "phone1.p12")
        self.assertContains(page, VPNUser.objects.get(pk=phone.pk).p12_password)
        self.assertContains(page, "ca.mobileconfig")
        self.assertContains(page, "باید دوباره روی گوشی نصب بشه")
        self.assertNotContains(self.client.get(reverse("user_detail", args=[ali.pk])), "phone1.p12")

    def test_ca_files_only_with_own_ca(self):
        self.backend.configure_server(cert_type="letsencrypt")
        self.create(username="ali")
        self.cycle()
        pk = VPNUser.objects.get(username="ali").pk
        page = self.client.get(reverse("user_detail", args=[pk]))
        self.assertNotContains(page, "ca.mobileconfig")
        self.backend.configure_server(cert_type="own-ca")
        self.cycle()
        self.assertContains(self.client.get(reverse("user_detail", args=[pk])), "ca.mobileconfig")

    def test_logged_out_redirects(self):
        self.create(auth_type="cert", username="phone1")
        self.backend.add_unmanaged("eap", "vpnuser", "PwFromInstall1")
        self.cycle()
        pk = VPNUser.objects.get(username="phone1").pk
        row = UnmanagedLogin.objects.get().pk
        self.client.logout()
        gets = (reverse("dashboard"), reverse("psk"), reverse("live"), reverse("user_create"), reverse("user_detail", args=[pk]),
                reverse("cert_download", args=[pk, "phone1.p12"]), reverse("client_download", args=["ca.pem"]))
        for url in gets:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/login/", r["Location"])
        for url in (reverse("psk_regenerate"), reverse("live_disconnect"), reverse("unmanaged_import", args=[row]),
                    reverse("user_delete", args=[pk]), reverse("user_extend", args=[pk])):
            r = self.client.post(url, {"ike_id": "1", "started": "1"})
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/login/", r["Location"])
        self.assertFalse(PSKState.get().regenerate_requested)
        self.assertEqual(DisconnectRequest.objects.count(), 0)
        self.assertFalse(VPNUser.objects.filter(username="vpnuser").exists())

    def test_dashboard_filters(self):
        self.create(username="ali")
        self.create(auth_type="cert", username="phone1")
        for f, expect in (("all", 2), ("eap", 1), ("cert", 1)):
            r = self.client.get(reverse("dashboard"), {"f": f})
            self.assertEqual(len(r.context["users"]), expect, f)


class CommandTests(TestCase):
    """The real BrooogBackend._run, with a stand-in command (nothing on the server is touched)."""

    def test_already_deleted_is_not_an_error(self):
        from .backend import BackendError, BrooogBackend

        b = BrooogBackend()
        gone = ["sh", "-c", "echo 'no login called x'; exit 1"]
        b._run(gone, already_ok="no login called")  # fine
        with self.assertRaises(BackendError):
            b._run(gone)  # without the tolerance it is an error
        with self.assertRaises(BackendError):
            b._run(["sh", "-c", "echo 'some other failure'; exit 1"], already_ok="no login called")

    def test_secrets_never_in_errors(self):
        from .backend import BackendError, BrooogBackend

        with self.assertRaises(BackendError) as ctx:
            BrooogBackend()._run(["sh", "-c", "echo hunter2hunter2; exit 1", "hunter2hunter2"], secret="hunter2hunter2")
        self.assertNotIn("hunter2hunter2", str(ctx.exception))


class ViciShapeTests(TestCase):
    """BrooogBackend.list_sessions on the shape python-vici returns (values are bytes), modelled on a real
    `swanctl --list-sas` from the server: PSK devices have an EMPTY remote id, the virtual IP is in remote-vips,
    and `established` is seconds ago."""

    def sessions(self, sas):
        from unittest import mock

        from .backend import BrooogBackend

        class FakeVici:
            def list_sas(self):
                return iter(sas)

        class FakeSock:
            def close(self):
                pass

        with mock.patch.object(BrooogBackend, "_session", return_value=(FakeVici(), FakeSock())):
            return BrooogBackend().list_sessions()

    @staticmethod
    def ike(**kw):
        d = {"state": b"ESTABLISHED", "uniqueid": b"1", "remote-id": b"", "remote-host": b"192.0.2.38",
             "remote-vips": [b"10.10.10.3"], "established": b"1207",
             "child-sas": {"brooog-ikev2-1": {"uniqueid": b"95", "bytes-in": b"10495930", "bytes-out": b"174916978"}}}
        d.update(kw)
        return d

    def test_psk_session_as_on_the_server(self):
        (s,) = self.sessions([{"brooog-psk": self.ike()}])
        self.assertEqual((s.kind, s.username, s.virtual_ip, s.remote_host), ("psk", "", "10.10.10.3", "192.0.2.38"))
        self.assertEqual(s.bytes_total, 10495930 + 174916978)
        self.assertAlmostEqual(time.time() - s.started, 1207, delta=5)

    def test_psk_cannot_pose_as_a_user(self):
        (s,) = self.sessions([{"brooog-psk": self.ike(**{"remote-id": b"ali"})}])
        self.assertEqual((s.kind, s.username), ("psk", ""))

    def test_eap_and_cert_sessions(self):
        a, b, c = self.sessions([
            {"brooog-eap": self.ike(uniqueid=b"2", **{"remote-id": b"192.0.2.9", "remote-eap-id": b"arshia"})},
            {"brooog-cert": self.ike(uniqueid=b"3", **{"remote-id": b"CN=phone1"})},
            {"brooog-eap-win": self.ike(uniqueid=b"4", **{"remote-eap-id": b"vpnuser"})},
        ])
        self.assertEqual((a.kind, a.username), ("eap", "arshia"))
        self.assertEqual((b.kind, b.username), ("cert", "phone1"))
        self.assertEqual((c.kind, c.username), ("eap", "vpnuser"))

    def test_not_established_and_missing_fields(self):
        self.assertEqual(self.sessions([{"brooog-psk": self.ike(state=b"CONNECTING")}]), [])
        (s,) = self.sessions([{"brooog-psk": {"state": b"ESTABLISHED", "uniqueid": b"7"}}])  # no vips, no child sas
        self.assertEqual((s.virtual_ip, s.bytes_total), ("", 0))


class ParsingTests(TestCase):
    def test_identity_parsing(self):
        self.assertEqual(cert_username("CN=phone1"), "phone1")
        self.assertEqual(cert_username("C=US, O=x, CN=phone1, E=a@b"), "phone1")
        self.assertEqual(cert_username("phone1"), "phone1")
        self.assertEqual(kind_from_connection("brooog-cert", False), "cert")
        self.assertEqual(kind_from_connection("brooog-psk", False), "psk")
        self.assertEqual(kind_from_connection("brooog-eap-win", True), "eap")
        self.assertEqual(kind_from_connection("something-else", False), "other")

    def test_brooog_formats(self):
        conf = 'HOST="80.253.255.177"\nCERT="own-ca"\nPOOL="10.10.10.0/24"\nDEVICES="apple,android,windows"\nAUTH="eap,psk"\nCERTBOT=""\n'
        c = parse_brooog_conf(conf)
        self.assertEqual((c["HOST"], c["CERT"], c["AUTH"], c["CERTBOT"]), ("80.253.255.177", "own-ca", "eap,psk", ""))
        users = parse_users_file('secrets {\n    eap-1 {\n        id = "vpnuser"\n        secret = "abc123"\n    }\n    eap-2 {\n        id = "a@b.c"\n        secret = "p w#"\n    }\n}\n')
        self.assertEqual(users, {"vpnuser": "abc123", "a@b.c": "p w#"})
        self.assertEqual(parse_openssl_end_date("notAfter=Dec 16 20:25:21 2036 GMT").year, 2036)
        self.assertIsNone(parse_openssl_end_date("garbage"))
        self.assertEqual(pool_hosts("10.10.10.0/24"), 254)
        # the server's real files: the config header comment is junk (brooog's VERSION is overwritten by /etc/os-release)
        real = '# brooog-ikev2 22.04.3 LTS (Jammy Jellyfish)\nHOST="80.253.255.177"\nCERT="own-ca"\nCERTBOT=""\nPOOL="10.10.10.0/24"\nDNS="1.1.1.1,8.8.8.8"\nIFACE="eth0"\nDEVICES="apple,android,windows"\nAUTH="eap,psk"\n'
        c = parse_brooog_conf(real)
        self.assertEqual((c["HOST"], c["CERT"], c["AUTH"], c["DEVICES"]), ("80.253.255.177", "own-ca", "eap,psk", "apple,android,windows"))
