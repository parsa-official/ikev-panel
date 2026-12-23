"""The strongSwan one-file import never asks for a password: the worker's passwordless copy of the certificate
(real openssl), the .sswan for certificate vs password users, and «Add Android file login» (single and bulk)."""
import base64
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import mock, skipUnless

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from vpn import certconv, profiles, worker
from vpn.backend import BrooogBackend, BackendError
from vpn.models import ServerInfo, VPNUser

from .base import Base
from .test_api import ApiBase

HAVE_OPENSSL = shutil.which("openssl") is not None
P12_PASSWORD = "Xy7pQ2mN9sKw"


def ossl(*args, check=True):
    return subprocess.run(["openssl", *args], stdin=subprocess.DEVNULL, capture_output=True, check=check)


def legacy():
    return ["-legacy"] if certconv.has_legacy() else []


def make_brooog_files(folder, name, password=P12_PASSWORD, old_algorithms=False):
    """What brooog leaves on the server: a CA, NAME.p12 (client cert + key + CA chain, with a password) and NAME.pass."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ca_key, ca_crt = folder / "ca.key", folder / "ca.pem"
    key, csr, crt = folder / "c.key", folder / "c.csr", folder / "c.crt"
    ec = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
    ossl("req", "-x509", *ec, "-keyout", str(ca_key), "-out", str(ca_crt), "-days", "30", "-subj", "/CN=Test VPN CA")
    ossl("req", "-new", *ec, "-keyout", str(key), "-out", str(csr), "-subj", "/CN=%s" % name)
    ossl("x509", "-req", "-in", str(csr), "-CA", str(ca_crt), "-CAkey", str(ca_key), "-CAcreateserial", "-out", str(crt), "-days", "30")
    (folder / ("%s.pass" % name)).write_text(password + "\n")
    p12 = folder / ("%s.p12" % name)
    algos = (legacy() + ["-keypbe", "PBE-SHA1-RC2-40", "-certpbe", "PBE-SHA1-RC2-40"]) if old_algorithms else []
    ossl("pkcs12", "-export", *algos, "-inkey", str(key), "-in", str(crt), "-certfile", str(ca_crt), "-name", name,
         "-passout", "pass:%s" % password, "-out", str(p12))
    for f in (ca_key, key, csr, crt):
        f.unlink()
    return p12, ca_crt


def opens_without_password(data):
    with tempfile.NamedTemporaryFile(suffix=".p12") as f:
        f.write(data)
        f.flush()
        return ossl("pkcs12", *legacy(), "-in", f.name, "-passin", "pass:", "-noout", check=False).returncode == 0


def p12_info(data):
    with tempfile.NamedTemporaryFile(suffix=".p12") as f:
        f.write(data)
        f.flush()
        return ossl("pkcs12", *legacy(), "-in", f.name, "-passin", "pass:", "-info", "-nodes").stdout.decode() + \
            ossl("pkcs12", *legacy(), "-in", f.name, "-passin", "pass:", "-info", "-noout").stderr.decode()


@skipUnless(HAVE_OPENSSL, "openssl is not installed")
class ConverterTests(SimpleTestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.dir), True)
        self.scratch = self.dir / "tmp"  # where the converter's private temp folder goes, to check it is cleaned up
        self.scratch.mkdir()
        patcher = mock.patch.object(tempfile, "tempdir", str(self.scratch))
        patcher.start()
        self.addCleanup(patcher.stop)

    def check(self, data, name="phone1"):
        self.assertTrue(opens_without_password(data))
        info = p12_info(data)
        self.assertEqual(info.count("BEGIN CERTIFICATE"), 1)  # the client certificate only, no CA chain
        self.assertIn("subject=CN = %s" % name, info)
        self.assertIn("BEGIN PRIVATE KEY", info)
        self.assertIn("pbeWithSHA1And3-KeyTripleDES-CBC", info)  # Android-compatible algorithms
        self.assertIn("MAC: sha1", info)
        self.assertEqual(list(self.scratch.iterdir()), [])  # the temp folder (and the plain key) are gone

    def test_modern_p12(self):
        p12, _ca = make_brooog_files(self.dir, "phone1")
        self.assertNotEqual(ossl("pkcs12", *legacy(), "-in", str(p12), "-passin", "pass:", "-noout", check=False).returncode, 0)
        self.check(certconv.passwordless_p12(p12, self.dir / "phone1.pass", "phone1"))

    def test_old_algorithm_p12(self):
        p12, _ca = make_brooog_files(self.dir, "phone1", old_algorithms=True)
        self.check(certconv.passwordless_p12(p12, self.dir / "phone1.pass", "phone1"))

    def test_openssl_without_legacy_option(self):
        p12, _ca = make_brooog_files(self.dir, "phone1")
        with mock.patch.object(certconv, "has_legacy", return_value=False):
            data = certconv.passwordless_p12(p12, self.dir / "phone1.pass", "phone1")
        self.check(data)

    def test_legacy_provider_missing_falls_back(self):
        p12, _ca = make_brooog_files(self.dir, "phone1")
        real = certconv._convert

        def no_provider(p12, passin, env, name, tmp, use_legacy, openssl):
            if use_legacy:
                raise certconv.ConvertError("openssl pkcs12 failed: unable to load provider legacy")
            return real(p12, passin, env, name, tmp, use_legacy, openssl)

        with mock.patch.object(certconv, "has_legacy", return_value=True), mock.patch.object(certconv, "_convert", no_provider):
            self.check(certconv.passwordless_p12(p12, self.dir / "phone1.pass", "phone1"))

    def test_password_from_the_database_when_the_pass_file_is_missing(self):
        p12, _ca = make_brooog_files(self.dir, "phone1")
        (self.dir / "phone1.pass").unlink()
        self.check(certconv.passwordless_p12(p12, self.dir / "phone1.pass", "phone1", password=P12_PASSWORD))
        with self.assertRaises(certconv.ConvertError):
            certconv.passwordless_p12(p12, self.dir / "phone1.pass", "phone1")

    def test_wrong_password_never_shows_it(self):
        p12, _ca = make_brooog_files(self.dir, "phone1")
        (self.dir / "phone1.pass").write_text("WrongWrong99\n")
        with self.assertRaises(certconv.ConvertError) as ctx:
            certconv.passwordless_p12(p12, self.dir / "phone1.pass", "phone1")
        self.assertNotIn("WrongWrong99", str(ctx.exception))
        self.assertEqual(list(self.scratch.iterdir()), [])


@skipUnless(HAVE_OPENSSL, "openssl is not installed")
class WorkerTests(Base):
    """The root worker with the REAL brooog backend code on real files (only the folders are moved to a temp dir)."""

    def setUp(self):
        super().setUp()
        self.cycle()  # server info + the CA files from the fake backend
        self.server_dir = self.tmp / "brooog"
        p12, ca = make_brooog_files(self.server_dir, "phone1")
        o = override_settings(VPN_CLIENT_DIR=self.server_dir, VPN_CERT_CLIENTS_DIR=self.server_dir)
        o.enable()
        self.addCleanup(o.disable)
        (self.tmp / "client").mkdir(exist_ok=True)
        shutil.copy(str(ca), str(self.tmp / "client" / "ca.pem"))  # what sync_client_files copies on a real server
        self.user = VPNUser.objects.create(username="phone1", has_eap=False, has_cert=True, cert_provisioned=True, cert_generation=1,
                                           p12_password=P12_PASSWORD, password="")
        self.brooog = BrooogBackend()

    def sync(self):
        user = VPNUser.objects.get(pk=self.user.pk)
        ops = [0]
        worker._sync_cert(self.brooog, user, True, ops)
        return VPNUser.objects.get(pk=self.user.pk), ops[0]

    def nopw(self):
        return self.tmp / "certs" / "phone1" / "phone1-nopw.p12"

    def test_builds_the_passwordless_copy(self):
        user, ops = self.sync()
        self.assertEqual((user.files_ready, user.nopw_generation, user.nopw_ready, ops), (True, 1, True, 1))
        data = self.nopw().read_bytes()
        self.assertTrue(opens_without_password(data))
        self.assertEqual(oct(self.nopw().stat().st_mode & 0o777), "0o640")
        # the original .p12 is copied unchanged for the built-in Android VPN (with its password)
        self.assertEqual((self.tmp / "certs/phone1/phone1.p12").read_bytes(), (self.server_dir / "phone1.p12").read_bytes())
        self.assertEqual(self.sync()[1], 0)  # done once, not every cycle

    def test_sswan_of_a_certificate_user(self):
        user, _ops = self.sync()
        raw = profiles.sswan(user).decode()
        data = json.loads(raw)
        self.assertEqual(data["type"], "ikev2-cert")
        self.assertEqual(data["remote"], {"addr": ServerInfo.get().address, "id": ServerInfo.get().address,
                                          "cert": base64.b64encode(profiles.ca_der()).decode()})
        p12 = base64.b64decode(data["local"]["p12"])
        self.assertEqual(p12, self.nopw().read_bytes())
        self.assertNotEqual(p12, (self.server_dir / "phone1.p12").read_bytes())  # never the password-protected file
        self.assertTrue(opens_without_password(p12))
        self.assertNotIn(P12_PASSWORD, raw)
        self.assertNotIn("pass", raw.lower())

    def test_rebuilt_when_the_certificate_is_reissued(self):
        self.sync()
        first = self.nopw().read_bytes()
        make_brooog_files(self.server_dir, "phone1", password="NewPass12345")  # brooog made a new certificate
        VPNUser.objects.filter(pk=self.user.pk).update(cert_generation=2, files_ready=False, p12_password="NewPass12345")
        self.assertFalse(VPNUser.objects.get(pk=self.user.pk).nopw_ready)  # the old copy is never used for the new one
        user, _ops = self.sync()
        self.assertEqual(user.nopw_generation, 2)
        self.assertNotEqual(self.nopw().read_bytes(), first)
        self.assertTrue(opens_without_password(self.nopw().read_bytes()))

    def test_missing_copy_is_made_again(self):  # e.g. a panel updated from v2.2: certificates exist, copies do not
        self.sync()
        self.nopw().unlink()
        user, ops = self.sync()
        self.assertEqual((ops, user.nopw_ready), (1, True))
        self.assertTrue(self.nopw().is_file())

    def test_failure_is_reported_and_retried(self):
        (self.server_dir / "phone1.pass").write_text("wrong-password\n")
        VPNUser.objects.filter(pk=self.user.pk).update(p12_password="")
        with self.assertRaises(BackendError) as ctx:
            self.sync()
        self.assertIn("passwordless copy of phone1.p12", str(ctx.exception))
        user = VPNUser.objects.get(pk=self.user.pk)
        self.assertEqual((user.files_ready, user.nopw_ready), (True, False))  # the .p12 download still works
        self.assertIsNone(profiles.sswan_kind(user))  # no .sswan with a password-protected file inside
        with self.assertRaises(profiles.ProfileUnavailable):
            profiles.sswan(user)
        self.assertFalse(self.nopw().exists())


class FakeCycleTests(Base):
    """The same rules through full worker cycles (fake backend)."""

    def test_new_reissued_and_revoked(self):
        self.create(username="bob", login_type="cert")
        self.cycle()
        bob = self.get("bob")
        nopw = self.tmp / "certs/bob/bob-nopw.p12"
        self.assertEqual((bob.cert_generation, bob.nopw_generation, nopw.is_file()), (1, 1, True))
        VPNUser.objects.filter(pk=bob.pk).update(has_cert=False, has_eap=True, password="123456")  # login switched off
        self.cycle()
        bob = self.get("bob")
        self.assertEqual((bob.nopw_generation, nopw.exists()), (0, False))
        VPNUser.objects.filter(pk=bob.pk).update(has_cert=True)  # and on again: a NEW certificate
        self.cycle()
        bob = self.get("bob")
        self.assertEqual((bob.cert_generation, bob.nopw_generation, bob.nopw_ready, nopw.is_file()), (2, 2, True, True))

    def test_both_login_falls_back_to_eap_until_the_copy_exists(self):
        self.create(username="cyrus", login_type="both", password="654321")
        self.cycle()
        cyrus = self.get("cyrus")
        self.assertEqual(profiles.sswan_kind(cyrus), "cert")
        VPNUser.objects.filter(pk=cyrus.pk).update(nopw_generation=0)
        cyrus = self.get("cyrus")
        self.assertEqual(profiles.sswan_kind(cyrus), "eap")
        self.assertEqual(json.loads(profiles.sswan(cyrus))["type"], "ikev2-eap")

    def test_the_copy_is_never_a_download_of_its_own(self):
        self.create(username="bob", login_type="cert")
        self.cycle()
        bob = self.get("bob")
        self.client.logout()
        for view in ("customer_file", "customer_download"):
            self.assertEqual(self.client.get(reverse(view, args=[bob.token, "bob-nopw.p12"])).status_code, 404)


class SswanNoPasswordTests(Base):
    def test_no_password_anywhere_for_both_kinds(self):
        self.create(username="ali", login_type="eap", password="123456")
        self.create(username="bob", login_type="cert")
        self.create(username="cyrus", login_type="both", password="654321")
        self.cycle()
        for name, kind in (("ali", "ikev2-eap"), ("bob", "ikev2-cert"), ("cyrus", "ikev2-cert")):
            user = self.get(name)
            raw = profiles.sswan(user).decode()
            self.assertEqual(json.loads(raw)["type"], kind)
            for secret in (user.password, user.p12_password):
                if secret:
                    self.assertNotIn(secret, raw, name)
            self.assertNotIn("password", raw.lower(), name)


class AddCertLoginTests(ApiBase):
    def setUp(self):
        super().setUp()
        self.create(username="ali", login_type="eap", password="123456")
        self.create(username="cyrus", login_type="both", password="654321")
        self.create(username="dana", login_type="eap", password="111222")
        self.cycle()

    def test_bulk_action(self):
        ids = [self.get(n).pk for n in ("ali", "cyrus", "dana")]
        r = self.api("post", "api_users_bulk_action", {"ids": ids, "action": "add_cert"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()["done"], r.json()["skipped"]), (2, 1))  # cyrus already has it
        self.cycle()
        for name, password in (("ali", "123456"), ("dana", "111222")):
            u = self.get(name)
            # the password login is untouched: same password, still on the server
            self.assertEqual((u.has_eap, u.has_cert, u.password, u.synced_password, u.eap_provisioned), (True, True, password, password, True))
            self.assertEqual((u.cert_provisioned, u.files_ready, u.nopw_ready), (True, True, True))
            self.assertEqual(profiles.sswan_kind(u), "cert")
        self.assertEqual(set(self.backend._load()["certs"]), {"ali", "cyrus", "dana"})
        self.assertEqual(self.backend._load()["users"]["ali"], "123456")

    def test_single_action_and_the_share_hint(self):
        ali = self.get("ali")
        d = self.api("get", "api_user_delivery", args=[ali.pk]).json()
        self.assertTrue(d["android_hint"])
        self.assertFalse(self.api("get", "api_user_delivery", args=[self.get("cyrus").pk]).json()["android_hint"])
        r = self.api("post", "api_user_action", {"action": "add_cert"}, args=[ali.pk])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["user"]["has_cert"])
        d = self.api("get", "api_user_delivery", args=[ali.pk]).json()
        self.assertFalse(d["android_hint"])
        self.assertTrue(d["pending"])  # the worker is making it
        self.assertEqual(self.api("post", "api_user_action", {"action": "add_cert"}, args=[ali.pk]).status_code, 400)
        self.cycle()
        self.assertFalse(self.api("get", "api_user_delivery", args=[ali.pk]).json()["pending"])

    def test_refused_when_the_server_has_no_certificate_login(self):
        self.backend.configure_server(auth=["eap", "psk"])
        self.cycle()
        ali = self.get("ali")
        self.assertFalse(self.api("get", "api_user_delivery", args=[ali.pk]).json()["android_hint"])
        r = self.api("post", "api_users_bulk_action", {"ids": [ali.pk], "action": "add_cert"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("brooog-ikev2 --auth", r.json()["detail"])
        self.assertEqual(self.api("post", "api_user_action", {"action": "add_cert"}, args=[ali.pk]).status_code, 400)
        self.assertFalse(self.get("ali").has_cert)

    def test_reserved_name(self):
        self.create(username="ca", login_type="eap", password="333444")
        self.cycle()
        ca = self.get("ca")
        self.assertFalse(self.api("get", "api_user_delivery", args=[ca.pk]).json()["android_hint"])
        self.assertEqual(self.api("post", "api_user_action", {"action": "add_cert"}, args=[ca.pk]).status_code, 400)

    def test_new_users_default_to_both(self):
        meta = self.api("get", "api_meta").json()
        self.assertEqual(meta["settings"]["default_login"], "both")
        self.assertEqual(meta["settings"]["login_default"], "both")  # what the create drawer starts with
        self.backend.configure_server(auth=["eap", "psk"])
        self.cycle()
        self.assertEqual(self.api("get", "api_meta").json()["settings"]["login_default"], "eap")
