"""Part C: customer link, start-on-first-use, periodic reset, bulk create, usage history."""
import csv
import io
import re
import zipfile
from datetime import date, datetime, timedelta, timezone as dt_tz

from django.urls import reverse
from django.utils import timezone

from vpn import prefs
from vpn.models import GB, UsageDaily, VPNUser, add_months, next_reset_after
from vpn.views import daily_series, top_users_this_month
from vpn.worker import USAGE_KEEP_DAYS, local_date

from .base import HTMX, S, Base


class CustomerPageTests(Base):
    def setUp(self):
        super().setUp()
        self.create(username="ali", login_type="both", password="12345678", traffic_gb="10", days="30")
        self.create(username="bob", login_type="cert")
        self.cycle()
        self.ali, self.bob = self.get("ali"), self.get("bob")
        self.client.logout()  # the customer has no login

    def page(self, user):
        return self.client.get(reverse("customer", args=[user.token]))

    def test_page_without_login(self):
        r = self.page(self.ali)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "ali")
        self.assertContains(r, "12345678")  # the password is in the page (behind a «show» button in the UI)
        self.assertContains(r, "Show")
        self.assertContains(r, "ali.p12")
        self.assertContains(r, "ca.mobileconfig")
        self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow, noarchive")
        self.assertIn("no-store", r["Cache-Control"])
        html = r.content.decode()
        for admin_only in ('href="%s"' % reverse("settings"), 'href="%s"' % reverse("users"), 'href="%s"' % reverse("dashboard"),
                           'href="%s"' % reverse("live"), "hx-post", "hx-get", "bottomnav", "sheet-body"):
            self.assertNotIn(admin_only, html)
        forms = re.findall(r'<form[^>]*action="([^"]+)"', html)
        self.assertEqual(forms, [reverse("customer_language")])  # the only form is the EN / فا switch

    def test_status_numbers(self):
        VPNUser.objects.filter(pk=self.ali.pk).update(used_bytes=4 * GB)
        r = self.page(self.ali)
        self.assertContains(r, "6 GB")  # 10 - 4 left
        self.assertContains(r, "30 days")

    def test_cert_only_customer_sees_only_the_android_tab(self):
        r = self.page(self.bob)
        self.assertContains(r, "bob.p12")
        self.assertNotContains(r, "ca.cer")
        self.assertNotContains(r, "iPhone / iPad")

    def test_p12_by_token_is_the_current_file_and_only_theirs(self):
        r = self.client.get(reverse("customer_file", args=[self.bob.token, "bob.p12"]))
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "application/x-pkcs12"))
        self.assertEqual(b"".join(r.streaming_content), b"FAKE-P12 bob")
        self.assertEqual(self.client.get(reverse("customer_file", args=[self.bob.token, "ali.p12"])).status_code, 404)
        for bad in ("passwd", "..%2Fdb.sqlite3", "bob.p12.bak", "ca.pem.bak"):
            self.assertEqual(self.client.get("/s/%s/file/%s" % (self.bob.token, bad)).status_code, 404, bad)
        for name in ("ca.mobileconfig", "ca.pem", "ca.cer", "windows-setup.ps1"):
            self.assertEqual(self.client.get(reverse("customer_file", args=[self.ali.token, name])).status_code, 200, name)

    def test_regenerated_token_invalidates_the_old_link(self):
        old = self.ali.token
        self.client.login(username="admin", password="x" * 12)
        self.assertEqual(self.client.post(reverse("user_token_regenerate", args=[self.ali.pk])).status_code, 302)
        self.client.logout()
        new = self.get("ali").token
        self.assertNotEqual(old, new)
        self.assertEqual(self.client.get(reverse("customer", args=[old])).status_code, 404)
        self.assertEqual(self.client.get(reverse("customer_file", args=[old, "ali.p12"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("customer", args=[new])).status_code, 200)

    def test_deleted_customer_page_is_gone(self):
        VPNUser.objects.filter(pk=self.ali.pk).update(status=S.DELETING)
        self.assertEqual(self.page(self.ali).status_code, 404)

    def test_inactive_customer_gets_no_login_details(self):
        VPNUser.objects.filter(pk=self.ali.pk).update(status=S.EXPIRED)
        r = self.page(self.ali)
        self.assertContains(r, "not active right now")
        self.assertNotContains(r, "12345678")

    def test_guessing_links_is_rate_limited(self):
        for i in range(12):
            self.assertEqual(self.client.get("/s/%s/" % ("x" * 43)).status_code, 404)
        r = self.client.get("/s/%s/" % ("y" * 43))
        self.assertEqual(r.status_code, 429)
        self.assertEqual(self.page(self.ali).status_code, 429)  # even a valid link waits (same visitor)
        from django.core.cache import cache

        cache.clear()
        self.assertEqual(self.page(self.ali).status_code, 200)

    def test_short_or_odd_tokens_are_404(self):
        for token in ("a", "x" * 5, "x" * 100):
            self.assertEqual(self.client.get("/s/%s/" % token).status_code, 404)

    def test_admin_shows_link_and_qr(self):
        self.client.login(username="admin", password="x" * 12)
        r = self.client.get(reverse("user_detail", args=[self.ali.pk]))
        self.assertContains(r, "/s/%s/" % self.ali.token)
        self.assertContains(r, "<svg")  # the QR code, drawn on the server
        self.assertContains(r, "Anyone with this link can connect")
        self.assertIn("<svg", r.context["qr"])

    def test_public_url_setting_changes_the_link(self):
        from vpn.models import PanelSettings

        PanelSettings.objects.update_or_create(pk=1, defaults={"public_url": "https://vpn.example.org:8090"})
        prefs.invalidate()
        self.client.login(username="admin", password="x" * 12)
        r = self.client.get(reverse("user_detail", args=[self.ali.pk]))
        self.assertEqual(r.context["link"], "https://vpn.example.org:8090/s/%s/" % self.ali.token)


class FirstUseAndResetTests(Base):
    def test_clock_starts_at_the_first_connection(self):
        self.create(username="ali", login_type="both", days="30", first_use="on")
        self.create(username="bob", days="30")
        self.cycle()
        u = self.get("ali")
        self.assertEqual((u.expires_at, u.first_use_days, u.waiting_first_use), (None, 30, True))
        self.assertEqual(u.status, S.ACTIVE)
        self.assertContains(self.client.get(reverse("users")), "Not connected yet")
        self.cycle(2)
        self.assertIsNone(self.get("ali").expires_at)

        before = timezone.now()
        self.backend.connect("ali", 100, kind="cert")  # the Android login counts too
        self.cycle()
        u = self.get("ali")
        self.assertFalse(u.waiting_first_use)
        self.assertIsNone(u.first_use_days)
        self.assertAlmostEqual((u.expires_at - before).total_seconds(), 30 * 86400, delta=60)
        end = u.expires_at
        self.backend.connect("ali", 200, kind="eap")
        self.cycle()
        self.assertEqual(self.get("ali").expires_at, end)  # not moved again
        self.assertIsNotNone(self.get("bob").expires_at)  # a normal user keeps counting from creation

    def test_edit_page_shows_and_keeps_the_first_use_setting(self):
        self.create(username="ali", days="30", first_use="on")
        u = self.get("ali")
        page = self.client.get(reverse("user_detail", args=[u.pk]))
        self.assertContains(page, "Start on first connection")
        r = self.client.post(reverse("user_detail", args=[u.pk]), {
            "login_type": "eap", "password": u.password, "days": "30", "first_use": "on", "traffic_gb": "", "max_devices": "",
            "reset_interval": "none", "note": "hi", "enabled": "on"})
        self.assertEqual(r.status_code, 302)
        u.refresh_from_db()
        self.assertEqual((u.first_use_days, u.expires_at, u.note), (30, None, "hi"))

    def test_quick_extend_while_waiting_adds_days_to_the_plan(self):
        self.create(username="ali", days="30", first_use="on")
        u = self.get("ali")
        self.client.post(reverse("user_quick", args=[u.pk, "extend30"]))
        u.refresh_from_db()
        self.assertEqual((u.first_use_days, u.expires_at), (60, None))

    def test_monthly_reset_across_a_month_boundary(self):
        self.create(username="ali", login_type="both", traffic_gb="1", reset_interval="monthly")
        self.cycle()
        u = self.get("ali")
        self.assertIsNotNone(u.next_reset_at)
        self.assertEqual(add_months(datetime(2026, 1, 31, tzinfo=dt_tz.utc), 1), datetime(2026, 2, 28, tzinfo=dt_tz.utc))
        self.assertEqual(add_months(datetime(2026, 12, 15, tzinfo=dt_tz.utc), 1), datetime(2027, 1, 15, tzinfo=dt_tz.utc))

        self.backend.connect("ali", int(1.2 * GB), kind="eap")
        self.cycle(2)
        u = self.get("ali")
        self.assertEqual((u.status, u.cert_provisioned), (S.QUOTA, False))
        old_p12 = u.p12_password

        # "a month later": the schedule is due
        VPNUser.objects.filter(pk=u.pk).update(next_reset_at=timezone.now() - timedelta(days=1))
        self.cycle()
        u = self.get("ali")
        self.assertEqual((u.used_bytes, u.status), (0, S.ACTIVE))
        self.assertGreater(u.next_reset_at, timezone.now() + timedelta(days=20))  # next month
        self.assertTrue(u.eap_provisioned and u.cert_provisioned)
        self.assertEqual((u.cert_generation, u.android_file_changed), (2, True))  # B3 applies: new certificate
        self.assertNotEqual(u.p12_password, old_p12)

    def test_missed_periods_are_skipped(self):
        self.create(username="ali", traffic_gb="1", reset_interval="daily")
        u = self.get("ali")
        VPNUser.objects.filter(pk=u.pk).update(next_reset_at=timezone.now() - timedelta(days=10), used_bytes=5)
        self.cycle()
        u = self.get("ali")
        self.assertEqual(u.used_bytes, 0)
        self.assertGreater(u.next_reset_at, timezone.now())
        self.assertLessEqual(u.next_reset_at, timezone.now() + timedelta(days=1, minutes=1))

    def test_no_schedule_no_reset(self):
        self.create(username="ali", traffic_gb="1")
        VPNUser.objects.update(used_bytes=1234)
        self.cycle()
        self.assertEqual(self.get("ali").used_bytes, 1234)
        self.assertIsNone(next_reset_after(timezone.now(), "none"))

    def test_next_reset_date_is_shown(self):
        self.create(username="ali", traffic_gb="1", reset_interval="weekly")
        u = self.get("ali")
        self.assertContains(self.client.get(reverse("user_detail", args=[u.pk])), "Next reset")


class BulkTests(Base):
    def post_bulk(self, **extra):
        data = {"prefix": "cust-", "count": "50", "start": "1", "padding": "3", "login_type": "both", "days": "30", "traffic_gb": "20",
                "max_devices": "2", "reset_interval": "none", "note": "batch"}
        data.update(extra)
        return self.client.post(reverse("bulk_create"), data)

    def test_fifty_users_with_both_logins(self):
        r = self.post_bulk()
        self.assertEqual(r.status_code, 302)
        batch = r["Location"].rstrip("/").split("/")[-1]
        users = VPNUser.objects.filter(batch=batch)
        self.assertEqual(users.count(), 50)
        names = sorted(users.values_list("username", flat=True))
        self.assertEqual((names[0], names[-1]), ("cust-001", "cust-050"))
        self.assertEqual(len({u.password for u in users}), 50)
        self.assertEqual(len({u.token for u in users}), 50)
        self.assertTrue(all(u.has_eap and u.has_cert and u.max_devices == 2 for u in users))

        page = self.client.get(r["Location"])
        self.assertContains(page, "cust-025")
        self.assertEqual(page.context["pending"], 50)
        cycles = 0
        while self.client.get(r["Location"], **HTMX).context["pending"] and cycles < 8:
            self.cycle()
            cycles += 1
        self.assertGreater(cycles, 1)  # the work was spread over several cycles (a per-cycle budget), not one huge one
        self.assertEqual(len(self.server()["users"]), 50)
        self.assertEqual(len(self.server()["certs"]), 50)

        done = self.client.get(r["Location"])
        self.assertEqual((done.context["pending"], done.context["ready_p12"]), (0, 50))

        resp = self.client.get(reverse("bulk_csv", args=[batch]))
        rows = list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))
        self.assertEqual(rows[0], ["username", "password", "p12_password", "status_link", "status"])
        self.assertEqual(len(rows), 51)
        by_name = {r_[0]: r_ for r_ in rows[1:]}
        u = self.get("cust-007")
        self.assertEqual(by_name["cust-007"][1:3], [u.password, u.p12_password])
        self.assertTrue(by_name["cust-007"][3].endswith("/s/%s/" % u.token))
        self.assertEqual(by_name["cust-007"][4], "active")

        z = zipfile.ZipFile(io.BytesIO(self.client.get(reverse("bulk_zip", args=[batch])).content))
        self.assertEqual(len(z.namelist()), 50)
        self.assertEqual(z.read("cust-007.p12"), b"FAKE-P12 cust-007")
        printable = self.client.get(reverse("bulk_print", args=[batch]))
        self.assertContains(printable, "cust-050")
        self.assertContains(printable, "/s/%s/" % u.token)

    def test_validation(self):
        self.create(username="cust-002")
        r = self.post_bulk(count="5")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "cust-002")  # name taken
        self.assertEqual(self.post_bulk(count="201").status_code, 200)
        self.assertEqual(self.post_bulk(prefix="bad prefix").status_code, 200)
        self.assertEqual(self.post_bulk(prefix="x" * 60, padding="8").status_code, 200)  # a name longer than 64
        self.assertEqual(self.post_bulk(prefix="", start="0", padding="0", count="3", login_type="cert").status_code, 302)  # names 0,1,2
        self.assertEqual(VPNUser.objects.filter(batch__gt="").count(), 3)

    def test_unknown_batch_is_404(self):
        for b in ("zzzzzzzz", "12345678", "../x"):
            self.assertEqual(self.client.get("/legacy/users/bulk/%s/" % b.replace("/", "%2F")).status_code, 404)

    def test_eap_only_batch_has_no_zip(self):
        r = self.post_bulk(count="3", login_type="eap")
        batch = r["Location"].rstrip("/").split("/")[-1]
        self.assertEqual(self.client.get(reverse("bulk_zip", args=[batch])).status_code, 404)


class UsageHistoryTests(Base):
    def test_daily_rows_and_chart(self):
        self.create(username="ali", login_type="both")
        self.create(username="bob")
        self.cycle()
        self.backend.connect("ali", 1000, kind="eap")
        self.backend.connect("ali", 5000, kind="cert")
        self.backend.connect("bob", 2000)
        self.backend.connect("", 700, kind="psk")  # not a panel user: only in the whole-VPN row
        self.cycle()
        self.backend.connect("ali", 2500, kind="eap")
        self.cycle()
        today = local_date(timezone.now())
        ali, bob = self.get("ali"), self.get("bob")
        self.assertEqual(UsageDaily.objects.get(date=today, user=ali).bytes, 1000 + 5000 + 1500)
        self.assertEqual(UsageDaily.objects.get(date=today, user=bob).bytes, 2000)
        self.assertEqual(UsageDaily.objects.get(date=today, user=None).bytes, 1000 + 5000 + 2000 + 700 + 1500)
        self.assertEqual(ali.used_bytes, UsageDaily.objects.get(date=today, user=ali).bytes)

        series = daily_series(ali, 30)
        self.assertEqual((len(series["bars"]), series["total"], series["bars"][-1]["bytes"]), (30, 7500, 7500))
        self.assertTrue(all(b["bytes"] == 0 for b in series["bars"][:-1]))
        vpn = daily_series(None, 30)
        self.assertEqual(vpn["total"], 10200)
        top = top_users_this_month()
        self.assertEqual([t["name"] for t in top], ["ali", "bob"])
        self.assertEqual(top[0]["pct"], 100)

        page = self.client.get(reverse("user_detail", args=[ali.pk]))
        self.assertContains(page, "<rect")
        dash = self.client.get(reverse("dashboard"))
        self.assertContains(dash, "VPN traffic, last 30 days")
        self.assertContains(dash, "Top users this month")
        self.assertContains(dash, "ali")

    def test_old_rows_are_pruned_after_180_days(self):
        self.create(username="ali")
        u = self.get("ali")
        today = local_date(timezone.now())
        UsageDaily.objects.create(date=today - timedelta(days=USAGE_KEEP_DAYS + 2), user=u, bytes=5)
        UsageDaily.objects.create(date=today - timedelta(days=USAGE_KEEP_DAYS + 2), user=None, bytes=5)
        UsageDaily.objects.create(date=today - timedelta(days=USAGE_KEEP_DAYS - 2), user=u, bytes=5)
        self.cycle()
        self.assertEqual(sorted(UsageDaily.objects.values_list("bytes", flat=True)), [5])

    def test_usage_goes_with_the_user(self):
        self.create(username="ali")
        self.cycle()
        self.backend.connect("ali", 100)
        self.cycle()
        self.client.post(reverse("user_delete", args=[self.get("ali").pk]))
        self.cycle()
        self.assertFalse(UsageDaily.objects.filter(user__isnull=False).exists())
        self.assertTrue(UsageDaily.objects.filter(user__isnull=True).exists())  # the VPN total stays

    def test_local_date_follows_the_time_zone_setting(self):
        from vpn.models import PanelSettings

        PanelSettings.objects.update_or_create(pk=1, defaults={"time_zone": "Pacific/Kiritimati"})  # UTC+14
        prefs.invalidate()
        late = datetime(2026, 12, 20, 23, 30, tzinfo=dt_tz.utc)
        self.assertEqual(local_date(late), date(2026, 12, 21))
        PanelSettings.objects.filter(pk=1).update(time_zone="America/Los_Angeles")
        prefs.invalidate()
        self.assertEqual(local_date(late), date(2026, 12, 20))
