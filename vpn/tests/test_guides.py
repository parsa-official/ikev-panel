"""Setup guides for the phones' and PCs' BUILT-IN VPN clients, in English and Persian."""
from django.urls import reverse

from .base import HTMX, Base


class GuideTests(Base):
    def card(self, user):
        return self.client.get(reverse("user_delivery", args=[user.pk]), **HTMX).context["d"]

    def steps(self, d, key):
        tab = [t for t in d["tabs"] if t["key"] == key][0]
        return [(s["title"], " ".join(s["items"])) for s in tab["sections"]], tab

    def setUp(self):
        super().setUp()
        self.both = self.make("user01", "both", password="123456")
        self.cycle()

    def test_apple_steps(self):
        sections, tab = self.steps(self.card(self.both), "apple")
        text = sections[0][1]
        for needle in ("ca.mobileconfig", "VPN & Device Management", "Certificate Trust Settings", "Add VPN Configuration",
                       "Type: IKEv2", "Server: vpn.example.test", "Remote ID: vpn.example.test", "Local ID: leave it empty",
                       "User Authentication: Username"):
            self.assertIn(needle, text)
        self.assertEqual([f["name"] for f in tab["files"]], ["ca.mobileconfig"])

    def test_android_with_the_p12_file(self):
        sections, tab = self.steps(self.card(self.both), "android")
        new, old = sections
        self.assertEqual(new[0], "Android 11 and newer")
        for needle in ("user01.p12", "VPN & app user certificate", "file password", "IKEv2/IPSec RSA", "Server identifier: vpn.example.test",
                       "IPSec user certificate", "no separate CA file"):
            self.assertIn(needle, new[1])
        self.assertNotIn("ca.pem", new[1])
        self.assertEqual(old[0], "Android 10 and older")
        self.assertIn("strongSwan app from Google Play", old[1])
        self.assertEqual([f["name"] for f in tab["files"]], ["user01.p12"])

    def test_android_with_username_and_password(self):
        u = self.make("user02", "eap", password="654321")
        sections, tab = self.steps(self.card(u), "android")
        new, old = sections
        for needle in ("ca.pem", "CA certificate", "Encryption & credentials", "IKEv2/IPSec MSCHAPv2", "Server identifier: vpn.example.test"):
            self.assertIn(needle, new[1])
        self.assertIn("strongSwan app from Google Play", old[1])
        self.assertEqual([f["name"] for f in tab["files"]], ["ca.pem"])

    def test_windows_steps(self):
        sections, tab = self.steps(self.card(self.both), "windows")
        text = sections[0][1]
        for needle in ("ca.cer", "Local Machine", "Trusted Root Certification Authorities", "windows-setup.ps1", "as administrator",
                       "VPN type: IKEv2", "User name and password"):
            self.assertIn(needle, text)
        self.assertEqual(sorted(f["name"] for f in tab["files"]), ["ca.cer", "windows-setup.ps1"])

    def test_a_server_with_a_public_certificate_needs_no_ca_steps(self):
        self.backend.configure_server(cert_type="letsencrypt")
        self.cycle()
        d = self.card(self.both)
        everything = " ".join(i for t in d["tabs"] for s in t["sections"] for i in s["items"])
        for needle in ("ca.mobileconfig", "ca.pem", "ca.cer", "Certificate Trust Settings", "Trusted Root"):
            self.assertNotIn(needle, everything)
        self.assertIn("windows-setup.ps1", everything)

    def test_the_brand_note_is_said_once(self):
        r = self.client.get(reverse("user_delivery", args=[self.both.pk]), **HTMX)
        self.assertEqual(r.content.decode().count("Menu names differ a little between phone brands"), 1)

    def test_persian_guides(self):
        self.use_language("fa")
        d = self.card(self.both)
        every = " ".join(i for t in d["tabs"] for s in t["sections"] for i in s["items"])
        for needle in ("اندروید ۱۱ و جدیدتر" if False else "VPN & app user certificate", "IKEv2/IPSec RSA", "Add VPN Configuration", "strongSwan"):
            self.assertIn(needle, every)
        titles = [s["title"] for t in d["tabs"] for s in t["sections"] if s["title"]]
        self.assertIn("اندروید ۱۱ و جدیدتر", titles)
        self.assertIn("اندروید ۱۰ و قدیمی‌تر", titles)
        self.assertIn("نوع", every)  # translated prose around the untranslated menu names
        self.assertIn("vpn.example.test", every)
        self.assertNotIn("%(", every)
        self.assertIn("اسم منوها بین برندهای گوشی", d["brand_note"])
