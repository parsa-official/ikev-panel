"""v2.1: short links (/ca, /g, 10-character tokens), the public setup guide and its pictures, the copy message in three
formats and two languages (independent of the panel's language), and the new-user defaults migration."""
import io
import json
import re

from django.core.cache import cache
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import RequestFactory, TransactionTestCase
from django.urls import reverse
from django.utils import translation

from vpn import message, prefs
from vpn.models import SHORT_TOKEN_LENGTH, GuideImage, PanelSettings, ServerInfo, VPNUser, generate_token
from vpn.views_public import LIMIT_ALL

from .base import Base

BIDI_MARKS = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def set_conf(**kw):
    PanelSettings.objects.filter(pk=PanelSettings.get().pk).update(**kw)
    prefs.invalidate()


def png(width, height, mode="RGB", fmt="PNG", color=(200, 30, 30)):
    from PIL import Image

    buf = io.BytesIO()
    Image.new(mode, (width, height), color if mode == "RGB" else color + (128,)).save(buf, fmt)
    return buf.getvalue()


class Users(Base):
    def setUp(self):
        super().setUp()
        self.create(username="ali", login_type="eap", password="123456")
        self.create(username="bob", login_type="cert")
        self.create(username="cyrus", login_type="both", password="654321")
        self.cycle()
        self.ali, self.bob, self.cyrus = self.get("ali"), self.get("bob"), self.get("cyrus")
        self.server = ServerInfo.get().address
        self.rf = RequestFactory()

    def req(self):
        return self.rf.get("/", HTTP_HOST="testserver")


# ---------------------------------------------------------------- tokens
class TokenTests(Users):
    def test_new_users_get_10_character_base62_tokens(self):
        for u in (self.ali, self.bob, self.cyrus):
            self.assertRegex(u.token, r"\A[A-Za-z0-9]{10}\Z")
        tokens = {generate_token() for _ in range(2000)}
        self.assertEqual(len(tokens), 2000)
        self.assertEqual(SHORT_TOKEN_LENGTH, 10)

    def test_short_and_old_tokens_both_work(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("customer", args=[self.ali.token])).status_code, 200)
        old = "A" * 21 + "-_" + "b" * 20  # a 43-character token from before v2.1
        VPNUser.objects.filter(pk=self.ali.pk).update(token=old)
        self.assertEqual(self.client.get(reverse("customer", args=[old])).status_code, 200)
        self.assertEqual(self.client.get(reverse("customer_download", args=[old, "ali.mobileconfig"])).status_code, 200)
        for bad in ("short", "x" * 9, "y" * 10, "z" * 65):
            self.assertEqual(self.client.get("/s/%s/" % bad).status_code, 404, bad)

    def test_shorten_link_action_and_bulk(self):
        old = "C" * 43
        VPNUser.objects.filter(pk=self.ali.pk).update(token=old[:42] + "1")
        VPNUser.objects.filter(pk=self.bob.pk).update(token=old[:42] + "2")
        r = self.client.post(reverse("api_user_action", args=[self.ali.pk]), json.dumps({"action": "shorten_link"}), content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["user"]["short_link"])
        self.assertEqual(len(self.get("ali").token), 10)
        self.client.logout()
        self.assertEqual(self.client.get("/s/%s/" % (old[:42] + "1")).status_code, 404)  # the old link stops working
        self.client.login(username="admin", password="x" * 12)
        r = self.client.post(reverse("api_users_bulk_action"), json.dumps({"ids": [self.bob.pk, self.cyrus.pk], "action": "shorten_link"}),
                             content_type="application/json")
        self.assertEqual((r.json()["done"], r.json()["skipped"]), (1, 1))  # cyrus already had a short link
        self.assertEqual(len(self.get("bob").token), 10)

    def test_list_marks_long_links(self):
        VPNUser.objects.filter(pk=self.ali.pk).update(token="D" * 43)
        rows = {u["username"]: u for u in self.client.get(reverse("api_users")).json()["results"]}
        self.assertFalse(rows["ali"]["short_link"])
        self.assertTrue(rows["bob"]["short_link"])


# ---------------------------------------------------------------- /ca and /g
class PublicRouteTests(Users):
    def setUp(self):
        super().setUp()
        self.client.logout()
        cache.clear()

    def test_ca_files_without_token(self):
        for path, ctype, name in (("/ca", "application/x-x509-ca-cert", "ca.pem"),
                                  ("/ca.mobileconfig", "application/x-apple-aspen-config", "ca.mobileconfig"),
                                  ("/ca.cer", "application/pkix-cert", "ca.cer")):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertEqual(r["Content-Type"], ctype)
            self.assertEqual(r["Content-Disposition"], 'attachment; filename="%s"' % name)
            self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow, noarchive")
        self.assertEqual(reverse("public_ca"), "/ca")
        self.assertIn(b"BEGIN CERTIFICATE", b"".join(self.client.get("/ca").streaming_content))

    def test_ca_only_with_own_ca(self):
        ServerInfo.objects.update(cert_type="letsencrypt")
        self.assertEqual(self.client.get("/ca").status_code, 404)

    def test_guide_page(self):
        r = self.client.get("/g?lang=en")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow, noarchive")
        html = r.content.decode()
        for needle in ("iPhone / iPad", "Android", "Windows", "Add VPN Connection", 'href="/ca"', 'href="/ca.cer"'):
            self.assertIn(needle, html)
        for secret in ("123456", "654321", self.ali.token, self.bob.p12_password or "nope-nope"):
            self.assertNotIn(secret, html)
        self.assertNotIn("/g/img/", html)  # no pictures of the admin yet: only those shipped with the panel

    def test_guide_language_from_link_and_tab(self):
        r = self.client.get("/g?lang=fa&d=android")
        self.assertContains(r, 'lang="fa"')
        self.assertContains(r, 'dir="rtl"')
        self.assertRegex(r.content.decode(), r'class="su-pane on" id="su-android"')
        self.assertContains(r, 'name="next" value="/g?d=android"')  # the page's own switch drops ?lang
        self.assertContains(self.client.get("/g?lang=en"), 'lang="en"')
        r = self.client.post(reverse("customer_language"), {"language": "fa", "next": "/g?d=windows"})
        self.assertEqual(r["Location"], "/g?d=windows")
        self.assertContains(self.client.get("/g"), 'lang="fa"')  # the cookie
        self.assertContains(self.client.get("/g?lang=en"), 'lang="en"')  # the link wins

    def test_guide_tab_from_device(self):
        r = self.client.get("/g", HTTP_USER_AGENT="Mozilla/5.0 (Linux; Android 13; SM-A515F)")
        self.assertRegex(r.content.decode(), r'class="su-pane on" id="su-android"')
        r = self.client.get("/g", HTTP_USER_AGENT="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)")
        self.assertRegex(r.content.decode(), r'class="su-pane on" id="su-ios"')

    def test_status_page_language_and_guide_button(self):
        r = self.client.get(reverse("customer", args=[self.bob.token]) + "?lang=fa")
        self.assertContains(r, 'lang="fa"')
        self.assertContains(r, 'href="/i/%s?lang=fa&amp;d=android"' % self.bob.token)  # certificate-only: the Android tab
        r = self.client.get(reverse("customer", args=[self.ali.token]), HTTP_USER_AGENT="iPhone")
        self.assertContains(r, 'href="/i/%s?lang=en&amp;d=iphone"' % self.ali.token)
        self.assertContains(r, "Set up this VPN on your device")

    def test_rate_limit(self):
        for _ in range(LIMIT_ALL[0]):
            self.client.get("/g")
        self.assertEqual(self.client.get("/g").status_code, 429)
        self.assertEqual(self.client.get("/ca").status_code, 429)


# ---------------------------------------------------------------- guide pictures
class GuideImageTests(Users):
    def upload(self, data, device="android-strongswan", name="shot.png", step="install", **extra):
        f = io.BytesIO(data)
        f.name = name
        return self.client.post(reverse("api_guide"), {"device": device, "step": step, "file": f, **extra})

    def test_upload_resizes_reencodes_and_serves(self):
        r = self.upload(png(2560, 1600), caption_en="Open Settings", caption_fa="تنظیمات را باز کنید")
        self.assertEqual(r.status_code, 201, r.content)
        img = GuideImage.objects.get()
        self.assertEqual((img.width, img.height), (1280, 800))
        self.assertRegex(img.file, r"\A[0-9a-f]{24}\.jpg\Z")
        from django.conf import settings
        from PIL import Image

        with Image.open(settings.GUIDE_DIR / img.file) as stored:
            self.assertEqual((stored.format, stored.size), ("JPEG", (1280, 800)))
        self.client.logout()
        resp = self.client.get(r.json()["url"])
        self.assertEqual((resp.status_code, resp["Content-Type"]), (200, "image/jpeg"))
        self.assertIn("immutable", resp["Cache-Control"])
        self.assertIn("max-age=31536000", resp["Cache-Control"])
        page = self.client.get("/g?d=android&lang=fa").content.decode()
        self.assertIn("data-carousel", page)
        self.assertIn("تنظیمات را باز کنید", page)
        self.assertIn("Open Settings", self.client.get("/g?d=android&lang=en").content.decode())

    def test_small_pictures_and_transparency(self):
        self.assertEqual(self.upload(png(400, 300, mode="RGBA"), name="a.png").status_code, 201)
        self.assertEqual(self.upload(png(500, 300, fmt="WEBP"), name="a.webp").status_code, 201)
        self.assertEqual(self.upload(png(500, 300, fmt="JPEG"), name="a.jpg").status_code, 201)
        self.assertEqual([i.width for i in GuideImage.objects.order_by("id")], [400, 500, 500])

    def test_validation(self):
        bad = [
            (b"", "empty"), (b"not an image at all", "text"), (b"\x89PNG\r\n\x1a\n" + b"0" * 100, "broken png"),
            (png(50, 50, fmt="GIF"), "gif"), (png(50, 50, fmt="BMP"), "bmp"),
            (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "svg"),
        ]
        for data, why in bad:
            r = self.upload(data)
            self.assertEqual(r.status_code, 400, why)
            self.assertTrue(r.json()["detail"], why)
        big = png(10, 10) + b"\0" * (3 * 1024 * 1024)
        self.assertEqual(self.upload(big).status_code, 400)
        self.assertEqual(self.upload(png(10, 10), device="linux").status_code, 400)
        self.assertEqual(GuideImage.objects.count(), 0)

    def test_order_captions_delete_and_login(self):
        ids = [self.upload(png(100 + i, 50)).json()["id"] for i in range(3)]
        body = {"device": "android-strongswan", "step": "install"}
        r = self.client.post(reverse("api_guide_reorder"), json.dumps(dict(body, ids=ids[::-1])), content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(list(GuideImage.objects.filter(device="android-strongswan").values_list("id", flat=True)), ids[::-1])
        r = self.client.post(reverse("api_guide_reorder"), json.dumps(dict(body, ids=ids[:2])), content_type="application/json")
        self.assertEqual(r.status_code, 409)
        r = self.client.patch(reverse("api_guide_image", args=[ids[0]]), json.dumps({"caption_fa": "یک"}), content_type="application/json")
        self.assertEqual(GuideImage.objects.get(pk=ids[0]).caption_fa, "یک")
        from django.conf import settings

        name = GuideImage.objects.get(pk=ids[1]).file
        self.assertEqual(self.client.delete(reverse("api_guide_image", args=[ids[1]])).status_code, 200)
        self.assertFalse((settings.GUIDE_DIR / name).exists())
        self.client.logout()
        self.assertEqual(self.upload(png(10, 10)).status_code, 401)
        self.assertEqual(self.client.get(reverse("api_guide")).status_code, 401)

    def test_pictures_show_on_their_own_step(self):
        self.client.logout()
        before = self.client.get("/g?d=iphone").content.decode()
        self.assertNotIn("data-carousel", re.search(r'data-step-key="add">(.*?)(?=<li class="su-step"|</section>)', before, re.S).group(1))  # the overview instead
        self.client.login(username="admin", password="x" * 12)
        self.upload(png(300, 600), device="ios-brooog", step="add")
        self.client.logout()
        html = self.client.get("/g?d=iphone").content.decode()
        step = re.search(r'data-step-key="add">(.*?)(?=<li class="su-step"|</section>)', html, re.S).group(1)
        self.assertIn("/g/img/", step)
        self.assertEqual(html.count("/g/img/"), 2)  # only this step (the picture and its full-screen link)


# ---------------------------------------------------------------- the message
class MessageTests(Users):
    LABELS = {
        "en": {"title": "Account", "server": "Server", "username": "Username", "password": "Password", "android": "Android certificate",
               "guide": "Setup guide", "iphone": "iPhone (open in Safari)", "status": "Account status", "p12": "Android file", "setup": "Setup"},
        "fa": {"title": "اکانت", "server": "سرور", "username": "نام کاربری", "password": "رمز", "android": "گواهی اندروید",
               "guide": "راهنمای نصب", "iphone": "آیفون (در Safari باز کنید)", "status": "وضعیت اکانت", "p12": "فایل اندروید", "setup": "راه‌اندازی"},
    }

    def render(self, user, lang, fmt):
        return message.render(message.build(VPNUser.objects.get(pk=user.pk), self.req(), lang), fmt)

    def test_default_telegram_layout(self):
        self.assertEqual(self.render(self.ali, "en", "telegram"), "\n".join([
            "🔐 Account – ali", "", "🌐 Server:", "```", self.server, "```", "👤 Username:", "```", "ali", "```", "🔑 Password:", "```", "123456", "```", "",
            "📲 Setup: http://testserver/i/%s?lang=en" % self.ali.token]))
        self.assertEqual(self.render(self.ali, "fa", "telegram"), "\n".join([
            "🔐 اکانت – ali", "", "🌐 سرور:", "```", self.server, "```", "👤 یوزرنیم:", "```", "ali", "```", "🔑 پسورد:", "```", "123456", "```", "",
            "📲 راه‌اندازی: http://testserver/i/%s?lang=fa" % self.ali.token]))

    def test_plain_is_telegram_without_backticks(self):
        for lang in ("en", "fa"):
            for u in (self.ali, self.bob, self.cyrus):
                plain, tg = self.render(u, lang, "plain"), self.render(u, lang, "telegram")
                self.assertNotIn("`", plain)
                self.assertEqual(plain.splitlines()[0], tg.splitlines()[0])
                self.assertEqual(plain.splitlines()[-1], tg.splitlines()[-1])  # the same setup link, outside the code blocks

    def test_only_the_three_values_have_backticks(self):
        set_conf(message_iphone=True, message_status=True)
        for lang in ("en", "fa"):
            text = self.render(self.ali, lang, "telegram")
            self.assertEqual(re.findall(r"```\n(.*?)\n```", text), [self.server, "ali", "123456"])
            self.assertFalse(re.search(r"```[^\n]", text.replace("```\n", "")))  # nothing after a closing ```
            self.assertNotIn("`", text.splitlines()[-1])  # the setup link stays plain text

    def test_html(self):
        set_conf(message_status=True)
        html = self.render(self.ali, "en", "html")
        self.assertIn("<code>ali</code>", html)
        self.assertIn("<code>123456</code>", html)
        self.assertIn('<a href="http://testserver/i/%s?lang=en">📲 Setup</a>'
                      ' · <a href="http://testserver/s/%s/?lang=en">ℹ️ Account status</a>' % (self.ali.token, self.ali.token), html)
        self.assertNotIn("`", html)
        self.assertTrue(self.render(self.ali, "fa", "html").startswith('<div dir="rtl">'))
        VPNUser.objects.filter(pk=self.ali.pk).update(password="<b>&1")
        self.assertIn("<code>&lt;b&gt;&amp;1</code>", self.render(self.ali, "en", "html"))

    def test_every_setting_combination_formats_and_languages(self):
        for android in (True, False):
            for guide in (True, False):
                for iphone in (True, False):
                    for status in (True, False):
                        set_conf(message_android=android, message_guide=guide, message_iphone=iphone, message_status=status)
                        for lang, L in self.LABELS.items():
                            for fmt in ("telegram", "plain", "html"):
                                tag = (android, guide, iphone, status, lang, fmt)
                                text = self.render(self.ali, lang, fmt)
                                self.assertIn("🔐 %s – ali" % L["title"], text, tag)
                                self.assertIn("📲 " + L["setup"], text, tag)
                                self.assertIn("/i/%s?lang=%s" % (self.ali.token, lang), text, tag)
                                tg = {"en": {"username": "Username", "password": "Password"},
                                      "fa": {"username": "یوزرنیم", "password": "پسورد"}}[lang]
                                for key in ("server", "username", "password"):
                                    self.assertIn(tg.get(key, L[key]) if fmt == "telegram" else L[key], text, tag)
                                self.assertEqual(("🤖 " + L["android"]) in text, android, tag)
                                self.assertEqual(("📖 " + L["guide"]) in text, guide, tag)
                                self.assertEqual(("📱 " + L["iphone"]) in text, iphone, tag)
                                self.assertEqual(("ℹ️ " + L["status"]) in text, status, tag)
                                if guide:
                                    self.assertIn("/g?lang=" + lang, text, tag)
                                if status:
                                    self.assertIn("/s/%s/?lang=%s" % (self.ali.token, lang), text, tag)
                                if iphone:
                                    self.assertIn("/s/%s/ali.mobileconfig" % self.ali.token, text, tag)
                                if fmt != "html":
                                    links = 1 + int(android) + int(guide) + int(iphone) + int(status)  # the setup link is always there
                                    fields = 12 if fmt == "telegram" else 3  # telegram: label + ``` + value + ``` per value
                                    self.assertEqual(len(text.splitlines()), 2 + fields + 1 + links, tag)

    def test_certificate_users(self):
        set_conf(message_android=True)
        for lang in ("en", "fa"):
            text = self.render(self.cyrus, lang, "telegram")
            url = "http://testserver/s/%s/cyrus.p12" % self.cyrus.token
            self.assertIn("🤖 %s: %s" % (self.LABELS[lang]["p12"], url), text)
            self.assertIn(self.get("cyrus").p12_password, text)
            self.assertNotIn("/ca\n", text + "\n")
        bob = self.render(self.bob, "en", "telegram")
        self.assertNotIn("Password:", bob)  # certificate only
        set_conf(message_android=False)  # the default since v2.2: the setup page has the file
        self.assertNotIn("Android file", self.render(self.bob, "en", "telegram"))
        self.assertIn("📲 Setup: http://testserver/i/%s?lang=en" % self.bob.token, self.render(self.bob, "en", "telegram"))
        self.assertNotIn("Android file", self.render(self.cyrus, "en", "telegram"))

    def test_android_line_only_with_own_ca(self):
        set_conf(message_android=True)
        self.assertIn("🤖", self.render(self.ali, "en", "telegram"))
        ServerInfo.objects.update(cert_type="letsencrypt")
        self.assertNotIn("🤖", self.render(self.ali, "en", "telegram"))

    def test_persian_values_stay_western_and_unmarked(self):
        for fmt in ("telegram", "plain", "html"):
            text = self.render(self.ali, "fa", fmt)
            self.assertIn("123456", text)
            self.assertIn(self.server, text)
            self.assertFalse(re.search("[۰-۹]", text), fmt)
            self.assertFalse(BIDI_MARKS.search(text), fmt)  # nothing invisible gets copied with a tapped value

    def test_independent_of_the_panel_language(self):
        url = reverse("api_user_message", args=[self.ali.pk])
        for panel in ("en", "fa"):
            self.use_language(panel)
            en = self.client.get(url, {"lang": "en", "format": "plain"}).json()
            fa = self.client.get(url, {"lang": "fa", "format": "plain"}).json()
            self.assertTrue(en["text"].startswith("🔐 Account – ali"), panel)
            self.assertTrue(fa["text"].startswith("🔐 اکانت – ali"), panel)
            with translation.override(panel):
                self.assertTrue(self.render(self.ali, "en", "plain").startswith("🔐 Account"))

    def test_api_formats(self):
        url = reverse("api_user_message", args=[self.ali.pk])
        all3 = self.client.get(url, {"lang": "en"}).json()
        self.assertEqual(set(all3) >= {"telegram", "plain", "html", "structure", "language"}, True)
        self.assertEqual(all3["structure"]["fields"][0], {"key": "server", "label": "Server", "tg": "🌐 Server", "value": self.server})
        self.assertEqual([link["key"] for link in all3["structure"]["links"]], ["setup"])
        for fmt in ("telegram", "plain", "html"):
            r = self.client.get(url, {"lang": "fa", "format": fmt}).json()
            self.assertEqual((r["language"], r["format"]), ("fa", fmt))
            self.assertEqual(r["text"], self.render(self.ali, "fa", fmt))
            self.assertEqual(all3[fmt], self.render(self.ali, "en", fmt))
        self.assertEqual(self.client.get(url, {"lang": "de"}).status_code, 400)
        self.assertEqual(self.client.get(url, {"format": "pdf"}).status_code, 400)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 401)

    def test_default_language_setting(self):
        url = reverse("api_user_message", args=[self.ali.pk])
        delivery = reverse("api_user_delivery", args=[self.ali.pk])
        self.assertEqual(PanelSettings.get().message_language, "fa")  # the default
        self.assertEqual(self.client.get(url).json()["language"], "fa")
        d = self.client.get(delivery).json()
        self.assertEqual(d["message_language"], "fa")
        self.assertEqual(set(d["messages"]), {"en", "fa"})
        self.assertTrue(d["message"].startswith("🔐 اکانت"))
        set_conf(message_language="en")
        self.assertEqual(self.client.get(url).json()["language"], "en")
        set_conf(message_language="panel")
        self.use_language("fa")
        self.assertEqual(self.client.get(url).json()["language"], "fa")
        self.use_language("en")
        self.assertEqual(self.client.get(url).json()["language"], "en")

    def test_settings_api_saves_new_options(self):
        r = self.client.post(reverse("api_settings_section", args=["message"]), json.dumps({"message_guide": False, "message_language": "panel"}),
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        ps = PanelSettings.get()
        self.assertEqual((ps.message_guide, ps.message_language, ps.message_android), (False, "panel", False))
        r = self.client.post(reverse("api_settings_section", args=["message"]), json.dumps({"message_language": "de"}), content_type="application/json")
        self.assertIn("message_language", r.json()["errors"])

    def test_new_user_defaults(self):
        ps = PanelSettings.get()
        self.assertEqual((ps.default_days, ps.default_devices), (30, 1))
        meta = self.client.get(reverse("api_meta")).json()["settings"]
        self.assertEqual((meta["default_days"], meta["default_devices"]), (30, 1))


class DefaultsMigrationTests(TransactionTestCase):
    """0008 sets 30 days / 1 device only where the old defaults (empty) are still in place."""

    before = ("vpn", "0007_short_links_guide_message")
    after = ("vpn", "0008_new_user_defaults")

    def migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate([target])
        return executor.loader.project_state([target]).apps

    def test_only_old_defaults_are_changed(self):
        apps = self.migrate(self.before)
        PanelSettings = apps.get_model("vpn", "PanelSettings")
        PanelSettings.objects.all().delete()
        PanelSettings.objects.create(pk=1, default_days=None, default_devices=None)
        apps = self.migrate(self.after)
        row = apps.get_model("vpn", "PanelSettings").objects.get(pk=1)
        self.assertEqual((row.default_days, row.default_devices), (30, 1))

        apps = self.migrate(self.before)
        PanelSettings = apps.get_model("vpn", "PanelSettings")
        row = PanelSettings.objects.get(pk=1)
        self.assertEqual((row.default_days, row.default_devices), (None, None))  # reversible
        PanelSettings.objects.filter(pk=1).update(default_days=90, default_devices=3)
        apps = self.migrate(self.after)
        row = apps.get_model("vpn", "PanelSettings").objects.get(pk=1)
        self.assertEqual((row.default_days, row.default_devices), (90, 3))  # the admin's choice is kept

    def tearDown(self):
        self.migrate(("vpn", "0008_new_user_defaults"))
        prefs.invalidate()
