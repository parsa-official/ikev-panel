"""Parsers, the vici session shape, command handling and the env-file editor (no database needed for most)."""

import tempfile
import time
from pathlib import Path

from django.test import TestCase, override_settings

from vpn import hostctl
from vpn.backend import (
    cert_username, kind_from_connection, parse_brooog_conf, parse_openssl_end_date, parse_users_file, pool_hosts,
)


class CommandTests(TestCase):
    """The real BrooogBackend._run, with a stand-in command (nothing on the server is touched)."""

    def test_already_deleted_is_not_an_error(self):
        from vpn.backend import BackendError, BrooogBackend

        b = BrooogBackend()
        gone = ["sh", "-c", "echo 'no login called x'; exit 1"]
        b._run(gone, already_ok="no login called")  # fine
        with self.assertRaises(BackendError):
            b._run(gone)  # without the tolerance it is an error
        with self.assertRaises(BackendError):
            b._run(["sh", "-c", "echo 'some other failure'; exit 1"], already_ok="no login called")

    def test_secrets_never_in_errors(self):
        from vpn.backend import BackendError, BrooogBackend

        with self.assertRaises(BackendError) as ctx:
            BrooogBackend()._run(["sh", "-c", "echo hunter2hunter2; exit 1", "hunter2hunter2"], secret="hunter2hunter2")
        self.assertNotIn("hunter2hunter2", str(ctx.exception))


class ViciShapeTests(TestCase):
    """BrooogBackend.list_sessions on the shape python-vici returns (values are bytes), modelled on a real
    `swanctl --list-sas` from the server: PSK devices have an EMPTY remote id, the virtual IP is in remote-vips,
    and `established` is seconds ago."""

    def sessions(self, sas):
        from unittest import mock

        from vpn.backend import BrooogBackend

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


class EnvFileTests(TestCase):
    """hostctl edits /etc/ikevpanel.env without losing anything else."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, str(self.dir), True)
        self.env = self.dir / "ikevpanel.env"
        self.env.write_text(
            "DJANGO_SECRET_KEY=s3cr3t-with=equals\n# a comment\nPANEL_BIND=0.0.0.0:8090\n"
            "DJANGO_ALLOWED_HOSTS=80.253.255.177,beta.nzonzi.shop,127.0.0.1,localhost\n"
            "DJANGO_CSRF_TRUSTED_ORIGINS=https://80.253.255.177:8090,https://beta.nzonzi.shop:8090\n"
            "PANEL_HTTPS=1\nVPN_ADD_USER_CMD=\"brooog-ikev2 --add-user {username} {password}\"\n"
        )
        self.env.chmod(0o640)

    def test_read(self):
        lines, values = hostctl.read_env(self.env)
        self.assertEqual(values["PANEL_BIND"], "0.0.0.0:8090")
        self.assertEqual(values["DJANGO_SECRET_KEY"], "s3cr3t-with=equals")
        self.assertEqual(values["VPN_ADD_USER_CMD"], "brooog-ikev2 --add-user {username} {password}")  # quotes removed
        self.assertNotIn("# a comment", values)

    def test_update_access_keeps_everything_else(self):
        url = hostctl.update_access(self.env, 8443, "panel.example.org")
        self.assertEqual(url, "https://panel.example.org:8443")
        _lines, v = hostctl.read_env(self.env)
        self.assertEqual(v["PANEL_BIND"], "0.0.0.0:8443")  # the bind address is kept, only the port moves
        self.assertEqual(v["DJANGO_ALLOWED_HOSTS"], "panel.example.org,80.253.255.177,beta.nzonzi.shop,127.0.0.1,localhost")
        self.assertEqual(v["DJANGO_CSRF_TRUSTED_ORIGINS"],
                         "https://panel.example.org:8443,https://80.253.255.177:8443,https://beta.nzonzi.shop:8443")
        self.assertEqual(v["DJANGO_SECRET_KEY"], "s3cr3t-with=equals")
        text = self.env.read_text()
        self.assertIn("# a comment", text)
        self.assertIn('VPN_ADD_USER_CMD="brooog-ikev2 --add-user {username} {password}"', text)  # untouched line, quotes kept
        self.assertEqual(oct(self.env.stat().st_mode & 0o777), "0o640")

    def test_same_address_new_port_only(self):
        url = hostctl.update_access(self.env, 9443, "")
        self.assertEqual(url, "https://80.253.255.177:9443")
        _l, v = hostctl.read_env(self.env)
        self.assertEqual(v["DJANGO_ALLOWED_HOSTS"].split(",")[:2], ["80.253.255.177", "beta.nzonzi.shop"])

    def test_http_when_no_tls(self):
        plain = self.dir / "plain.env"
        plain.write_text("PANEL_BIND=127.0.0.1:8000\n")
        url = hostctl.update_access(plain, 8100, "x.example.org")
        self.assertEqual(url, "http://x.example.org:8100")
        _l, v = hostctl.read_env(plain)
        self.assertEqual((v["PANEL_BIND"], v["DJANGO_CSRF_TRUSTED_ORIGINS"]), ("127.0.0.1:8100", "http://x.example.org:8100"))

    def test_set_env_adds_missing_keys(self):
        hostctl.set_env(self.env, {"PANEL_TLS_CERT": "/x/c.crt"})
        self.assertEqual(hostctl.read_env(self.env)[1]["PANEL_TLS_CERT"], "/x/c.crt")

    def test_port_and_address_validation(self):
        listening = {8090, 5432}
        hostctl.validate_port(8090, 8090, listening)  # keeping the current port is fine
        hostctl.validate_port(8443, 8090, listening)
        for bad in (80, 443, 3000, 22, 500, 4500, 0, 70000, 1023, 5432, "8000", None):
            with self.assertRaises(hostctl.AccessError, msg=str(bad)):
                hostctl.validate_port(bad, 8090, listening)
        for ok in ("", "vpn.example.com", "80.253.255.177", "beta.nzonzi.shop"):
            hostctl.validate_address(ok)
        for bad in ("http://x.com", "x.com:8090", "bad host", "a/b", "-x.com", "x" * 300):
            with self.assertRaises(hostctl.AccessError, msg=bad):
                hostctl.validate_address(bad)
