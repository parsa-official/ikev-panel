"""English (default) and Persian: language choice, direction, fonts, digits, dates, the customer page, the catalog."""
import importlib.util
import re
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone, translation

from vpn import delivery, prefs
from vpn.models import AdminProfile, PanelSettings, VPNUser

from .base import HTMX, Base

FA_DIGITS = "۰۱۲۳۴۵۶۷۸۹"


class LanguageChoiceTests(Base):
    def test_english_ltr_is_the_default_and_the_browser_language_is_ignored(self):
        r = self.client.get(reverse("dashboard"), HTTP_ACCEPT_LANGUAGE="fa-IR,fa;q=0.9")
        self.assertContains(r, '<html lang="en" dir="ltr">')
        self.assertContains(r, "Dashboard")
        self.assertEqual(r["Content-Language"], "en")

    def test_switching_to_persian_flips_language_and_direction(self):
        r = self.client.post(reverse("set_language"), {"language": "fa", "next": reverse("users")})
        self.assertRedirects(r, reverse("users"), fetch_redirect_response=False)
        self.assertEqual(r.cookies["django_language"].value, "fa")
        self.assertEqual(AdminProfile.objects.get().language, "fa")  # remembered per admin, in the database
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, '<html lang="fa" dir="rtl">')
        self.assertContains(page, "داشبورد")
        self.assertNotContains(page, ">Dashboard<")
        self.use_language("en")
        self.assertContains(self.client.get(reverse("dashboard")), '<html lang="en" dir="ltr">')
        self.assertEqual(AdminProfile.objects.get().language, "en")

    def test_the_saved_choice_follows_the_admin_to_another_browser(self):
        self.use_language("fa")
        other = Client()  # no cookie at all
        other.login(username="admin", password="x" * 12)
        self.assertContains(other.get(reverse("dashboard")), 'dir="rtl"')

    def test_login_page_has_the_switch_and_remembers_in_a_cookie(self):
        anon = Client()
        page = anon.get(reverse("login"))
        self.assertContains(page, 'class="langsw"')
        self.assertContains(page, 'dir="ltr"')
        r = anon.post(reverse("set_language"), {"language": "fa", "next": reverse("login")})
        self.assertEqual(r.cookies["django_language"].value, "fa")
        self.assertRedirects(r, reverse("login"), fetch_redirect_response=False)
        login = anon.get(reverse("login"))
        self.assertContains(login, 'dir="rtl"')
        self.assertContains(login, "ورود")
        self.assertEqual(AdminProfile.objects.count(), 0)  # nobody is signed in: the cookie is all there is

    def test_switch_is_in_the_header_and_the_mobile_menu(self):
        html = self.client.get(reverse("dashboard")).content.decode()
        self.assertGreaterEqual(html.count('name="language"'), 4)  # two buttons in the header, two in the More menu
        self.assertIn('id="more-menu"', html)
        self.assertRegex(html, r'(?s)class="topbar".*?class="langsw"')

    def test_bad_values_fall_back_safely(self):
        r = self.client.post(reverse("set_language"), {"language": "xx", "next": "https://evil.example/"})
        self.assertEqual(r.cookies["django_language"].value, "en")
        self.assertEqual(r["Location"], reverse("dashboard"))  # an outside address is never followed
        self.assertEqual(self.client.get(reverse("set_language")).status_code, 405)

    def test_every_admin_page_works_in_persian(self):
        u = self.make("user01", "both", password="123456")
        self.cycle()
        self.use_language("fa")
        for name, args in (("dashboard", []), ("users", []), ("status", []), ("settings", []), ("live", []), ("psk", []),
                           ("bulk_create", []), ("user_create", []), ("user_detail", [u.pk])):
            r = self.client.get(reverse(name, args=args))
            self.assertEqual(r.status_code, 200, name)
            html = r.content.decode()
            if name != "status":  # the status cards are a fragment of a page
                self.assertIn('dir="rtl"', html, name)
            self.assertNotIn("%(", html, name)  # no placeholder was left unformatted
        for name, args in (("user_create", []), ("user_delivery", [u.pk])):
            self.assertEqual(self.client.get(reverse(name, args=args), **HTMX).status_code, 200, name)


class FontsAndLayoutTests(Base):
    def test_fonts_are_vendored_and_chosen_per_language(self):
        for name in ("Inter.woff2", "Inter-OFL.txt", "Vazirmatn.woff2", "Vazirmatn-OFL.txt"):
            self.assertTrue(finders.find("vpn/" + name), name)
        css = (Path(settings.BASE_DIR) / "vpn/static/vpn/panel.css").read_text()
        self.assertIn('font-family: "Inter"', css)
        self.assertRegex(css, r'html\[lang="fa"\] body \{[^}]*"Vazirmatn", "Inter"')
        self.assertRegex(css, r'body \{[^}]*font-family: "Inter", "Vazirmatn"')
        self.assertIn("tabular-nums", css)

    def test_layout_uses_logical_css_properties(self):
        """Both directions must look right, so no physical left/right in the stylesheet (except the one place
        that positions a pop-up with JavaScript)."""
        css = (Path(settings.BASE_DIR) / "vpn/static/vpn/panel.css").read_text()
        offenders = []
        for n, line in enumerate(css.splitlines(), 1):
            if re.search(r"(margin|padding|border)-(left|right)\b|(?<![-\w])(left|right)\s*:|text-align\s*:\s*(left|right)|float\s*:", line):
                offenders.append((n, line.strip()))
        self.assertEqual(offenders, [])

    def test_pages_load_no_third_party_assets(self):
        for name in ("dashboard", "users", "settings", "login"):
            html = self.client.get(reverse(name)).content.decode()
            self.assertNotRegex(html, r'(src|href)="https?://')


class DigitsAndDatesTests(Base):
    def setUp(self):
        super().setUp()
        self.user = self.make("user01", "eap", password="123456", used_bytes=5 * 1024 ** 3, traffic_limit=10 * 1024 ** 3,
                              expires_at=timezone.now() + timezone.timedelta(days=12), max_devices=3, online=2)

    def detail(self):
        return self.client.get(reverse("user_detail", args=[self.user.pk])).content.decode()

    def test_english_uses_western_digits_and_gregorian_dates(self):
        html = self.detail()
        self.assertRegex(html, r"\d{4}-\d{2}-\d{2}")
        self.assertIn("5 GB", html)
        self.assertIn("2 of 3 devices connected", html)
        self.assertFalse(set(FA_DIGITS) & set(html))

    def test_persian_uses_persian_digits_and_jalali_dates(self):
        self.use_language("fa")
        html = self.detail()
        self.assertRegex(html, r"[۱۴]\d{3}/".replace("\\d", "[۰-۹]"))  # a Jalali year (۱۴۰۵ ...) with slashes
        self.assertRegex(html, r"[۰-۹]{4}/[۰-۹]{2}/[۰-۹]{2}")
        self.assertIn("۵ گیگ", html)
        self.assertIn("۲ از ۳ دستگاه وصل", html)

    def test_persian_without_jalali_shows_gregorian_with_persian_digits(self):
        PanelSettings.objects.update_or_create(pk=1, defaults={"jalali": False})
        prefs.invalidate()
        self.use_language("fa")
        html = self.detail()
        self.assertRegex(html, r"[۰-۹]{4}-[۰-۹]{2}-[۰-۹]{2}")
        self.assertNotRegex(html, r"[۰-۹]{4}/[۰-۹]{2}/[۰-۹]{2}")

    def test_usernames_passwords_and_ips_stay_western_in_persian(self):
        self.use_language("fa")
        card = self.client.get(reverse("user_delivery", args=[self.user.pk]), **HTMX).content.decode()
        self.assertIn('data-secret="123456"', card)  # the password
        self.assertIn("user01", card)
        self.assertNotIn("۱۲۳۴۵۶", card)
        self.assertRegex(card, r'<span class="fv ltr">user01</span>')
        self.backend.connect("user01", 10, remote_host="203.0.113.77")
        self.cycle()
        live = self.client.get(reverse("live")).content.decode()
        self.assertIn("203.0.113.77", live)
        self.assertRegex(live, r'class="ltr"[^>]*>user01</a>')

    def test_filters_follow_the_language(self):
        from vpn.templatetags import vpn_ui

        with translation.override("en"):
            self.assertEqual((vpn_ui.size(1536), vpn_ui.num(12), vpn_ui.speed(2048), vpn_ui.duration(90000)), ("1.5 KB", "12", "2 KB/s", "1 day and 1 hour"))
        with translation.override("fa"):
            self.assertEqual((vpn_ui.size(1536), vpn_ui.num(12), vpn_ui.speed(2048), vpn_ui.duration(90000)), ("۱٫۵ کیلو", "۱۲", "۲ کیلو در ثانیه", "۱ روز و ۱ ساعت"))
            self.assertEqual(vpn_ui.size(None), "نامحدود")


class CustomerPageLanguageTests(Base):
    def setUp(self):
        super().setUp()
        self.make("user01", "both", password="123456")
        self.cycle()
        self.token = self.get("user01").token
        self.url = reverse("customer", args=[self.token])

    def test_default_english_with_its_own_switch(self):
        anon = Client()
        r = anon.get(self.url, HTTP_ACCEPT_LANGUAGE="fa")
        self.assertContains(r, '<html lang="en" dir="ltr">')
        self.assertContains(r, "Connection details")
        self.assertContains(r, reverse("customer_language"))

    def test_switch_is_remembered_in_a_cookie_and_independent_of_the_admin(self):
        self.use_language("fa")  # the admin works in Persian...
        anon = Client()
        self.assertContains(anon.get(self.url), 'dir="ltr"')  # ...the customer's page is still English
        r = anon.post(reverse("customer_language"), {"language": "fa", "next": self.url})
        self.assertEqual(r.cookies["cust_lang"].value, "fa")
        self.assertRedirects(r, self.url, fetch_redirect_response=False)
        page = anon.get(self.url)
        self.assertContains(page, 'dir="rtl"')
        self.assertContains(page, "اطلاعات اتصال")
        self.assertContains(page, "اندروید ۱۱ و جدیدتر")  # the setup guide is translated too
        self.assertNotIn("%(", page.content.decode())
        # and the admin's own pages are not affected by the customer's cookie
        self.use_language("en")
        admin = Client()
        admin.login(username="admin", password="x" * 12)
        admin.cookies["cust_lang"] = "fa"
        self.assertContains(admin.get(reverse("dashboard")), 'dir="ltr"')

    def test_the_customer_switch_never_redirects_outside_the_customer_area(self):
        for target in ("https://evil.example/", "/settings/", "//evil.example/s/x/", "javascript:alert(1)"):
            r = Client().post(reverse("customer_language"), {"language": "fa", "next": target})
            self.assertEqual(r["Location"], "/s/", target)

    def test_the_switch_works_with_csrf_enforced_like_in_a_real_browser(self):
        from django.middleware.csrf import _get_new_csrf_string  # noqa: F401  (only to show we use the real middleware)

        browser = Client(enforce_csrf_checks=True)
        page = browser.get(self.url)
        self.assertEqual(page["Referrer-Policy"], "same-origin")  # "no-referrer" makes browsers send "Origin: null" and CSRF refuses
        self.assertNotContains(page, 'content="no-referrer"')
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)
        ok = browser.post(reverse("customer_language"), {"language": "fa", "next": self.url, "csrfmiddlewaretoken": token})
        self.assertEqual(ok.status_code, 302)
        self.assertEqual(browser.post(reverse("customer_language"), {"language": "fa", "next": self.url}).status_code, 403)

    def test_get_is_refused(self):
        self.assertEqual(Client().get(reverse("customer_language")).status_code, 405)

    def test_copy_full_text_follows_the_panel_language(self):
        u = self.get("user01")

        def text():
            return self.client.get(reverse("user_delivery", args=[u.pk]), **HTMX).context["d"]["full_text"]

        en = text()
        self.assertTrue(en.startswith("🔐 Account – user01\n\n🌐 Server:\n```\n"))
        self.assertIn("👤 Username:\n```\nuser01\n```", en)
        self.assertNotIn("Add VPN Configuration", en)  # the guides stay on the pages, not in the message
        self.use_language("fa")
        fa = text()
        self.assertTrue(fa.startswith("🔐 اکانت – user01\n\n🌐 سرور:\n```\n"))
        self.assertIn("👤 یوزرنیم:\n```\nuser01\n```", fa)
        self.assertNotEqual(en, fa)
        self.assertIn("📲 راه‌اندازی: http://testserver/i/%s?lang=fa" % u.token, fa)
        self.assertIn("123456", fa)

    def test_manifest_follows_the_language(self):
        import json

        self.assertEqual(json.loads(self.client.get(reverse("manifest")).content)["name"], "IKEv2 Panel")
        self.use_language("fa")
        data = json.loads(self.client.get(reverse("manifest")).content)
        self.assertEqual((data["name"], data["dir"], data["lang"]), ("پنل IKEv2", "rtl", "fa"))


class CatalogTests(Base):
    def test_terminal_output_stays_english(self):
        from io import StringIO

        with translation.override("fa"):
            out = StringIO()
            call_command("ike_limit", "status", stdout=out)
            call_command("ike_limit", "print", stdout=out)
        text = out.getvalue()
        self.assertIn("rate limit: ON", text)
        self.assertFalse(re.search(r"[\u0600-\u06FF]", text))

    def test_the_persian_catalog_is_complete_and_compiled(self):
        po = Path(settings.BASE_DIR) / "locale/fa/LC_MESSAGES/django.po"
        mo = po.with_suffix(".mo")
        self.assertTrue(po.is_file() and mo.is_file(), "locale/fa must hold django.po and the compiled django.mo")
        with translation.override("fa"):
            self.assertEqual(translation.gettext("Dashboard"), "داشبورد")
            self.assertEqual(translation.ngettext("%(n)s day", "%(n)s days", 3) % {"n": 3}, "3 روز")
            self.assertEqual(translation.pgettext("size unit", "GB"), "گیگ")
        spec = importlib.util.spec_from_file_location("i18n_tool", Path(settings.BASE_DIR) / "deploy/tools/i18n_tool.py")
        try:
            tool = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(tool)
        except ModuleNotFoundError:  # polib is a development tool only
            self.skipTest("polib is not installed")
        self.assertEqual(tool.check(), 0, "run: python deploy/tools/i18n_tool.py update / check / compile")

    def test_every_message_in_the_mo_formats_with_the_same_placeholders(self):
        import gettext

        mo = Path(settings.BASE_DIR) / "locale/fa/LC_MESSAGES/django.mo"
        with open(str(mo), "rb") as fh:
            catalog = gettext.GNUTranslations(fh)._catalog
        placeholder = re.compile(r"%\([a-z_]+\)[sd]")
        checked = 0
        for key, translated in catalog.items():
            source = key[0] if isinstance(key, tuple) else key
            if not source:
                continue
            checked += 1
            self.assertEqual(sorted(placeholder.findall(source)), sorted(placeholder.findall(translated)), source)
        self.assertGreater(checked, 400)
