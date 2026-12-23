"""deploy/brooog-cert.py: certificate logins turned on without reinstalling brooog or restarting strongSwan."""
import importlib.util
import io
import re
import shutil
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from django.test import SimpleTestCase

spec = importlib.util.spec_from_file_location("brooog_cert", Path(__file__).resolve().parents[2] / "deploy" / "brooog-cert.py")
brooog_cert = importlib.util.module_from_spec(spec)
spec.loader.exec_module(brooog_cert)

COMMON = """        version = 2
        proposals = aes256gcm16-prfsha384-ecp384,aes256-sha256-modp2048
        pools = brooog-pool
        send_cert = always
        fragmentation = yes
        unique = never
        dpd_delay = 30s
        rekey_time = 0s
        mobike = yes"""
CHILD = """        children {
            brooog-ikev2 {
                local_ts = 0.0.0.0/0
                esp_proposals = aes256gcm16-ecp256,aes256-sha256
                rekey_time = 0s
                dpd_action = clear
            }
        }"""
# what brooog-ikev2.sh 2.0 writes for AUTH=eap,psk (write_swanctl)
MAIN = """# brooog-ikev2 2.0 - IKEv2 for: iPhone, iPad, Mac/Android/Windows. Sign-in: eap,psk. https://brooog.com/ikev2
connections {

    # username + password (EAP-MSCHAPv2); the server proves itself with its certificate
    brooog-eap {
%s
        local {
            auth = pubkey
            certs = server.crt
            id = vpn.example.com
        }
        remote {
            auth = eap-mschapv2
            eap_id = %%any
        }
%s
    }

    # the pre-shared key (brooog-ikev2 --psk); any Local ID
    brooog-psk {
%s
        local {
            auth = psk
            id = vpn.example.com
        }
        remote {
            auth = psk
            id = %%any
        }
%s
    }
}
pools {
    brooog-pool {
        addrs = 10.10.10.0/24
        dns = 1.1.1.1,8.8.8.8
    }
}
""" % (COMMON, CHILD, COMMON, CHILD)
CONF = 'HOST="vpn.example.com"\nCERT="own-ca"\nCERTBOT=""\nPOOL="10.10.10.0/24"\nDNS="1.1.1.1,8.8.8.8"\nIFACE="eth0"\nDEVICES="apple,android,windows"\nAUTH="eap,psk"\n'


class BrooogCertTests(SimpleTestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.dir), True)
        self.sw = self.dir / "swanctl"
        for sub in ("conf.d", "x509", "x509ca", "x509crl"):
            (self.sw / sub).mkdir(parents=True)
        (self.sw / "conf.d" / "brooog-ikev2.conf").write_text(MAIN)
        (self.sw / "x509ca" / "ca.crt").write_text("CA")
        (self.sw / "x509" / "server.crt").write_text("SERVER")
        self.conf = self.dir / "brooog-ikev2.conf"
        self.conf.write_text(CONF)

    def run_it(self, *extra):
        out = io.StringIO()
        with redirect_stdout(out):
            code = brooog_cert.main(["--swanctl-dir", str(self.sw), "--conf", str(self.conf), "--no-load", *extra])
        return code, out.getvalue()

    def test_adds_the_cert_connection_like_brooog(self):
        self.assertEqual(self.run_it("--check")[0], 1)
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertIn("certificate logins are ON", out)
        self.assertIn("strongSwan was not restarted", out)
        new = (self.sw / "conf.d" / "brooog-cert.conf").read_text()
        block = new[new.index("brooog-cert {"):]
        for line in COMMON.splitlines() + CHILD.splitlines():  # the same settings as brooog's own connections
            self.assertIn(line.strip(), block)
        self.assertRegex(block, r"local \{\s+auth = pubkey\s+certs = server.crt\s+id = vpn.example.com\s+\}")
        self.assertRegex(block, r"remote \{\s+auth = pubkey\s+cacerts = ca.crt\s+revocation = strict\s+\}")
        self.assertNotIn("eap", block)
        self.assertEqual(new.count("{"), new.count("}"))
        self.assertEqual(oct((self.sw / "conf.d" / "brooog-cert.conf").stat().st_mode & 0o777), "0o600")
        self.assertIn('AUTH="eap,psk,cert"', self.conf.read_text())
        self.assertEqual((self.sw / "conf.d" / "brooog-ikev2.conf").read_text(), MAIN)  # brooog's file untouched
        self.assertEqual(self.run_it("--check")[0], 0)
        code, out = self.run_it()  # running again changes nothing
        self.assertEqual((code, "already on" in out), (0, True))
        self.assertEqual(self.conf.read_text().count("cert"), 1)

    def test_psk_only_server_uses_the_psk_connection(self):
        main = MAIN
        start = main.index("    # username + password")
        end = main.index("    # the pre-shared key")
        (self.sw / "conf.d" / "brooog-ikev2.conf").write_text(main[:start] + main[end:])
        self.assertEqual(self.run_it()[0], 0)
        self.assertIn("pools = brooog-pool", (self.sw / "conf.d" / "brooog-cert.conf").read_text())

    def test_refuses_without_android_or_ca(self):
        self.conf.write_text(CONF.replace("apple,android,windows", "apple,windows"))
        code, out = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("Android only", out)
        self.conf.write_text(CONF)
        (self.sw / "x509ca" / "ca.crt").unlink()
        self.assertEqual(self.run_it()[0], 1)
        self.assertFalse((self.sw / "conf.d" / "brooog-cert.conf").exists())
        self.assertIn('AUTH="eap,psk"', self.conf.read_text())

    def test_server_that_already_has_cert(self):
        self.conf.write_text(re.sub(r'AUTH="[^"]*"', 'AUTH=""', CONF))  # empty AUTH = everything (brooog's rule)
        (self.sw / "conf.d" / "brooog-ikev2.conf").write_text(MAIN.replace("brooog-psk {", "brooog-cert {"))
        code, out = self.run_it()
        self.assertEqual((code, "already on" in out), (0, True))
        self.assertFalse((self.sw / "conf.d" / "brooog-cert.conf").exists())
