"""The Android app files (APKs) customers can download directly from the setup page when Google Play is not an option:

    strongswan  /apk/strongswan.apk   package org.strongswan.android (GPL, source on GitHub)
    ikev2       /apk/ikev2.apk        the IKEv2 app (app.brooog.strongikev2 / com.brooog.vpn)

Uploaded in Settings → «Android app files» (by the web app) or imported with `manage.py import_assets` (as root, the
files are then handed to the owner of PANEL_DATA_DIR/apk). Every file is checked: a real APK (zip with a binary
AndroidManifest.xml), not a split APK, the right package name, at most MAX_BYTES. Stored as
PANEL_DATA_DIR/apk/<app>.apk (mode 640) with package, version and SHA-256 in AppFile. Nothing here runs a command.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import zipfile

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext as _

from . import axml

MAX_BYTES = 120 * 1024 * 1024
CONTENT_TYPE = "application/vnd.android.package-archive"
SOURCE_URL = "https://github.com/strongswan/strongswan"
APPS = {
    "strongswan": {"packages": ("org.strongswan.android",), "label": "strongSwan", "source": SOURCE_URL},
    "ikev2": {"packages": ("app.brooog.strongikev2", "com.brooog.vpn"), "label": "IKEv2 app", "source": ""},
}
_VERSION_OK = re.compile(r"\A[0-9A-Za-z][0-9A-Za-z._+-]{0,39}\Z")
_CHUNK = 1024 * 1024


class ApkError(ValueError):
    """The file is not acceptable; the message is translated."""


def max_mb():
    return MAX_BYTES // (1024 * 1024)


def path(app):
    if app not in APPS:
        raise ApkError(_("Unknown app."))
    return settings.APK_DIR / ("%s.apk" % app)


def clean_version(value):
    value = str(value or "").strip()
    if value and not _VERSION_OK.match(value):
        raise ApkError(_("The version may only have letters, digits and . _ + - (up to 40 characters)."))
    return value


def _manifest_version(value):
    """The manifest's versionName, made safe for display ("2.7.0"; odd characters dropped)."""
    value = re.sub(r"[^0-9A-Za-z._+-]", "", str(value or ""))[:40].lstrip("._+-")
    return value if _VERSION_OK.match(value or "-") else ""


def is_split_name(name):
    """A file that is (or holds) a split APK: a lone base.apk / split_*.apk, or an .apks / .xapk bundle."""
    base = os.path.basename(name or "").lower()
    return base.endswith((".apks", ".xapk", ".apkm")) or base == "base.apk" or base.startswith(("split_", "split-config"))


def inspect(app, file_path):
    """Check an APK file for this app. Returns {"package", "version_name", "version_code"}. Raises ApkError."""
    if app not in APPS:
        raise ApkError(_("Unknown app."))
    try:
        with zipfile.ZipFile(file_path) as z:
            names = set(z.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        raise ApkError(_("This is not an Android app file (APK)."))
    if "AndroidManifest.xml" not in names:
        if any(n.lower().endswith(".apk") for n in names):
            raise ApkError(_("This is a split APK bundle (.apks / .xapk), not one installable APK. Upload a universal APK."))
        raise ApkError(_("This is not an Android app file (APK)."))
    try:
        info = axml.read_apk(file_path)
    except axml.ManifestError:
        raise ApkError(_("This is not an Android app file (APK)."))
    if info["split"]:
        raise ApkError(_("This is a split APK: it does not install on its own. Upload a universal APK."))
    allowed = APPS[app]["packages"]
    if info["package"] not in allowed:
        raise ApkError(_("This is the app %(found)s, not %(app)s (expected %(expected)s).") % {
            "found": info["package"] or "?", "app": APPS[app]["label"], "expected": " / ".join(allowed)})
    return info


def _hand_over(target):
    """When run as root (import_assets), give the file the owner and group of its folder, so the web app can manage it."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        st = os.stat(str(target.parent))
        os.chown(str(target), st.st_uid, st.st_gid)


def _ensure_dir():
    folder = settings.APK_DIR
    if not folder.exists():
        folder.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            st = os.stat(str(folder.parent))
            os.chown(str(folder), st.st_uid, st.st_gid)
            os.chmod(str(folder), 0o2750)


def save(app, chunks, size_hint=None, version=""):
    """Store an APK for `app` from an iterable of byte chunks. On any error the previous file stays as it was.
    Returns the AppFile row."""
    from .models import AppFile

    if app not in APPS:
        raise ApkError(_("Unknown app."))
    if size_hint is not None and size_hint > MAX_BYTES:
        raise ApkError(_("The file is larger than %(n)d MB.") % {"n": max_mb()})
    version = clean_version(version)
    _ensure_dir()
    tmp = settings.APK_DIR / ("upload-%s.tmp" % secrets.token_hex(6))
    digest = hashlib.sha256()
    size = 0
    try:
        with open(tmp, "wb") as out:
            for chunk in chunks:
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ApkError(_("The file is larger than %(n)d MB.") % {"n": max_mb()})
                digest.update(chunk)
                out.write(chunk)
        if not size:
            raise ApkError(_("The file is empty."))
        info = inspect(app, tmp)
        os.chmod(tmp, 0o640)
        _hand_over(tmp)
        os.replace(tmp, path(app))
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    row, _created = AppFile.objects.update_or_create(app=app, defaults={
        "package": info["package"], "version": version or _manifest_version(info["version_name"]),
        "version_code": info["version_code"], "sha256": digest.hexdigest(), "size": size, "uploaded_at": timezone.now()})
    return row


def save_upload(app, upload, version=""):
    """save() for a Django UploadedFile."""
    return save(app, upload.chunks(), size_hint=upload.size, version=version)


def save_path(app, file_path, version=""):
    """save() for a file on disk (import_assets)."""
    def chunks():
        with open(file_path, "rb") as f:
            while True:
                block = f.read(_CHUNK)
                if not block:
                    return
                yield block
    return save(app, chunks(), size_hint=os.path.getsize(file_path), version=version)


def set_version(app, version):
    from .models import AppFile

    row = AppFile.objects.filter(app=app).first()
    if row is None:
        raise ApkError(_("Upload the app file first."))
    row.version = clean_version(version)
    row.save(update_fields=["version"])
    return row


def remove(app):
    from .models import AppFile

    try:
        path(app).unlink()
    except OSError:
        pass
    AppFile.objects.filter(app=app).delete()


def info(app):
    """{"app", "package", "version", "sha256", "size", "uploaded_at", "url"} of an uploaded APK, or None."""
    from django.urls import reverse

    from .models import AppFile

    row = AppFile.objects.filter(app=app).first()
    if row is None:
        return None
    try:
        if not path(app).is_file():
            return None
    except OSError:
        return None
    return {"app": app, "package": row.package, "version": row.version, "version_code": row.version_code,
            "sha256": row.sha256, "size": row.size, "uploaded_at": row.uploaded_at,
            "url": reverse("public_apk", args=[app])}


def all_info():
    return {app: info(app) for app in APPS}
