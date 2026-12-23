"""The strongSwan app file (APK) the admin uploads in Settings → «Android app file», served at /apk/strongswan.apk so
customers without Google Play can install it. Checked to be an Android package (a zip with AndroidManifest.xml), at
most 40 MB, stored as PANEL_DATA_DIR/apk/strongswan.apk with its SHA-256. Written by the web app itself: nothing here
runs a command or touches a root file."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import zipfile

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext as _

MAX_BYTES = 40 * 1024 * 1024
FILE_NAME = "strongswan.apk"
CONTENT_TYPE = "application/vnd.android.package-archive"
SOURCE_URL = "https://github.com/strongswan/strongswan"
_VERSION_IN_NAME = re.compile(r"(\d+(?:\.\d+){1,3})")
_VERSION_OK = re.compile(r"\A[0-9A-Za-z][0-9A-Za-z._+-]{0,39}\Z")


class ApkError(ValueError):
    """The upload is not acceptable; the message is translated."""


def path():
    return settings.APK_DIR / FILE_NAME


def version_from_name(name):
    """"strongSwan-2.5.6.apk" -> "2.5.6" ("" when the name has no version)."""
    m = _VERSION_IN_NAME.search(os.path.basename(name or ""))
    return m.group(1) if m else ""


def clean_version(value):
    value = str(value or "").strip()
    if value and not _VERSION_OK.match(value):
        raise ApkError(_("The version may only have letters, digits and . _ + - (up to 40 characters)."))
    return value


def _check_package(file_path):
    try:
        with zipfile.ZipFile(file_path) as z:
            names = set(z.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        raise ApkError(_("This is not an Android app file (APK)."))
    if "AndroidManifest.xml" not in names:
        raise ApkError(_("This is not an Android app file (APK)."))


def save(upload, version=""):
    """Store an uploaded file (a Django UploadedFile). Returns (sha256, size). Raises ApkError; on any error the
    previous file stays as it was."""
    if upload.size > MAX_BYTES:
        raise ApkError(_("The file is larger than 40 MB."))
    if not upload.size:
        raise ApkError(_("The file is empty."))
    settings.APK_DIR.mkdir(parents=True, exist_ok=True)
    tmp = settings.APK_DIR / ("upload-%s.tmp" % secrets.token_hex(6))
    digest = hashlib.sha256()
    size = 0
    try:
        with open(tmp, "wb") as out:
            for chunk in upload.chunks():
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ApkError(_("The file is larger than 40 MB."))
                digest.update(chunk)
                out.write(chunk)
        _check_package(tmp)
        os.chmod(tmp, 0o640)
        os.replace(tmp, path())
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return digest.hexdigest(), size


def record(conf, sha256, size, version):
    conf.apk_sha256, conf.apk_size, conf.apk_version, conf.apk_uploaded_at = sha256, size, version, timezone.now()
    conf.save(update_fields=["apk_sha256", "apk_size", "apk_version", "apk_uploaded_at"])


def remove(conf):
    try:
        path().unlink()
    except OSError:
        pass
    conf.apk_sha256, conf.apk_size, conf.apk_version, conf.apk_uploaded_at = "", 0, "", None
    conf.save(update_fields=["apk_sha256", "apk_size", "apk_version", "apk_uploaded_at"])


def info(conf=None):
    """{"version", "sha256", "size", "uploaded_at"} of the uploaded APK, or None when there is none."""
    from . import prefs

    conf = conf or prefs.panel_settings()
    if not conf.apk_sha256:
        return None
    try:
        if not path().is_file():
            return None
    except OSError:
        return None
    return {"version": conf.apk_version, "sha256": conf.apk_sha256, "size": conf.apk_size, "uploaded_at": conf.apk_uploaded_at}
