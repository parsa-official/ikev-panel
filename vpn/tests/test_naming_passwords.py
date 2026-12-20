"""Username pattern, "start on first connection" by default, and simple numeric passwords."""
import inspect
from unittest import mock

from django.urls import reverse

from vpn import naming, passwords, prefs
from vpn.models import GB, PanelSettings, UnmanagedLogin, VPNUser, generate_password

from .base import HTMX, Base


def set_settings(**values):
    PanelSettings.objects.update_or_create(pk=1, defaults=values)
    prefs.invalidate()


class NextUsernameTests(Base):
    def test_first_name_and_counting_up(self):
        self.assertEqual(naming.next_username("user", 2), "user01")
        for n in (1, 2, 3):
            self.make("user%02d" % n)
        self.assertEqual(naming.next_username("user", 2), "user04")

    def test_a_gap_is_not_refilled_the_highest_number_wins(self):
        self.make("user01")
        self.make("user05")
        self.assertEqual(naming.next_username("user", 2), "user06")

    def test_it_grows_past_the_padding(self):
        self.make("user99")
        self.assertEqual(naming.next_username("user", 2), "user100")
        self.assertEqual(naming.next_username("user", 4), "user0100")

    def test_logins_that_exist_only_on_the_server_count_too(self):
        self.make("user03")
        UnmanagedLogin.objects.create(kind="eap", name="user07", password="x")
        UnmanagedLogin.objects.create(kind="cert", name="user12", password="x")
        self.assertEqual(naming.next_username("user", 2), "user13")

    def test_names_that_are_not_prefix_plus_digits_are_ignored(self):
        for n in ("user1x", "xuser9", "users5", "user", "vpnuser", "user_08"):
            self.make(n)
        self.assertEqual(naming.next_username("user", 2), "user01")
        self.make("USER04")  # the case does not matter
        self.assertEqual(naming.next_username("user", 2), "user05")

    def test_other_prefix_and_digits_come_from_the_settings(self):
        set_settings(username_prefix="cust-", username_digits=3)
        self.make("cust-009")
        self.make("user50")
        self.assertEqual(self.client.get(reverse("next_username")).content.decode(), "cust-010")

    def test_the_create_form_is_prefilled_and_the_next_button_is_there(self):
        self.make("user01")
        self.make("user02")
        sheet = self.client.get(reverse("user_create"), **HTMX)
        self.assertEqual(sheet.context["form"].initial["username"], "user03")
        self.assertContains(sheet, 'value="user03"')
        self.assertContains(sheet, 'data-next-name="#id_username"')
        self.assertContains(sheet, 'data-url="%s"' % reverse("next_username"))
        self.assertContains(sheet, "Next")

    def test_the_next_endpoint_needs_a_login_and_is_plain_text(self):
        r = self.client.get(reverse("next_username"))
        self.assertEqual((r["Content-Type"].split(";")[0], r.content), ("text/plain", b"user01"))
        self.client.logout()
        self.assertEqual(self.client.get(reverse("next_username")).status_code, 302)

    def test_the_field_stays_editable(self):
        self.assertEqual(self.create(username="my.own-name").status_code, 302)
        self.assertTrue(VPNUser.objects.filter(username="my.own-name").exists())

    def test_taken_in_another_tab_gives_an_error_with_the_next_free_name(self):
        sheet = self.client.get(reverse("user_create"), **HTMX)
        suggested = sheet.context["form"].initial["username"]
        self.assertEqual(suggested, "user01")
        self.make("user01")  # "the other tab" made it meanwhile
        r = self.create(username=suggested)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "already taken")
        self.assertContains(r, "user02")
        self.assertEqual(VPNUser.objects.count(), 1)

    def test_a_server_only_login_of_the_same_kind_blocks_the_name(self):
        UnmanagedLogin.objects.create(kind="eap", name="user05", password="123456")
        r = self.create(username="user05", login_type="eap")
        self.assertContains(r, "already taken")
        self.assertContains(r, "user06")
        self.assertEqual(self.create(username="user05", login_type="cert").status_code, 302)  # a file login is a different thing

    def test_bulk_create_uses_the_prefix_and_continues_from_the_next_number(self):
        self.make("user01")
        self.make("user02")
        form = self.client.get(reverse("bulk_create")).context["form"]
        self.assertEqual((form.initial["prefix"], form.initial["start"], form.initial["padding"]), ("user", 3, 2))
        r = self.client.post(reverse("bulk_create"), {
            "prefix": "user", "count": "3", "start": "3", "padding": "2", "login_type": "eap", "days": "", "traffic_gb": "",
            "max_devices": "", "reset_interval": "none", "note": ""})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(sorted(VPNUser.objects.values_list("username", flat=True)), ["user01", "user02", "user03", "user04", "user05"])
        self.assertEqual(naming.next_username("user", 2), "user06")

    def test_bulk_create_reports_a_clash_with_the_next_free_name(self):
        UnmanagedLogin.objects.create(kind="eap", name="user04", password="x")
        r = self.client.post(reverse("bulk_create"), {
            "prefix": "user", "count": "3", "start": "3", "padding": "2", "login_type": "eap", "days": "", "traffic_gb": "",
            "max_devices": "", "reset_interval": "none", "note": ""})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "user04")
        self.assertContains(r, "next free name is user05")
        self.assertFalse(VPNUser.objects.exists())

    def test_settings_validation_and_hint(self):
        page = self.client.get(reverse("settings"))
        self.assertContains(page, "user01")  # the next name that will be suggested
        base = {"form": "defaults", "default_login": "both", "days_presets": "7", "gb_presets": "10", "username_prefix": "user",
                "username_digits": "2", "password_length": "6", "numeric_passwords": "on", "first_use_default": "on"}
        for bad in ({"username_prefix": "bad prefix"}, {"username_prefix": ""}, {"username_prefix": "x" * 21},
                    {"username_digits": "0"}, {"username_digits": "9"}):
            self.assertEqual(self.client.post(reverse("settings"), dict(base, **bad)).status_code, 200, bad)
        self.assertEqual(self.client.post(reverse("settings"), dict(base, username_prefix="cust", username_digits="3")).status_code, 302)
        ps = PanelSettings.get()
        self.assertEqual((ps.username_prefix, ps.username_digits), ("cust", 3))


class FirstConnectionDefaultTests(Base):
    def post(self, **extra):
        data = {"login_type": "eap", "username": "user01", "password": "", "days": "30", "traffic_gb": "", "max_devices": "",
                "reset_interval": "none", "note": ""}
        data.update(extra)
        return self.client.post(reverse("user_create"), data)

    def test_on_by_default_and_pre_checked(self):
        self.assertTrue(PanelSettings.get().first_use_default)
        sheet = self.client.get(reverse("user_create"), **HTMX)
        self.assertTrue(sheet.context["form"].initial["first_use"])
        self.assertRegex(sheet.content.decode(), r'<input type="checkbox" name="first_use"[^>]*checked')

    def test_a_normal_create_needs_no_extra_click(self):
        # the browser sends the pre-checked box
        self.post(first_use="on")
        u = self.get("user01")
        self.assertEqual((u.expires_at, u.first_use_days, u.waiting_first_use), (None, 30, True))

    def test_unchecking_keeps_the_old_behaviour(self):
        self.post()  # box unchecked
        u = self.get("user01")
        self.assertIsNotNone(u.expires_at)
        self.assertIsNone(u.first_use_days)
        self.assertAlmostEqual(u.days_left, 30, delta=1)

    def test_without_days_the_flag_just_means_no_expiry(self):
        self.assertEqual(self.post(first_use="on", days="").status_code, 302)
        u = self.get("user01")
        self.assertEqual((u.expires_at, u.first_use_days), (None, None))

    def test_the_setting_controls_the_checkbox_in_both_forms(self):
        set_settings(first_use_default=False)
        self.assertFalse(self.client.get(reverse("user_create"), **HTMX).context["form"].initial["first_use"])
        self.assertFalse(self.client.get(reverse("bulk_create")).context["form"].initial["first_use"])
        set_settings(first_use_default=True)
        self.assertTrue(self.client.get(reverse("bulk_create")).context["form"].initial["first_use"])

    def test_bulk_with_first_use(self):
        r = self.client.post(reverse("bulk_create"), {
            "prefix": "user", "count": "2", "start": "1", "padding": "2", "login_type": "eap", "days": "10", "first_use": "on",
            "traffic_gb": "", "max_devices": "", "reset_interval": "none", "note": ""})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(sorted(VPNUser.objects.values_list("first_use_days", flat=True)), [10, 10])

    def test_the_settings_page_can_turn_it_off(self):
        base = {"form": "defaults", "default_login": "both", "days_presets": "7", "gb_presets": "10", "username_prefix": "user",
                "username_digits": "2", "password_length": "6", "numeric_passwords": "on"}  # first_use_default absent = off
        self.assertEqual(self.client.post(reverse("settings"), base).status_code, 302)
        self.assertFalse(PanelSettings.get().first_use_default)


class PasswordTests(Base):
    def test_generated_passwords_are_numeric_with_the_set_length(self):
        for length in (6, 8, 12):
            set_settings(password_length=length)
            ps = prefs.panel_settings()
            for _ in range(20):
                pw = passwords.generate(ps)
                self.assertEqual((len(pw), pw.isascii() and pw.isdigit()), (length, True), pw)

    def test_with_numeric_off_they_are_letters_and_digits(self):
        set_settings(numeric_passwords=False, password_length=12)
        seen = "".join(passwords.generate(prefs.panel_settings()) for _ in range(40))
        self.assertTrue(any(c.isalpha() for c in seen) and any(c.isdigit() for c in seen))
        self.assertTrue(seen.isalnum() and seen.isascii())

    def test_they_come_from_the_secure_generator(self):
        source = inspect.getsource(generate_password)
        self.assertIn("secrets.choice", source)
        self.assertNotIn("random.", source)
        with mock.patch("vpn.models.secrets.choice", side_effect=lambda seq: seq[0]) as spy:
            self.assertEqual(generate_password(length=7, numeric=True), "0000000")
            self.assertEqual(spy.call_count, 7)

    def test_the_default_for_a_new_user_is_six_digits(self):
        self.create(username="user01")
        pw = self.get("user01").password
        self.assertEqual((len(pw), pw.isdigit()), (6, True))

    def test_manual_passwords_numeric_on(self):
        ps = prefs.panel_settings()
        for ok in ("123456", "0000000000", "9" * 64):
            self.assertEqual(passwords.validate(ok, ps), ok)
        for bad in ("12345", "", "abc123", "12 3456", "123456\"", "123\\456", "١٢٣٤٥٦", "۱۲۳۴۵۶", "9" * 65, "12-3456"):
            with self.assertRaises(Exception, msg=repr(bad)):
                passwords.validate(bad, ps)

    def test_manual_passwords_numeric_off(self):
        set_settings(numeric_passwords=False)
        ps = prefs.panel_settings()
        for ok in ("abc123", "Abcdefgh1234", "123456"):
            self.assertEqual(passwords.validate(ok, ps), ok)
        for bad in ("abc12", "abc 123", 'abc"123', "abc\\123", "abc-123", "пароль123"):
            with self.assertRaises(Exception, msg=repr(bad)):
                passwords.validate(bad, ps)

    def test_typed_password_in_the_form(self):
        self.assertEqual(self.create(username="a1", password="123456").status_code, 302)
        self.assertEqual(self.get("a1").password, "123456")
        for bad in ("12345", "abc123", "1234 56"):
            r = self.create(username="a2", password=bad)
            self.assertEqual(r.status_code, 200, bad)
        self.assertFalse(VPNUser.objects.filter(username="a2").exists())

    def test_the_form_explains_the_rule(self):
        self.assertContains(self.client.get(reverse("user_create"), **HTMX), "digits only")
        set_settings(numeric_passwords=False)
        self.assertContains(self.client.get(reverse("user_create"), **HTMX), "letters and digits")

    def test_existing_users_keep_their_passwords(self):
        u = self.make("old", "eap", password="Abcdefgh1234567")  # made when the rules were different
        self.client.post(reverse("settings"), {"form": "defaults", "default_login": "both", "days_presets": "7", "gb_presets": "10",
                                               "username_prefix": "user", "username_digits": "2", "password_length": "6", "numeric_passwords": "on"})
        self.cycle()
        self.assertEqual(self.get("old").password, "Abcdefgh1234567")
        self.assertEqual(self.server()["users"], {"old": "Abcdefgh1234567"})
        edit = {"login_type": "eap", "password": "Abcdefgh1234567", "days": "", "traffic_gb": "", "max_devices": "2",
                "reset_interval": "none", "note": "edited", "enabled": "on"}
        self.assertEqual(self.client.post(reverse("user_detail", args=[u.pk]), edit).status_code, 302)  # unchanged password is accepted
        self.assertEqual((self.get("old").note, self.get("old").password), ("edited", "Abcdefgh1234567"))
        # but a NEW password must follow today's rule
        self.assertEqual(self.client.post(reverse("user_detail", args=[u.pk]), dict(edit, password="newpass99")).status_code, 200)
        self.assertEqual(self.client.post(reverse("user_detail", args=[u.pk]), dict(edit, password="654321")).status_code, 302)
        self.assertEqual(self.get("old").password, "654321")

    def test_length_setting_validation_and_hint(self):
        self.assertContains(self.client.get(reverse("settings")), "8 or more digits are recommended")
        base = {"form": "defaults", "default_login": "both", "days_presets": "7", "gb_presets": "10", "username_prefix": "user",
                "username_digits": "2", "numeric_passwords": "on"}
        for bad in ("5", "13", "0", "-1", "abc"):
            self.assertEqual(self.client.post(reverse("settings"), dict(base, password_length=bad)).status_code, 200, bad)
        for good in ("6", "8", "12"):
            self.assertEqual(self.client.post(reverse("settings"), dict(base, password_length=good)).status_code, 302, good)
            self.assertEqual(PanelSettings.get().password_length, int(good))

    def test_the_p12_password_is_shown_exactly_as_brooog_made_it(self):
        self.create(username="user01", login_type="cert")
        self.cycle()
        u = self.get("user01")
        self.assertEqual(len(u.p12_password), 12)
        self.assertTrue(u.p12_password.isalnum())  # brooog's own 12 letters/digits, not subject to the numeric-password rule
        card = self.client.get(reverse("user_delivery", args=[u.pk]), **HTMX)
        self.assertContains(card, 'data-secret="%s"' % u.p12_password)
        set_settings(password_length=12, numeric_passwords=True)
        self.assertEqual(self.get("user01").p12_password, u.p12_password)
