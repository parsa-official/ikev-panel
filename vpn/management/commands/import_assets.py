"""Import the Android app files (and optionally the guide pictures) from the admin's guide-assets zip or folder.

    sudo ikevpanel-manage --as-root import_assets /root/guide-assets.zip
    sudo ikevpanel-manage --as-root import_assets /root/guide-assets.zip --images

APKs are recognised by the package name in their manifest (org.strongswan.android -> strongswan) and checked like an
upload in Settings. The IKEv2 app is not hosted (Google Play only): its APK is skipped. Split APKs (.apks / .xapk / a lone base.apk) are
never imported: a piece of a split app does not install on other phones. When run as root, the files are handed to
the owner of PANEL_DATA_DIR/apk (and /guide), so the web app can replace or delete them later. Output is English.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Max

from vpn import apk, axml, guide_assets, guideimg
from vpn.models import GuideImage

MAX_ZIP_BYTES = 1024 * 1024 * 1024
NOT_HOSTED = ("app.brooog.strongikev2", "com.brooog.vpn")  # the IKEv2 app: customers get it from Google Play  # what an extracted guide-assets zip may add up to


def _safe_extract(archive, target):
    """Extract a zip without letting a member escape the target folder (absolute paths, "..", links)."""
    total = 0
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if not parts or ".." in parts or name.startswith("/") or (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue
            total += info.file_size
            if total > MAX_ZIP_BYTES:
                raise CommandError("the zip is larger than 1 GB when extracted")
            dest = target.joinpath(*parts)
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)


def _app_for(package):
    return next((app for app, meta in apk.APPS.items() if package in meta["packages"]), None)


class Command(BaseCommand):
    help = "Import the Android app files (and with --images the guide pictures) from a guide-assets zip or folder."

    def add_arguments(self, parser):
        parser.add_argument("source", help="guide-assets.zip or the extracted guide-assets folder")
        parser.add_argument("--images", action="store_true",
                            help="also import the screenshots as the admin's own pictures (replacing the admin's pictures of those steps)")
        parser.add_argument("--dry-run", action="store_true", help="check and report only, change nothing")

    def handle(self, source, images=False, dry_run=False, **options):
        src = Path(source)
        if not src.exists():
            raise CommandError("not found: %s" % src)
        work = None
        try:
            if src.is_file():
                if not zipfile.is_zipfile(src):
                    raise CommandError("%s is not a zip file" % src)
                work = Path(tempfile.mkdtemp(prefix="ikevpanel-assets-"))
                os.chmod(str(work), 0o700)
                _safe_extract(src, work)
                root = work
            else:
                root = src
            imported = self.apks(root, dry_run)
            if images:
                self.images(root, dry_run)
        finally:
            if work is not None:
                shutil.rmtree(str(work), ignore_errors=True)
        if dry_run:
            self.stdout.write("Dry run: nothing was changed.")
        elif not imported:
            self.stdout.write("No app file was imported.")

    # ------------------------------------------------------------ APKs
    def apks(self, root, dry_run):
        found = {}  # app -> (version_code, path, info)
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            name = path.name
            low = name.lower()
            if low.endswith((".apks", ".xapk", ".apkm")):
                self.stdout.write(self.style.WARNING(
                    "SKIPPED %s: a split APK bundle. It cannot be served as one file; export a universal APK instead." % name))
                continue
            if not low.endswith(".apk"):
                continue
            if apk.is_split_name(name):
                self.stdout.write(self.style.WARNING(
                    "SKIPPED %s: a piece of a split APK. A lone base.apk does not install on other phones; "
                    "get the app's universal APK instead." % name))
                continue
            try:
                info = axml.read_apk(path)
            except axml.ManifestError as exc:
                self.stdout.write(self.style.WARNING("SKIPPED %s: not an Android app file (%s)" % (name, exc)))
                continue
            if info["split"]:
                self.stdout.write(self.style.WARNING(
                    "SKIPPED %s: a split APK (%s). It does not install on its own; get the universal APK." % (name, info["split"])))
                continue
            app = _app_for(info["package"])
            if info["package"] in NOT_HOSTED:
                self.stdout.write("SKIPPED %s: the IKEv2 app is not hosted by the panel (Google Play only)" % name)
                continue
            if app is None:
                self.stdout.write(self.style.WARNING("SKIPPED %s: unknown app %s" % (name, info["package"] or "?")))
                continue
            code = info["version_code"] or 0
            if app in found and found[app][0] >= code:
                self.stdout.write("SKIPPED %s: an equal or newer %s file is also in the source" % (name, app))
                continue
            found[app] = (code, path, info)
        done = 0
        for app, (_code, path, info) in sorted(found.items()):
            size_mb = path.stat().st_size / (1024 * 1024)
            label = "%s %s (%s, %.1f MB)" % (app, info["version_name"] or "?", info["package"], size_mb)
            if dry_run:
                try:
                    apk.inspect(app, path)
                    if path.stat().st_size > apk.MAX_BYTES:
                        raise apk.ApkError("larger than %d MB" % apk.max_mb())
                    self.stdout.write("would import %s from %s" % (label, path.name))
                except apk.ApkError as exc:
                    self.stdout.write(self.style.ERROR("REFUSED %s: %s" % (path.name, exc)))
                continue
            try:
                row = apk.save_path(app, path)
            except apk.ApkError as exc:
                self.stdout.write(self.style.ERROR("REFUSED %s: %s" % (path.name, exc)))
                continue
            done += 1
            self.stdout.write(self.style.SUCCESS("imported %s -> /apk/%s.apk" % (label, app)))
            self.stdout.write("  SHA-256 %s" % row.sha256)
        return done

    # ------------------------------------------------------------ guide pictures (optional)
    def images(self, root, dry_run):
        folders = [p for p in sorted(root.rglob("*")) if p.is_dir() and guide_assets.method_of(p.name)]
        if not folders:
            self.stdout.write("No guide picture folder found.")
            return
        for folder in folders:
            method, _static = guide_assets.method_of(folder.name)
            files = guide_assets.image_files(folder)
            plan = [(guide_assets.step_for(method, i), f) for i, f in enumerate(files)]
            plan = [(step, f) for step, f in plan if step is not None]  # screenshots the layout leaves out
            if dry_run:
                for step, f in plan:
                    self.stdout.write("would add %s -> %s / %s" % (f.name, method, step))
                continue
            for step in {s for s, _f in plan}:  # replace the admin's own pictures of these steps, so a re-run adds no copies
                for old in GuideImage.objects.filter(device=method, step=step):
                    guideimg.remove(old.file)
                    old.delete()
            for step, f in plan:
                try:
                    data = f.read_bytes()
                    if len(data) > guideimg.MAX_BYTES:
                        raise guideimg.ImageError("larger than %d MB" % (guideimg.MAX_BYTES // (1024 * 1024)))
                    name, width, height = guideimg.save(data)
                except (guideimg.ImageError, OSError) as exc:
                    self.stdout.write(self.style.ERROR("REFUSED %s: %s" % (f.name, exc)))
                    continue
                self._hand_over(settings.GUIDE_DIR / name)
                last = GuideImage.objects.filter(device=method, step=step).aggregate(m=Max("position"))["m"] or 0
                GuideImage.objects.create(device=method, step=step, file=name, width=width, height=height, position=last + 1)
                self.stdout.write("added %s -> %s / %s" % (f.name, method, step))
            if method in ("ios-brooog", "android-brooog"):
                self.stdout.write(self.style.WARNING(
                    "note: these IKEv2-app screenshots are imported as they are; the panel's default pictures have the app maker's "
                    "name blurred. Use Settings -> Setup guide -> Reset to default to go back to them."))

    @staticmethod
    def _hand_over(path):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            st = os.stat(str(path.parent))
            os.chown(str(path), st.st_uid, st.st_gid)
