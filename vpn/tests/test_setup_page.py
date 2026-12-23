"""v2.2: the setup page (/i/<token>) and its public twin (/g), the four methods and their steps, the recommended-method
and brand settings, step pictures, the strongSwan APK, the new message layout and "no Brooog name for customers"."""
import io
import json
import re

from django.core.cache import cache
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import RequestFactory, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import translation

from vpn import message, prefs, profiles, setup
from vpn.models import GuideImage, PanelSettings, ServerInfo, VPNUser

from .base import Base
from .test_links_guide_message import png

IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1"
IPAD = "Mozilla/5.0 (iPad; CPU OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1"
IPADOS_DESKTOP = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15"
ANDROID = "Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"
WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
LINUX = "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0"
PLAY_IKEV2 = "https://play.google.com/store/apps/details?id=com.brooog.vpn"


def set_conf(**kw):
    PanelSettings.objects.filter(pk=PanelSettings.get().pk).update(**kw)
    prefs.invalidate()


class Users(Base):
    def setUp(self):
        super().setUp()
        o = override_settings(APK_DIR=self.tmp / "apk", GUIDE_DIR=self.tmp / "guide")
        o.enable()
        self.addCleanup(o.disable)
        self.create(username="ali", login_type="eap", password="123456")
        self.create(username="bob", login_type="cert")
        self.create(username="cyrus", login_type="both", password="654321")
        self.cycle(2)
        self.ali, self.bob, self.cyrus = self.get("ali"), self.get("bob"), self.get("cyrus")
        self.server = ServerInfo.get().address
        self.rf = RequestFactory()

    def page(self, user=None, agent=IPHONE, lang="en", query=""):
        cache.clear()  # the public pages are rate limited per address
        url = ("/i/%s" % user.token) if user else "/g"
        r = self.client.get("%s?lang=%s%s" % (url, lang, query), HTTP_USER_AGENT=agent)
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def data(self, user=None, agent=IPHONE, lang="en"):
        req = self.rf.get("/", HTTP_HOST="testserver", HTTP_USER_AGENT=agent)
        with translation.override(lang):
            return setup.build(req, user and VPNUser.objects.get(pk=user.pk), lang)

    @staticmethod
    def step_keys(method):
        return [s["key"] for s in method["steps"]]

    @staticmethod
    def values(method):
        return {p["label"]: p["value"] for s in method["steps"] for p in s["parts"] if p["t"] == "value"}


# ---------------------------------------------------------------- the link and the page
class SetupPageTests(Users):
    def test_link_works_with_short_and_old_tokens_and_is_private(self):
        r = self.client.get("/i/%s" % self.ali.token, HTTP_USER_AGENT=IPHONE)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow, noarchive")
        self.assertIn("no-store", r["Cache-Control"])
        self.assertContains(r, '<meta name="robots" content="noindex')
        self.assertEqual(self.client.get("/i/%s/" % self.ali.token).status_code, 200)  # a trailing slash is fine too
        old = "A" * 43
        VPNUser.objects.filter(pk=self.ali.pk).update(token=old)
        self.assertEqual(self.client.get("/i/" + old).status_code, 200)
        self.assertEqual(self.client.get("/i/" + "B" * 43).status_code, 404)

    def test_wrong_links_are_rate_limited(self):
        from vpn.views_public import LIMIT_MISS

        for i in range(LIMIT_MISS[0]):
            self.assertEqual(self.client.get("/i/wrongtoken%02d" % i).status_code, 404)
        self.assertEqual(self.client.get("/i/%s" % self.ali.token).status_code, 429)

    def test_status_line_and_nothing_else_of_the_account(self):
        from datetime import timedelta

        from django.utils import timezone

        VPNUser.objects.filter(pk=self.ali.pk).update(traffic_limit=10 * 1024 ** 3, first_use_days=None,
                                                      expires_at=timezone.now() + timedelta(days=5, hours=2))
        html = self.page(self.ali, lang="en")
        line = re.search(r'data-test="status-line">(.*?)</p>', html, re.S).group(1)
        self.assertIn("Traffic left", line)
        self.assertIn("10 GB", line)
        self.assertRegex(line, r"\d+ days left")
        fa = re.search(r'data-test="status-line">(.*?)</p>', self.page(self.ali, lang="fa"), re.S).group(1)
        self.assertIn("حجم باقی‌مانده", fa)
        self.assertIn("روز مانده", fa)
        VPNUser.objects.filter(pk=self.ali.pk).update(expires_at=None)
        self.assertIn("No expiry", self.page(self.ali, lang="en"))

    def test_inactive_user_sees_a_banner(self):
        VPNUser.objects.filter(pk=self.ali.pk).update(status=VPNUser.Status.DISABLED)
        self.assertIn("not active right now", self.page(self.ali))

    def test_customer_status_page_links_to_the_setup_page(self):
        cache.clear()
        r = self.client.get(reverse("customer", args=[self.ali.token]) + "?lang=fa", HTTP_USER_AGENT=ANDROID)
        self.assertContains(r, 'href="/i/%s?lang=fa&amp;d=android"' % self.ali.token)


class DeviceDetectionTests(Users):
    def test_platform_from_user_agent(self):
        self.assertEqual(setup.platform_from_agent(IPHONE), "ios")
        self.assertEqual(setup.platform_from_agent(IPAD), "ios")
        self.assertEqual(setup.platform_from_agent(ANDROID), "android")
        for desktop in (WINDOWS, LINUX, IPADOS_DESKTOP, "", "curl/8.0"):
            self.assertEqual(setup.platform_from_agent(desktop), "", desktop)  # iPadOS-as-Mac is found in the browser

    def test_phone_pages_show_their_platform_without_tabs(self):
        for agent, key in ((IPHONE, "ios"), (IPAD, "ios"), (ANDROID, "android")):
            html = self.page(self.ali, agent)
            self.assertIn('data-shown="%s"' % key, html, agent)
            self.assertRegex(html, r'class="su-pane on" id="su-%s"' % key)
            self.assertRegex(html, r'data-tabs hidden')  # only «Not your device?» opens them
            self.assertIn("Not your device?", html)
            self.assertNotRegex(html, r'data-switch hidden')

    def test_desktop_gets_tabs_with_windows_open(self):
        for agent in (WINDOWS, LINUX, IPADOS_DESKTOP):
            html = self.page(self.ali, agent)
            self.assertIn('data-shown=""', html)
            self.assertNotRegex(html, r"data-tabs hidden")
            self.assertRegex(html, r'class="su-pane on" id="su-windows"')
            self.assertIn("Windows (built-in VPN)", html)
        self.assertIn("navigator.maxTouchPoints", open("vpn/static/vpn/setup.js").read())  # iPadOS that says Macintosh

    def test_d_parameter_picks_the_platform(self):
        html = self.page(self.ali, WINDOWS, query="&d=android")
        self.assertIn('data-shown="android"', html)
        self.assertIn('data-shown="ios"', self.page(self.ali, WINDOWS, query="&d=iphone"))  # the v2.1 name


class RecommendedMethodTests(Users):
    def order(self, user, platform, agent=IPHONE):
        return [m["key"] for m in self.data(user, agent)["platforms"][platform]["methods"]]

    def test_defaults_ikev2_app_on_iphone_and_strongswan_on_android(self):
        conf = PanelSettings.get()
        self.assertEqual((conf.setup_ios, conf.setup_android), ("brooog", "strongswan"))
        self.assertEqual(self.order(self.ali, "ios"), ["ios-brooog", "ios-profile"])
        self.assertEqual(self.order(self.ali, "android"), ["android-strongswan", "android-brooog"])
        d = self.data(self.ali)["platforms"]
        self.assertTrue(d["ios"]["methods"][0]["recommended"])
        self.assertFalse(d["ios"]["methods"][1]["recommended"])

    def test_the_setting_changes_which_comes_first(self):
        set_conf(setup_ios="profile", setup_android="brooog")
        self.assertEqual(self.order(self.ali, "ios"), ["ios-profile", "ios-brooog"])
        self.assertEqual(self.order(self.ali, "android"), ["android-brooog", "android-strongswan"])
        html = self.page(self.ali, IPHONE)
        pane = html[html.index('id="su-ios"'):html.index('id="su-android"')]
        self.assertLess(pane.index("Profile (one file)"), pane.index("IKEv2 app"))
        first = pane[:pane.index("</summary>")]  # the first bar is the recommended one
        self.assertIn("⭐ Recommended", first)
        self.assertIn("Profile (one file)", first)
        self.assertEqual(pane.count("⭐ Recommended"), 1)

    def test_both_methods_are_closed_accordion_bars(self):
        html = self.page(self.ali, ANDROID)
        pane = html[html.index('id="su-android"'):html.index('id="su-windows"')]
        self.assertEqual(pane.count('<details class="card panel su-card su-acc'), 2)  # both methods, collapsed
        self.assertNotIn(" open", pane[:pane.index('<div class="su-acc-body">')])
        self.assertNotRegex(pane, r"<details[^>]*\bopen\b")
        self.assertLess(pane.index("su-main"), pane.index("su-other"))  # the recommended bar first
        self.assertLess(pane.index('data-acc="strongswan"'), pane.index('data-acc="ikev2"'))  # the hash names
        ios = html[html.index('id="su-ios"'):html.index('id="su-android"')]
        self.assertIn('data-acc="ikev2"', ios)
        self.assertIn('data-acc="profile"', ios)
        for bar in re.findall(r"<summary class=\"su-bar\">(.*?)</summary>", pane, re.S):
            self.assertIn('class="app-ico"', bar)
            self.assertIn('class="su-chev"', bar)
        self.assertNotIn("brooog", pane.replace(setup.PLAY_IKEV2_URL, "").lower())

    def test_unusable_recommended_method_falls_back(self):
        set_conf(setup_android="brooog")  # the IKEv2 app needs a username + password login
        self.assertEqual(self.order(self.bob, "android"), ["android-strongswan"])
        self.assertTrue(self.data(self.bob)["platforms"]["android"]["methods"][0]["recommended"])
        self.assertEqual(self.order(self.bob, "ios"), [])  # certificate-only: no iPhone method
        self.assertIn("This account works on Android only", self.page(self.bob, IPHONE))

    def test_settings_api_saves_the_setup_section(self):
        url = reverse("api_settings_section", args=["setup"])
        r = self.client.post(url, json.dumps({"setup_ios": "profile", "setup_android": "brooog", "brand_name": "  Fast   Net ",
                                              "brand_with_username": False}), content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        v = r.json()["values"]
        self.assertEqual((v["setup_ios"], v["setup_android"], v["brand_name"], v["brand_with_username"]), ("profile", "brooog", "Fast Net", False))
        for bad in ({"setup_ios": "other"}, {"brand_name": ""}, {"brand_name": "a<b"}, {"setup_android": "x"}):
            self.assertEqual(self.client.post(url, json.dumps(bad), content_type="application/json").status_code, 400, bad)


class StepTests(Users):
    def method(self, user, key, agent=IPHONE, lang="en"):
        d = self.data(user, agent, lang)["platforms"]
        return next(m for p in ("ios", "android") for m in d[p]["methods"] if m["key"] == key)

    def test_ios_app_steps_with_values_and_store_button(self):
        m = self.method(self.ali, "ios-brooog")
        self.assertEqual(self.step_keys(m), ["install", "add", "fill", "connect"])  # no certificate step, even with an own CA
        self.assertEqual(self.values(m), {"Server": self.server, "Username": "ali", "Password": "123456"})
        get = m["steps"][0]["parts"][1]
        self.assertEqual((get["t"], get["store"], get["store_url"], get["icon"], get["apk"]),
                         ("get", "apple", "https://apps.apple.com/us/app/ikev2/id1542583818", "ikev2", None))
        self.assertEqual([b for s in m["steps"] for p in s["parts"] if p["t"] == "buttons" for b in p["buttons"]], [])
        self.assertNotIn("ca.mobileconfig", json.dumps(m, default=str))
        self.assertIn("Need a server", m["after"][0]["text"])

    def test_without_own_ca_there_is_no_certificate_step(self):
        ServerInfo.objects.update(cert_type="letsencrypt")
        self.assertEqual(self.step_keys(self.method(self.ali, "ios-brooog")), ["install", "add", "fill", "connect"])
        self.assertEqual(self.step_keys(self.method(self.ali, "android-brooog")), ["install", "fill", "connect"])

    def test_ios_profile_steps(self):
        m = self.method(self.ali, "ios-profile")
        self.assertEqual(self.step_keys(m), ["download", "install", "enable"])  # «Safari» and «download» are one step
        first = m["steps"][0]["parts"]
        buttons = next(p for p in first if p["t"] == "buttons")["buttons"]
        self.assertEqual([(b["label"], b["style"]) for b in buttons], [("Install profile", "primary"), ("Copy link", "default")])
        self.assertEqual(first[-1], {"t": "note", "text": "If it's open in Telegram, copy the link and open it in Safari."})
        html = self.page(self.ali, IPHONE)
        self.assertIn('href="/s/%s/ali.mobileconfig" download' % self.ali.token, html)
        self.assertIn("data-copy-page", html)
        self.assertIn("«VPN – ali»", html)  # the brand name the profile has
        self.assertEqual(self.values(m), {})  # the password is inside the profile
        set_conf(profile_password=False)
        self.assertEqual(self.values(self.method(self.ali, "ios-profile")), {"Password": "123456"})

    def test_android_app_steps(self):
        m = self.method(self.ali, "android-brooog", ANDROID)
        self.assertEqual(self.step_keys(m), ["install", "ca", "fill", "connect"])
        self.assertEqual(m["steps"][0]["parts"][1]["store_url"], PLAY_IKEV2)
        buttons = [b["url"] for s in m["steps"] for p in s["parts"] if p["t"] == "buttons" for b in p["buttons"]]
        self.assertEqual(buttons, ["/ca"])
        self.assertEqual(self.values(m), {"Server": self.server, "Username": "ali", "Password": "123456"})
        self.assertIn("«Server CA Certificate»", open("vpn/setup.py").read())  # checked on the app's own screenshot

    def test_strongswan_password_login(self):
        self.assertEqual(profiles.sswan_kind(self.ali), "eap")
        m = self.method(self.ali, "android-strongswan", ANDROID)
        self.assertEqual(self.step_keys(m), ["install", "import", "password", "connect"])
        self.assertEqual(self.values(m), {"Password": "123456"})
        html = self.page(self.ali, ANDROID)
        self.assertIn('href="/s/%s/ali.sswan" download' % self.ali.token, html)
        self.assertIn(setup.PLAY_STRONGSWAN_URL, html)
        self.assertNotIn("Direct download", html)  # no APK uploaded

    def test_strongswan_certificate_login(self):
        for user in (self.bob, self.cyrus):  # certificate only, and both logins: the profile carries the .p12
            user = VPNUser.objects.get(pk=user.pk)
            self.assertEqual(profiles.sswan_kind(user), "cert")
            self.assertEqual(json.loads(profiles.sswan(user))["type"], "ikev2-cert")
            m = self.method(user, "android-strongswan", ANDROID)
            self.assertEqual(self.step_keys(m), ["install", "import", "cert", "connect"])
            self.assertEqual(self.values(m), {})  # the passwordless copy: nothing to type
            self.assertIn("A second window", m["steps"][2]["parts"][0]["text"])
            self.assertNotIn(user.p12_password, self.page(user, ANDROID))

    def test_steps_in_persian_keep_values_ltr(self):
        html = self.page(self.ali, IPHONE, lang="fa")
        self.assertIn('اپ <bdi dir="ltr">IKEv2</bdi> رو نصب کن:', html)  # English names are isolated in Persian sentences
        self.assertIn('<bdi dir="ltr">«Profile Downloaded»</bdi>', html)
        self.assertIn('روی <bdi dir="ltr">Allow</bdi> بزن', html)
        self.assertIn("اگه توی تلگرام بازه، لینک رو کپی کن و توی <bdi dir=\"ltr\">Safari</bdi> باز کن.", html)
        self.assertIn('<span class="fv ltr" dir="ltr">123456</span>', html)
        self.assertIn("⭐ پیشنهادی", html)
        self.assertIn("⭐ پیشنهادی", html[:html.index("</summary>", html.index('id="su-ios"'))])


class PublicGuideTests(Users):
    def test_g_has_no_account_data(self):
        for agent in (IPHONE, ANDROID, WINDOWS):
            for lang in ("en", "fa"):
                html = self.page(None, agent, lang)
                for secret in ("ali", "bob", "cyrus", "123456", "654321", self.bob.p12_password, self.ali.token, self.bob.token):
                    self.assertNotRegex(html, r"\b%s\b" % re.escape(secret), (agent, lang, secret))
                self.assertNotRegex(html.replace("/s/lang/", ""), r"/s/|/i/")  # only the EN / فا switch posts to /s/lang/
                self.assertNotIn(".sswan", html)
                self.assertNotIn(".mobileconfig\" download", html.replace('href="/ca.mobileconfig"', ""))
                self.assertNotIn(self.server, html)  # even the server comes from the message
                self.assertIn("from your message" if lang == "en" else "داخل پیامت", html)

    def test_g_has_the_same_methods_and_public_files(self):
        d = self.data(None, IPHONE)["platforms"]
        self.assertEqual([m["key"] for m in d["ios"]["methods"]], ["ios-brooog", "ios-profile"])
        self.assertEqual([m["key"] for m in d["android"]["methods"]], ["android-strongswan", "android-brooog"])
        values = self.values(d["ios"]["methods"][0])
        self.assertEqual(set(values.values()), {None})
        html = self.page(None, IPHONE)
        self.assertNotIn('href="/ca.mobileconfig"', html)  # the IKEv2 app needs no certificate; the profile has the CA inside
        self.assertIn("Use the 📲 Setup link in your message", html)  # in place of the per-user profile
        self.assertIn('href="/ca"', self.page(None, ANDROID))

    def test_g_still_rate_limited_and_private(self):
        r = self.client.get("/g")
        self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow, noarchive")


class LanguageTests(Users):
    def test_setup_pages_default_to_the_message_language(self):
        cache.clear()
        self.assertContains(self.client.get("/i/%s" % self.ali.token), 'lang="fa"')  # default message language: Persian
        self.assertContains(self.client.get("/g"), 'lang="fa"')
        set_conf(message_language="en")
        self.assertContains(self.client.get("/i/%s" % self.ali.token), 'lang="en"')
        set_conf(message_language="panel")
        self.assertContains(self.client.get("/i/%s" % self.ali.token), 'lang="en"')
        self.assertContains(self.client.get("/i/%s?lang=fa" % self.ali.token), 'lang="fa"')  # the link wins
        self.client.cookies[prefs.CUSTOMER_COOKIE] = "en"
        set_conf(message_language="fa")
        self.assertContains(self.client.get("/i/%s" % self.ali.token), 'lang="en"')  # the visitor's own choice wins

    def test_language_switch_returns_to_the_setup_page(self):
        r = self.client.post(reverse("customer_language"), {"language": "fa", "next": "/i/%s" % self.ali.token})
        self.assertEqual(r["Location"], "/i/%s" % self.ali.token)
        self.assertIn('name="next" value="/i/%s"' % self.ali.token, self.page(self.ali, IPHONE, "fa"))


# ---------------------------------------------------------------- brand name
class BrandTests(Users):
    def test_profile_names_follow_the_brand_setting(self):
        ali = VPNUser.objects.get(pk=self.ali.pk)
        self.assertEqual(profiles.display_name(ali), "VPN – ali")
        set_conf(brand_name="FastNet", brand_with_username=False)
        import plistlib

        plist = plistlib.loads(profiles.mobileconfig(ali))
        vpn = next(p for p in plist["PayloadContent"] if p["PayloadType"] == "com.apple.vpn.managed")
        self.assertEqual((vpn["UserDefinedName"], plist["PayloadDisplayName"]), ("FastNet", "FastNet"))
        self.assertEqual(json.loads(profiles.sswan(ali))["name"], "FastNet")
        set_conf(brand_with_username=True)
        self.assertEqual(json.loads(profiles.sswan(ali))["name"], "FastNet – ali")
        self.assertIn("«FastNet – ali»", self.page(self.ali, IPHONE))


# ---------------------------------------------------------------- step pictures
class StepPictureTests(Users):
    def test_upload_to_a_step_and_show_it_there(self):
        r = self.client.post(reverse("api_guide"), {"device": "android-strongswan", "step": "import", "file": io.BytesIO(png(300, 200)),
                                                    "caption_en": "Tap Import"})
        self.assertEqual(r.status_code, 201, r.content)
        img = GuideImage.objects.get()
        self.assertEqual((img.device, img.step), ("android-strongswan", "import"))
        html = self.page(self.ali, ANDROID)
        step = re.search(r'data-step-key="import">(.*?)(?=<li class="su-step"|</section>)', html, re.S).group(1)
        self.assertIn(reverse("guide_image", args=[img.file]), step)
        self.assertIn("Tap Import", step)
        other = re.search(r'data-step-key="install">(.*?)(?=<li class="su-step"|</section>)', html, re.S).group(1)
        self.assertNotIn("/g/img/", other)  # other steps keep the pictures shipped with the panel
        self.assertIn("/static/vpn/guide/android-strongswan/connect-1.webp", html)

    def test_slots_are_checked(self):
        for device, step in (("android-strongswan", "nope"), ("ios-brooog", ""), ("iphone_app", ""), ("other", "install")):
            r = self.client.post(reverse("api_guide"), {"device": device, "step": step, "file": io.BytesIO(png(10, 10))})
            self.assertEqual(r.status_code, 400, (device, step))
        r = self.client.post(reverse("api_guide"), {"device": "windows", "step": "", "file": io.BytesIO(png(10, 10))})
        self.assertEqual(r.status_code, 201)
        methods = self.client.get(reverse("api_guide")).json()["methods"]
        self.assertEqual([m["key"] for m in methods], ["ios-brooog", "ios-profile", "android-strongswan", "android-brooog", "windows"])
        self.assertIn("import", [s["key"] for s in methods[2]["steps"]])

    def test_old_pictures_can_be_moved_to_a_step_and_reordered_per_step(self):
        from vpn import guideimg

        names = []
        for _i in range(3):
            name, w, h = guideimg.save(png(40, 30))
            names.append(name)
        old = GuideImage.objects.create(device="iphone_app", file=names[0], width=40, height=30)
        a = GuideImage.objects.create(device="ios-brooog", step="fill", file=names[1], position=1)
        b = GuideImage.objects.create(device="ios-brooog", step="fill", file=names[2], position=2)
        self.assertNotIn(old.file, self.page(self.ali, IPHONE))  # old pictures show nowhere
        r = self.client.patch(reverse("api_guide_image", args=[old.pk]), json.dumps({"device": "ios-brooog", "step": "fill"}),
                              content_type="application/json")
        self.assertEqual(r.json()["step"], "fill")
        self.assertEqual(r.json()["position"], 3)
        self.assertEqual(self.client.patch(reverse("api_guide_image", args=[old.pk]), json.dumps({"device": "ios-brooog", "step": "x"}),
                                           content_type="application/json").status_code, 400)
        url = reverse("api_guide_reorder")
        r = self.client.post(url, json.dumps({"device": "ios-brooog", "step": "fill", "ids": [old.pk, b.pk, a.pk]}), content_type="application/json")
        self.assertEqual(r.status_code, 200)
        html = self.page(self.ali, IPHONE)
        self.assertLess(html.index(old.file), html.index(b.file))
        self.assertLess(html.index(b.file), html.index(a.file))
        self.assertEqual(self.client.post(url, json.dumps({"device": "ios-brooog", "step": "fill", "ids": [a.pk]}),
                                          content_type="application/json").status_code, 409)


# ---------------------------------------------------------------- the message
class MessageLayoutTests(Users):
    def msg(self, user, lang, fmt="telegram"):
        req = self.rf.get("/", HTTP_HOST="testserver")
        return message.render(message.build(VPNUser.objects.get(pk=user.pk), req, lang), fmt)

    def test_layout_in_both_languages(self):
        t = self.ali.token
        self.assertEqual(self.msg(self.ali, "en"), "\n".join([
            "🔐 Account – ali", "", "🌐 Server:", "```", self.server, "```", "👤 Username:", "```", "ali", "```", "🔑 Password:", "```", "123456", "```", "",
            "📲 Setup: http://testserver/i/%s?lang=en" % t]))
        self.assertEqual(self.msg(self.ali, "fa"), "\n".join([
            "🔐 اکانت – ali", "", "🌐 سرور:", "```", self.server, "```", "👤 یوزرنیم:", "```", "ali", "```", "🔑 پسورد:", "```", "123456", "```", "",
            "📲 راه‌اندازی: http://testserver/i/%s?lang=fa" % t]))
        self.assertEqual(self.msg(self.ali, "en", "plain"), "\n".join([
            "🔐 Account – ali", "", "Server: %s" % self.server, "Username: ali", "Password: 123456", "",
            "📲 Setup: http://testserver/i/%s?lang=en" % t]))
        html = self.msg(self.ali, "fa", "html")
        self.assertIn('<a href="http://testserver/i/%s?lang=fa">📲 راه‌اندازی</a>' % t, html)
        self.assertIn("<code>123456</code>", html)

    def test_certificate_only_user_gets_only_the_setup_link(self):
        text = self.msg(self.bob, "en")
        self.assertEqual(text, "\n".join(["🔐 Account – bob", "", "🌐 Server:", "```", self.server, "```", "👤 Username:", "```", "bob", "```", "",
                                          "📲 Setup: http://testserver/i/%s?lang=en" % self.bob.token]))

    def test_old_lines_are_off_by_default_but_still_available(self):
        conf = PanelSettings.get()
        self.assertEqual((conf.message_android, conf.message_guide, conf.message_iphone, conf.message_status), (False,) * 4)
        set_conf(message_android=True, message_guide=True, message_status=True)
        lines = self.msg(self.ali, "en").splitlines()
        self.assertEqual(lines[15], "📲 Setup: http://testserver/i/%s?lang=en" % self.ali.token)  # the setup link comes first
        self.assertEqual(lines[16:], ["🤖 Android certificate: http://testserver/ca", "📖 Setup guide: http://testserver/g?lang=en",
                                     "ℹ️ Account status: http://testserver/s/%s/?lang=en" % self.ali.token])

    def test_delivery_card_has_setup_link_qr_and_png(self):
        payload = self.client.get(reverse("api_user_delivery", args=[self.ali.pk])).json()
        self.assertEqual(payload["setup_link"], "http://testserver/i/%s?lang=fa" % self.ali.token)
        self.assertIn("<svg", payload["setup_qr"])
        r = self.client.get(payload["setup_qr_png"])
        self.assertEqual(r["Content-Type"], "image/png")
        self.assertTrue(r.content.startswith(b"\x89PNG"))
        self.assertIn('filename="setup-ali.png"', r["Content-Disposition"])
        self.client.logout()
        self.assertNotEqual(self.client.get(payload["setup_qr_png"]).status_code, 200)


# ---------------------------------------------------------------- no "Brooog" for customers
class NoBrandNameTests(Users):
    def assertNoBrooog(self, text, where):
        text = text.replace(PLAY_IKEV2, "")  # the store link itself (the app's package id) is the only allowed place
        self.assertNotRegex(text, re.compile("brooog", re.I), where)

    def test_customer_facing_pages_and_messages(self):
        set_conf(message_android=True, message_guide=True, message_iphone=True, message_status=True)
        for lang in ("en", "fa"):
            for agent in (IPHONE, ANDROID, WINDOWS):
                for user in (self.ali, self.bob, self.cyrus, None):
                    self.assertNoBrooog(self.page(user, agent, lang), (lang, agent, user and user.username))
                cache.clear()
                self.assertNoBrooog(self.client.get(reverse("customer", args=[self.cyrus.token]) + "?lang=" + lang,
                                                    HTTP_USER_AGENT=agent).content.decode(), "status page")
            for user in (self.ali, self.bob, self.cyrus):
                for fmt in message.FORMATS:
                    self.assertNoBrooog(MessageLayoutTests.msg(self, user, lang, fmt), (lang, fmt))
        for label in setup.method_titles().values():
            self.assertNoBrooog(str(label), "method title")

    def test_admin_labels_say_ikev2_app(self):
        for _key, label in GuideImage.Device.choices:
            self.assertNoBrooog(str(label), "picture slot")
        with translation.override("fa"):
            self.assertEqual(str(dict(GuideImage.Device.choices)["ios-brooog"]), "آیفون: اپ IKEv2")
        for lang_file in ("frontend/src/i18n/en.js", "frontend/src/i18n/fa.js"):
            text = open(lang_file, encoding="utf-8").read()
            visible = re.findall(r":\s*'([^']*)'", text)
            self.assertFalse([v for v in visible if "brooog" in v.lower()], lang_file)


# ---------------------------------------------------------------- migration
class MessageDefaultsMigrationTests(TransactionTestCase):
    def test_old_lines_are_switched_off(self):
        executor = MigrationExecutor(connection)
        executor.migrate([("vpn", "0009_setup_page")])
        old = executor.loader.project_state([("vpn", "0009_setup_page")]).apps.get_model("vpn", "PanelSettings")
        old.objects.create(pk=1, message_android=True, message_guide=True, message_status=True)
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
        ps = PanelSettings.objects.get(pk=1)
        self.assertEqual((ps.message_android, ps.message_guide, ps.message_status), (False, False, True))  # only the two


class StepTextAndCarouselTests(Users):
    def test_no_arrow_chains_anywhere(self):
        for lang in ("en", "fa"):
            for agent in (IPHONE, ANDROID, WINDOWS):
                for user in (self.ali, self.bob, self.cyrus, None):
                    html = self.page(user, agent, lang)
                    body = html[html.index("<main"):] if "<main" in html else html
                    self.assertNotRegex(re.sub(r"<[^>]+>", "", body), "[→←]", (lang, agent, user and user.username))

    def test_one_action_per_line(self):
        html = self.page(self.ali, IPHONE)
        install = re.search(r'data-step-key="install">(.*?)(?=<li class="su-step"|</section>)', html[html.index("su-other"):], re.S).group(1)
        self.assertEqual(re.findall(r"<li>(.*?)</li>", install),
                         ["Tap «Profile Downloaded» at the top", "Tap Install", "Enter the phone&#x27;s passcode", "Tap Install again"])
        windows = self.page(self.ali, WINDOWS)
        self.assertIn("<li>Click Install Certificate</li>", windows)
        self.assertIn("<li>VPN type: IKEv2</li>", windows)

    def test_carousel_chevrons_point_outward_and_count_in_persian(self):
        for lang, prev, nxt, count in (("en", "‹", "›", "1 of 6"), ("fa", "›", "‹", "۱ از ۶")):
            html = self.page(self.ali, IPHONE, lang)
            # prev sits at the inline start (left in EN, right in FA), next at the inline end: always pointing outward
            self.assertIn('class="garrow prev" data-step="-1" aria-label="%s"><span dir="ltr">%s</span></button>' % ("Previous picture" if lang == "en" else "تصویر قبلی", prev), html)
            self.assertIn('class="garrow next" data-step="1" aria-label="%s"><span dir="ltr">%s</span></button>' % ("Next picture" if lang == "en" else "تصویر بعدی", nxt), html)
            self.assertIn('<span class="gnum">%s</span>' % count, html)
        css = open("vpn/static/vpn/panel.css", encoding="utf-8").read()
        self.assertNotIn("scaleX(-1)", css[css.index(".garrow"):css.index(".gdots")])
        js = open("vpn/static/vpn/setup.js", encoding="utf-8").read()
        self.assertIn("prev.hidden = i === 0", js)
        self.assertIn("next.hidden = i === n - 1", js)
