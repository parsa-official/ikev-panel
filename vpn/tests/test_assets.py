"""v2.3: two direct-download APKs (strongSwan, IKEv2 app) with real manifest checks, the import_assets command, the
guide pictures shipped with the panel (default vs uploaded) and the app icons. Fake APK fixtures only."""
import hashlib
import io
import json
import zipfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings
from django.urls import reverse

from vpn import apk, setup
from vpn.models import AppFile, GuideImage

from .apkfixture import apk_bytes, bundle_bytes
from .test_links_guide_message import png
from .test_setup_page import ANDROID, IPHONE, Users

STRONGSWAN = dict(package="org.strongswan.android", version_name="2.7.0", version_code=101)
IKEV2 = dict(package="app.brooog.strongikev2", version_name="2.7.8", version_code=558)


def pane(html, key):
    """The HTML of one platform pane (#su-ios / #su-android) of the setup page."""
    start = html.index('id="su-%s"' % key)
    end = html.find("</section>", start)
    return html[start:end]


def step_html(html, step):
    """One step of the setup page, up to the next step (a step's sub-lists have their own </li>)."""
    start = html.index('data-step-key="%s"' % step)
    ends = [i for i in (html.find('<li class="su-step"', start + 1), html.find("</section>", start), html.find("</details>", start)) if i > 0]
    return html[start:min(ends)]


class ApkUploadTests(Users):
    def upload(self, app, data, name="file.apk", **extra):
        f = io.BytesIO(data)
        f.name = name
        return self.client.post(reverse("api_apk", args=[app]), dict({"file": f}, **extra))

    def test_upload_download_and_details(self):
        for app, meta, data in (("strongswan", STRONGSWAN, apk_bytes(**STRONGSWAN)),):
            self.assertEqual(self.client.get("/apk/%s.apk" % app).status_code, 404)
            r = self.upload(app, data)
            self.assertEqual(r.status_code, 201, r.content)
            row = next(a for a in r.json()["apps"] if a["app"] == app)["file"]
            self.assertEqual((row["package"], row["version"], row["version_code"], row["size"], row["sha256"]),
                             (meta["package"], meta["version_name"], meta["version_code"], len(data), hashlib.sha256(data).hexdigest()))
            cache.clear()
            r = self.client.get("/apk/%s.apk" % app)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r["Content-Type"], "application/vnd.android.package-archive")
            self.assertIn('attachment; filename="%s-%s.apk"' % (app, meta["version_name"]), r["Content-Disposition"])
            self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow, noarchive")
            self.assertEqual(b"".join(r.streaming_content), data)
            self.assertEqual(oct((self.tmp / "apk" / ("%s.apk" % app)).stat().st_mode & 0o777), "0o640")
        self.assertEqual(self.client.get("/apk/other.apk").status_code, 404)
        self.assertEqual(sorted(p.name for p in (self.tmp / "apk").iterdir()), ["strongswan.apk"])  # no temp files
        listed = self.client.get(reverse("api_apks")).json()
        self.assertEqual([a["app"] for a in listed["apps"]], ["strongswan"])  # the IKEv2 app is Google Play only
        self.assertEqual(listed["max_mb"], 120)

    def test_the_ikev2_app_is_not_hosted(self):
        for package in ("app.brooog.strongikev2", "com.brooog.vpn"):
            self.assertEqual(self.upload("ikev2", apk_bytes(package=package)).status_code, 404)  # no such slot
            self.assertEqual(self.upload("strongswan", apk_bytes(package=package)).status_code, 400)  # not strongSwan
        cache.clear()
        self.assertEqual(self.client.get("/apk/ikev2.apk").status_code, 404)
        self.assertFalse(AppFile.objects.exists())

    def test_only_the_right_real_full_apk_is_accepted(self):
        good = apk_bytes(**STRONGSWAN)
        self.upload("strongswan", good)
        bad = [
            (b"not a zip at all", "x.apk", "not an Android app file"),
            (apk_bytes(manifest=False), "x.apk", "not an Android app file"),
            (b"", "x.apk", "empty"),
            (png(10, 10), "x.apk", "not an Android app file"),
            (apk_bytes(**IKEV2), "x.apk", "not strongSwan"),  # the other app
            (apk_bytes(package="com.evil.app"), "x.apk", "com.evil.app"),
            (apk_bytes(split="config.arm64_v8a", **STRONGSWAN), "x.apk", "split APK"),
            (apk_bytes(split_required=True, **STRONGSWAN), "x.apk", "split APK"),
            (bundle_bytes(), "x.apk", "split APK bundle"),
            (good, "base.apk", "split APK"),
            (good, "app.xapk", "split APK"),
        ]
        for data, name, why in bad:
            r = self.upload("strongswan", data, name)
            self.assertEqual(r.status_code, 400, name)
            self.assertIn(why, r.json()["detail"], name)
        self.assertEqual((self.tmp / "apk" / "strongswan.apk").read_bytes(), good)  # the previous file is kept
        self.assertEqual(sorted(p.name for p in (self.tmp / "apk").iterdir()), ["strongswan.apk"])
        self.assertEqual(self.upload("chrome", good).status_code, 404)

    def test_size_limit(self):
        with mock.patch.object(apk, "MAX_BYTES", 1000):
            r = self.upload("strongswan", apk_bytes(extra=b"x" * 2000, **STRONGSWAN))
        self.assertEqual(r.status_code, 400)
        self.assertIn("MB", r.json()["detail"])
        self.assertFalse(AppFile.objects.exists())

    def test_version_edit_delete_and_rate_limit(self):
        self.upload("strongswan", apk_bytes(**STRONGSWAN))
        url = reverse("api_apk", args=["strongswan"])
        r = self.client.patch(url, json.dumps({"version": "2.7.0-b"}), content_type="application/json")
        self.assertEqual(r.json()["apps"][0]["file"]["version"], "2.7.0-b")
        self.assertEqual(self.client.patch(url, json.dumps({"version": "x <b>"}), content_type="application/json").status_code, 400)
        r = self.client.delete(url)
        self.assertIsNone(r.json()["apps"][0]["file"])
        cache.clear()
        self.assertEqual(self.client.get("/apk/strongswan.apk").status_code, 404)
        from vpn.views_public import LIMIT_ALL

        self.upload("strongswan", apk_bytes(**STRONGSWAN))
        cache.set("cust-all-127.0.0.1", LIMIT_ALL[0])
        self.assertEqual(self.client.get("/apk/strongswan.apk").status_code, 429)

    def test_only_admins_may_upload(self):
        self.client.logout()
        self.assertIn(self.upload("strongswan", apk_bytes(**STRONGSWAN)).status_code, (401, 403))
        self.assertIn(self.client.get(reverse("api_apks")).status_code, (401, 403))


class DownloadButtonTests(Users):
    def setUp(self):
        super().setUp()
        apk.save("strongswan", [apk_bytes(**STRONGSWAN)])

    def test_android_step_one_has_store_and_apk_buttons(self):
        for user in (self.ali, None):  # the customer's page and the public /g
            html = pane(self.page(user, ANDROID), "android")
            ss = step_html(html, "install")  # the recommended method (strongSwan) comes first
            self.assertIn('data-test="store-google"', ss)
            self.assertIn(setup.PLAY_STRONGSWAN_URL, ss)
            self.assertIn('href="/apk/strongswan.apk" download data-test="apk-strongswan"', ss)
            self.assertIn("Direct download (APK)", ss)
            self.assertIn("v2.7.0", ss)
            self.assertIn("If the phone asks, allow installing from this source", ss)
            self.assertNotIn("Android app file", ss)  # one label on the APK badge
            self.assertNotIn("GPL", ss)  # the GPL line is in the page footer, not in a step
            page = self.page(user, ANDROID)
            foot = page[page.index('class="small center muted su-gpl"'):]
            self.assertIn('strongSwan: open source (GPL) · <a href="https://github.com/strongswan/strongswan"', foot)
            self.assertIn(">source</a>", foot)
            self.assertIn("strongswan-192.webp", ss)  # the icon next to the buttons
            other = html[html.index("su-other"):]
            self.assertNotIn("/apk/", other)  # the IKEv2 app: only its Google Play button
            self.assertNotIn("Direct download", other)
            self.assertIn(setup.PLAY_IKEV2_URL, other)
            self.assertNotIn("GPL", other)

    def test_persian_labels(self):
        html = pane(self.page(self.ali, ANDROID, lang="fa"), "android")
        self.assertIn("دانلود مستقیم (APK)", html)
        self.assertIn("اگه گوشی پرسید، اجازه‌ی نصب از این منبع رو بده", html)
        self.assertIn("strongSwan: متن‌باز (GPL) · ", self.page(self.ali, ANDROID, lang="fa"))

    def test_iphone_keeps_only_the_app_store(self):
        html = pane(self.page(self.ali, IPHONE), "ios")
        self.assertIn('data-test="store-apple"', html)
        self.assertNotIn("/apk/", html)
        self.assertNotIn("store-google", html)

    def test_without_apk_only_google_play(self):
        html = pane(self.page(self.ali, ANDROID), "android")
        self.assertIn("apk-strongswan", html)
        self.assertNotIn("apk-ikev2", html)
        self.assertIn(setup.PLAY_IKEV2_URL, html)
        apk.remove("strongswan")
        self.assertNotIn("Direct download", self.page(self.ali, ANDROID))


class IconTests(Users):
    def test_method_cards_have_icons(self):
        html = self.page(self.ali, IPHONE)
        ios = pane(html, "ios")
        head = ios[ios.index("su-head"):ios.index("</h2>")]
        self.assertIn("ikev2-192.webp", head)  # the IKEv2 app, with only the «IKEv2 app» label
        self.assertIn("IKEv2 app", head)
        summary = ios[ios.index("<summary"):ios.index("</summary>")]
        self.assertIn('<span class="app-ico"', summary)
        self.assertIn("<svg", summary)  # the profile method: a neutral settings mark, no app icon
        self.assertNotIn("/static/vpn/apps/", summary)
        android = pane(self.page(None, ANDROID), "android")
        self.assertIn("strongswan-192.webp", android[:android.index("</h2>")])
        for size in (96, 192):
            for app in ("ikev2", "strongswan"):
                for ext in ("webp", "png"):
                    self.assertTrue(Path("vpn/static/vpn/apps/%s-%d.%s" % (app, size, ext)).is_file())


class DefaultPictureTests(Users):
    DEFAULT = "/static/vpn/guide/ios-profile/download-1.webp"

    def test_every_default_exists_sits_on_a_real_step_and_has_no_metadata(self):
        from PIL import Image

        count = 0
        for method, steps in setup.DEFAULT_IMAGES.items():
            for step, files in steps.items():
                self.assertTrue(setup.slot_ok(method, step), (method, step))
                for d in files:
                    path = Path("vpn/static/vpn/guide") / d["file"]
                    self.assertNotIn("brooog", d["file"].lower())
                    with Image.open(path) as im:
                        self.assertEqual((im.format, im.size), ("WEBP", (d["w"], d["h"])))
                        self.assertLessEqual(im.width, 1080)
                        self.assertFalse(im.getexif())
                        self.assertNotIn("exif", im.info)
                    count += 1
        self.assertEqual(count, 16)
        self.assertNotIn("ios-brooog", setup.DEFAULT_IMAGES)  # the iPhone IKEv2 app has an overview instead
        # nothing left on disk that no step or overview uses
        used = {d["file"] for steps in setup.DEFAULT_IMAGES.values() for files in steps.values() for d in files}
        used |= {d["file"] for langs in setup.DEFAULT_OVERVIEWS.values() for d in langs.values()}
        on_disk = {str(p.relative_to("vpn/static/vpn/guide")) for p in Path("vpn/static/vpn/guide").rglob("*.webp")}
        self.assertEqual(on_disk, used)

    def test_default_is_shown_next_to_its_step(self):
        html = pane(self.page(self.ali, IPHONE), "ios")
        other = html[html.index("su-other"):]  # the profile method
        self.assertIn(self.DEFAULT, step_html(other, "download"))
        self.assertIn("/static/vpn/guide/ios-profile/enable-1.webp", step_html(other, "enable"))
        android = pane(self.page(self.ali, ANDROID), "android")
        install = step_html(android, "install")  # strongSwan step 1: icon, badges and the small line, no picture
        self.assertNotIn("/static/vpn/guide/", install)
        self.assertNotIn("data-carousel", install)
        self.assertIn("/static/vpn/guide/android-strongswan/connect-1.webp", step_html(android, "connect"))

    def test_uploaded_picture_replaces_the_default_and_reset_brings_it_back(self):
        r = self.client.post(reverse("api_guide"), {"device": "ios-profile", "step": "download", "file": io.BytesIO(png(300, 200))})
        self.assertEqual(r.status_code, 201)
        html = step_html(self.page(self.ali, IPHONE), "download")
        self.assertNotIn(self.DEFAULT, html)
        self.assertIn(r.json()["url"], html)
        self.assertIn("/static/vpn/guide/ios-profile/enable-1.webp", self.page(self.ali, IPHONE))  # other steps keep theirs
        payload = self.client.get(reverse("api_guide")).json()
        st = next(st for m in payload["methods"] if m["key"] == "ios-profile" for st in m["steps"] if st["key"] == "download")
        self.assertEqual([d["url"] for d in st["defaults"]], [self.DEFAULT, self.DEFAULT.replace("-1.", "-2.")])
        r = self.client.post(reverse("api_guide_reset"), json.dumps({"device": "ios-profile", "step": "download"}), content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(GuideImage.objects.filter(device="ios-profile", step="download").exists())
        self.assertIn(self.DEFAULT, step_html(self.page(self.ali, IPHONE), "download"))
        self.assertEqual(self.client.post(reverse("api_guide_reset"), json.dumps({"device": "nope", "step": "x"}),
                                          content_type="application/json").status_code, 400)


class OverviewTests(Users):
    FA = "/static/vpn/guide/ios-ikev2/overview-fa.webp"

    def card(self, lang, user=None):
        html = pane(self.page(user or self.ali, IPHONE, lang=lang), "ios")
        return html[:html.index("su-other")]  # the recommended card: the IKEv2 app

    def test_persian_page_has_the_overview_under_the_header_and_no_step_pictures(self):
        card = self.card("fa")
        self.assertIn('data-test="overview"', card)
        self.assertIn('data-full="%s"' % self.FA, card)
        self.assertLess(card.index("</h2>"), card.index('data-test="overview"'))
        self.assertLess(card.index('data-test="overview"'), card.index('data-step-key="install"'))
        self.assertNotIn("data-carousel", card)  # no pictures per step
        self.assertIn('data-copy-text="123456"', card)  # the text steps with their copy buttons stay
        self.assertIn(self.FA, pane(self.page(None, IPHONE, lang="fa"), "ios"))  # /g too
        from PIL import Image

        with Image.open("vpn/static/vpn/guide/ios-ikev2/overview-fa.webp") as im:
            self.assertLessEqual(im.width, 1200)
            self.assertFalse(im.getexif())

    def test_english_page_has_no_overview_until_one_is_uploaded(self):
        self.assertNotIn('data-test="overview"', self.card("en"))
        r = self.client.post(reverse("api_guide"), {"device": "ios-brooog", "step": "overview-en", "file": io.BytesIO(png(400, 300))})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertIn('data-full="%s"' % r.json()["url"], self.card("en"))
        self.assertIn(self.FA, self.card("fa"))  # the Persian one is still the default
        # one picture per slot: a new upload replaces the previous one
        r2 = self.client.post(reverse("api_guide"), {"device": "ios-brooog", "step": "overview-en", "file": io.BytesIO(png(500, 300))})
        self.assertEqual(GuideImage.objects.filter(device="ios-brooog", step="overview-en").count(), 1)
        self.assertIn(r2.json()["url"], self.card("en"))
        self.assertNotIn(r.json()["url"], self.card("en"))

    def test_every_method_has_two_overview_slots_in_settings(self):
        payload = self.client.get(reverse("api_guide")).json()
        for m in payload["methods"]:
            keys = [o["key"] for o in m["overviews"]]
            self.assertEqual(keys, [] if m["key"] == "windows" else ["overview-fa", "overview-en"], m["key"])
        ios = next(m for m in payload["methods"] if m["key"] == "ios-brooog")
        self.assertEqual([d["url"] for d in ios["overviews"][0]["defaults"]], [self.FA])
        self.assertEqual(ios["overviews"][1]["defaults"], [])
        self.assertFalse(setup.slot_ok("windows", "overview-fa"))
        self.assertTrue(setup.slot_ok("android-strongswan", "overview-en"))


class ImportAssetsTests(Users):
    def make_source(self, root):
        (root / "APK s").mkdir(parents=True)
        (root / "APK s" / "strongSwan-2.7.0.apk").write_bytes(apk_bytes(**STRONGSWAN))
        (root / "APK s" / "IKEv2-2.7.8.apk").write_bytes(apk_bytes(**IKEV2))
        (root / "APK s" / "base.apk").write_bytes(apk_bytes(**STRONGSWAN))
        (root / "APK s" / "Other.xapk").write_bytes(bundle_bytes())
        (root / "APK s" / "Chrome.apk").write_bytes(apk_bytes(package="com.android.chrome"))
        for folder, n in (("IOS - IKEV2", 3), ("IOS-Profile download", 9), ("strongSwan-Android-Guide", 8)):
            (root / folder).mkdir()
            for i in range(1, n + 1):
                (root / folder / ("shot-%d.png" % i)).write_bytes(png(60 + i, 80))
        return root

    def run_cmd(self, *args):
        out = StringIO()
        call_command("import_assets", *args, stdout=out)
        return out.getvalue()

    def check_apks(self, out):
        self.assertIn("imported strongswan 2.7.0 (org.strongswan.android", out)
        self.assertIn("SKIPPED IKEv2-2.7.8.apk: the IKEv2 app is not hosted by the panel (Google Play only)", out)
        self.assertIn("SKIPPED base.apk: a piece of a split APK", out)
        self.assertIn("SKIPPED Other.xapk: a split APK bundle", out)
        self.assertIn("SKIPPED Chrome.apk: unknown app com.android.chrome", out)
        self.assertTrue(out.isascii())  # English terminal output
        self.assertEqual(dict(AppFile.objects.values_list("app", "version")), {"strongswan": "2.7.0"})
        self.assertFalse((self.tmp / "apk" / "ikev2.apk").exists())

    def test_folder(self):
        out = self.run_cmd(str(self.make_source(self.tmp / "assets")))
        self.check_apks(out)
        self.assertFalse(GuideImage.objects.exists())  # pictures only with --images

    def test_zip_with_a_hostile_member(self):
        src = self.make_source(self.tmp / "assets")
        archive = self.tmp / "guide-assets.zip"
        with zipfile.ZipFile(archive, "w") as z:
            for p in src.rglob("*"):
                if p.is_file():
                    z.write(p, "guide-assets/" + str(p.relative_to(src)))
            z.writestr("../../escape.txt", b"x")
        self.check_apks(self.run_cmd(str(archive)))
        self.assertFalse((self.tmp.parent / "escape.txt").exists())

    def test_dry_run_changes_nothing(self):
        out = self.run_cmd(str(self.make_source(self.tmp / "assets")), "--dry-run", "--images")
        self.assertIn("would import strongswan 2.7.0", out)
        self.assertIn("would add shot-1.png -> ios-brooog / install", out)
        self.assertIn("Dry run: nothing was changed.", out)
        self.assertFalse(AppFile.objects.exists())
        self.assertFalse(GuideImage.objects.exists())

    def test_images_go_to_their_steps_and_a_rerun_adds_no_copies(self):
        src = self.make_source(self.tmp / "assets")
        for _ in range(2):
            self.run_cmd(str(src), "--images")
        steps = list(GuideImage.objects.filter(device="ios-profile").order_by("step", "position").values_list("step", flat=True))
        self.assertEqual(sorted(steps), sorted(["download", "download"] + ["install"] * 6 + ["enable"]))
        self.assertEqual(list(GuideImage.objects.filter(device="ios-brooog").values_list("step", flat=True).order_by("step")),
                         ["add", "fill", "install"])  # 3 shots in this fake folder: the 4th step (connect) gets none
        self.assertFalse(GuideImage.objects.filter(device="android-strongswan", step="install").exists())  # shot 1 is not used
        self.assertEqual(GuideImage.objects.filter(device="android-strongswan", step="cert").count(), 5)
        self.assertEqual(len(list((self.tmp / "guide").iterdir())), GuideImage.objects.count())

    def test_missing_source(self):
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            self.run_cmd(str(self.tmp / "nope.zip"))


class AppFileMigrationTests(TransactionTestCase):
    def test_the_old_strongswan_upload_is_kept(self):
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        with override_settings(APK_DIR=tmp):
            (tmp / "strongswan.apk").write_bytes(apk_bytes(**STRONGSWAN))
            executor = MigrationExecutor(connection)
            executor.migrate([("vpn", "0011_passwordless_p12")])
            old = executor.loader.project_state([("vpn", "0011_passwordless_p12")]).apps.get_model("vpn", "PanelSettings")
            old.objects.create(pk=1, apk_sha256="ab" * 32, apk_version="2.5.6", apk_size=1234)
            executor = MigrationExecutor(connection)
            executor.loader.build_graph()
            executor.migrate(executor.loader.graph.leaf_nodes())
            row = AppFile.objects.get(app="strongswan")
            self.assertEqual((row.package, row.version, row.sha256, row.size), ("org.strongswan.android", "2.5.6", "ab" * 32, 1234))


class DropIkev2ApkMigrationTests(TransactionTestCase):
    def test_the_ikev2_app_details_are_forgotten_and_strongswan_kept(self):
        executor = MigrationExecutor(connection)
        executor.migrate([("vpn", "0013_profile_one_download_step")])
        old = executor.loader.project_state([("vpn", "0013_profile_one_download_step")]).apps.get_model("vpn", "AppFile")
        old.objects.create(app="ikev2", package="app.brooog.strongikev2", sha256="aa" * 32, size=1)
        old.objects.create(app="strongswan", package="org.strongswan.android", sha256="bb" * 32, size=2)
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
        self.assertEqual(list(AppFile.objects.values_list("app", flat=True)), ["strongswan"])
