"""PART 1: the short copy message and the one-tap device files (ca.pem, .p12, .mobileconfig, .sswan) by token."""
import base64
import json
import plistlib

from django.core.cache import cache
from django.test import RequestFactory
from django.urls import reverse
from django.utils import translation

from vpn import delivery, profiles
from vpn.models import PanelSettings, ServerInfo, VPNUser
from vpn.views_public import LIMIT_MISS

from .base import Base


def set_msg(**kw):
    PanelSettings.objects.filter(pk=PanelSettings.get().pk).update(**kw)
    from vpn import prefs

    prefs.invalidate()


class OneTapBase(Base):
    def setUp(self):
        super().setUp()
        self.create(username="ali", login_type="eap", password="123456")
        self.create(username="bob", login_type="cert")
        self.create(username="cyrus", login_type="both", password="654321")
        self.cycle()
        self.ali, self.bob, self.cyrus = self.get("ali"), self.get("bob"), self.get("cyrus")
        self.server = ServerInfo.get().address
        self.rf = RequestFactory()

    def msg(self, user, lang="en"):
        req = self.rf.get("/", HTTP_HOST="testserver")
        with translation.override(lang):
            return delivery.short_message(VPNUser.objects.get(pk=user.pk), req)

    def dl(self, user, name):
        return self.client.get(reverse("customer_download", args=[user.token, name]))


class CardTests(OneTapBase):
    def test_card_shows_preview_and_profile_button(self):
        self.client.login(username="admin", password="x" * 12)
        r = self.client.get(reverse("user_delivery", args=[self.ali.pk]) + "?part=card", HTTP_HX_REQUEST="true")
        self.assertContains(r, 'id="msg-preview"')
        self.assertContains(r, "Download iPhone profile")
        self.assertContains(r, reverse("api_user_profile", args=[self.ali.pk, "ali.mobileconfig"]))
        self.assertContains(r, "📲 Setup: http://testserver/i/%s?lang=en" % self.ali.token)


class DownloadTests(OneTapBase):
    def setUp(self):
        super().setUp()
        self.client.logout()

    def test_ca_pem(self):
        r = self.dl(self.ali, "ca.pem")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/x-x509-ca-cert")
        self.assertEqual(r["Content-Disposition"], 'attachment; filename="ca.pem"')
        self.assertIn(b"BEGIN CERTIFICATE", b"".join(r.streaming_content))
        self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow, noarchive")

    def test_p12(self):
        r = self.dl(self.bob, "bob.p12")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/x-pkcs12")
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertEqual(self.dl(self.bob, "cyrus.p12").status_code, 404)  # only their own
        self.assertEqual(self.dl(self.ali, "ali.p12").status_code, 404)  # no certificate login

    def test_mobileconfig(self):
        r = self.dl(self.ali, "ali.mobileconfig")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/x-apple-aspen-config")
        plist = plistlib.loads(r.content)
        kinds = [p["PayloadType"] for p in plist["PayloadContent"]]
        self.assertEqual(kinds, ["com.apple.security.root", "com.apple.vpn.managed"])
        root, vpn = plist["PayloadContent"]
        self.assertEqual(root["PayloadContent"], profiles.ca_der())
        self.assertEqual(vpn["VPNType"], "IKEv2")
        self.assertEqual(vpn["UserDefinedName"], "VPN – ali")
        ike = vpn["IKEv2"]
        self.assertEqual(ike["RemoteAddress"], self.server)
        self.assertEqual(ike["RemoteIdentifier"], self.server)
        self.assertEqual(ike["LocalIdentifier"], "ali")
        self.assertEqual(ike["AuthName"], "ali")
        self.assertEqual(ike["AuthPassword"], "123456")
        self.assertEqual(ike["AuthenticationMethod"], "None")
        self.assertEqual(ike["ExtendedAuthEnabled"], 1)
        self.assertEqual((ike["DisableMOBIKE"], ike["DisableRedirect"], ike["EnablePFS"]), (0, 1, 1))
        self.assertEqual(ike["DeadPeerDetectionRate"], "Medium")
        for sa in ("IKESecurityAssociationParameters", "ChildSecurityAssociationParameters"):
            self.assertEqual(ike[sa], {"EncryptionAlgorithm": "AES-256-GCM", "IntegrityAlgorithm": "SHA2-256",
                                       "DiffieHellmanGroup": 19, "LifeTimeInMinutes": 1440})
        # stable identifiers: downloading again gives the same profile
        again = plistlib.loads(self.dl(self.ali, "ali.mobileconfig").content)
        self.assertEqual(again["PayloadUUID"], plist["PayloadUUID"])
        self.assertEqual([p["PayloadUUID"] for p in again["PayloadContent"]], [p["PayloadUUID"] for p in plist["PayloadContent"]])
        other = plistlib.loads(self.dl(self.cyrus, "cyrus.mobileconfig").content)
        self.assertNotEqual(other["PayloadUUID"], plist["PayloadUUID"])

    def test_mobileconfig_without_password(self):
        set_msg(profile_password=False)
        plist = plistlib.loads(self.dl(self.ali, "ali.mobileconfig").content)
        self.assertNotIn("AuthPassword", plist["PayloadContent"][1]["IKEv2"])
        self.assertNotIn(b"123456", self.dl(self.ali, "ali.mobileconfig").content)

    def test_mobileconfig_letsencrypt_has_no_ca(self):
        ServerInfo.objects.update(cert_type="letsencrypt")
        plist = plistlib.loads(self.dl(self.ali, "ali.mobileconfig").content)
        self.assertEqual([p["PayloadType"] for p in plist["PayloadContent"]], ["com.apple.vpn.managed"])
        self.assertEqual(self.dl(self.ali, "ca.pem").status_code, 404)

    def test_mobileconfig_only_for_eap(self):
        self.assertEqual(self.dl(self.bob, "bob.mobileconfig").status_code, 404)
        self.assertEqual(self.dl(self.ali, "bob.mobileconfig").status_code, 404)

    def test_sswan(self):
        r = self.dl(self.ali, "ali.sswan")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/vnd.strongswan.profile")
        data = json.loads(r.content)
        self.assertEqual(data["type"], "ikev2-eap")
        self.assertEqual(data["local"], {"eap_id": "ali"})
        self.assertEqual(data["remote"]["addr"], self.server)
        self.assertEqual(base64.b64decode(data["remote"]["cert"]), profiles.ca_der())
        self.assertNotIn("123456", r.content.decode())  # strongSwan profiles never carry the password
        data = json.loads(self.dl(self.bob, "bob.sswan").content)
        self.assertEqual(data["type"], "ikev2-cert")
        # the passwordless copy the worker made, never the password-protected NAME.p12
        nopw = (self.tmp / "certs" / "bob" / "bob-nopw.p12").read_bytes()
        self.assertEqual(base64.b64decode(data["local"]["p12"]), nopw)
        self.assertNotEqual(nopw, (self.tmp / "certs" / "bob" / "bob.p12").read_bytes())

    def test_wrong_or_regenerated_token(self):
        old = self.ali.token
        self.client.login(username="admin", password="x" * 12)
        self.client.post(reverse("user_token_regenerate", args=[self.ali.pk]))
        self.client.logout()
        self.assertNotEqual(self.get("ali").token, old)
        for name in ("ca.pem", "ali.mobileconfig", "ali.sswan"):
            self.assertEqual(self.client.get(reverse("customer_download", args=[old, name])).status_code, 404)
            self.assertEqual(self.dl(self.get("ali"), name).status_code, 200)
        self.assertEqual(self.client.get(reverse("customer_download", args=["x" * 43, "ca.pem"])).status_code, 404)
        self.assertEqual(self.dl(self.ali.__class__.objects.get(pk=self.ali.pk), "other.txt").status_code, 404)

    def test_rate_limit(self):
        cache.clear()
        for _ in range(LIMIT_MISS[0]):
            self.assertEqual(self.client.get(reverse("customer_download", args=["y" * 43, "ca.pem"])).status_code, 404)
        self.assertEqual(self.dl(self.ali, "ca.pem").status_code, 429)  # blocked, even with a right link

    def test_admin_profile_needs_login(self):
        url = reverse("api_user_profile", args=[self.ali.pk, "ali.mobileconfig"])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.login(username="admin", password="x" * 12)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/x-apple-aspen-config")

    def test_customer_page_buttons(self):
        r = self.client.get(reverse("customer", args=[self.ali.token]))
        self.assertContains(r, "Install on iPhone")
        self.assertContains(r, "Safari")
        self.assertContains(r, reverse("customer_download", args=[self.ali.token, "ali.mobileconfig"]))
        self.assertContains(r, "strongSwan app (one file)")
        self.assertContains(r, reverse("customer_download", args=[self.ali.token, "ali.sswan"]))
        self.assertNotContains(r, 'id="msg-preview"')  # the admin's preview is not on the customer page
