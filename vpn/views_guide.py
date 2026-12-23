"""Public pages and files that belong to no account (no token, no secret): the server's CA under short paths
(/ca, /ca.mobileconfig, /ca.cer), the setup page without account data (/g), its pictures and the strongSwan APK
(/apk/strongswan.apk, /apk/ikev2.apk). Rate limited and noindex like the customer pages. The setup page of one account (/i/<token>) is
in views_public and uses render_setup() from here."""
from __future__ import annotations

import re

from django.conf import settings
from django.http import FileResponse, Http404
from django.shortcuts import render
from django.utils.translation import get_language, gettext as _
from django.views.decorators.cache import never_cache

from .models import ServerInfo
from .views import send_file
from .views_public import _blocked, _private, _throttled, _too_many

CA_ROUTES = {  # short public path -> (file the worker copied, content type, download name)
    "ca": ("ca.pem", "application/x-x509-ca-cert", "ca.pem"),
    "ca.mobileconfig": ("ca.mobileconfig", "application/x-apple-aspen-config", "ca.mobileconfig"),
    "ca.cer": ("ca.cer", "application/pkix-cert", "ca.cer"),
}
CA_URL_NAMES = {"ca": "public_ca", "ca.mobileconfig": "public_ca_mobileconfig", "ca.cer": "public_ca_cer"}
IMAGE_NAME = re.compile(r"\A[0-9a-f]{24}\.jpg\Z")


def _limited(request):
    return _blocked(request) or _throttled(request)


@never_cache
def public_ca(request, name):
    if _limited(request):
        return _too_many()
    if name not in CA_ROUTES or not ServerInfo.get().own_ca:  # with a Let's Encrypt certificate nothing has to be installed
        raise Http404
    filename, content_type, download = CA_ROUTES[name]
    path = settings.CLIENT_FILES_DIR / filename
    response = send_file(settings.CLIENT_FILES_DIR, path, content_type)
    response["Content-Disposition"] = 'attachment; filename="%s"' % download
    return _private(response)


def device_from_agent(request):
    """The setup tab that probably fits the visitor's device ("" = unknown): iphone / android / windows."""
    agent = request.META.get("HTTP_USER_AGENT", "")
    if re.search(r"iPhone|iPad|iPod|Macintosh", agent):
        return "iphone"
    if "Android" in agent:
        return "android"
    if "Windows" in agent:
        return "windows"
    return ""


OLD_DEVICE_PARAM = {"iphone": "ios", "ios": "ios", "android": "android", "windows": "windows"}


def render_setup(request, user=None):
    """/i/<token> (user given) and /g (no account data): the same page."""
    from . import setup

    lang = get_language() or "en"
    data = setup.build(request, user, lang)
    forced = OLD_DEVICE_PARAM.get(request.GET.get("d", ""), "")
    shown = forced or data["detected"]
    path = request.path
    response = render(request, "vpn/setup.html", dict(data, **{
        "u": user, "shown": shown, "forced": bool(forced), "lang_next": path + ("?d=%s" % forced if forced else ""),
        "tabs": [("ios", _("iPhone / iPad"), "apple"), ("android", _("Android"), "android"), ("windows", _("Computer"), "windows")],
        "brand_note": _("Menu names differ a little between phone brands (Samsung, Xiaomi, Huawei...): look for the same words."),
    }))
    return _private(response)


@never_cache
def guide_page(request):
    if _limited(request):
        return _too_many()
    return render_setup(request)


@never_cache
def public_apk(request, app):
    """An Android app file the admin uploaded or imported (Settings → Android app files): strongswan or ikev2."""
    from . import apk

    if _limited(request):
        return _too_many()
    found = apk.info(app) if app in apk.APPS else None
    if found is None:
        raise Http404
    try:
        handle = open(apk.path(app), "rb")
    except OSError:
        raise Http404
    name = "%s-%s.apk" % (app, found["version"]) if found["version"] else "%s.apk" % app
    response = FileResponse(handle, content_type=apk.CONTENT_TYPE, as_attachment=True, filename=name)
    return _private(response)


def guide_image(request, name):
    """A guide picture. The name is random and never reused, so it may be cached for a year."""
    if not IMAGE_NAME.match(name):
        raise Http404
    path = settings.GUIDE_DIR / name
    try:
        handle = open(path, "rb")
    except OSError:
        raise Http404
    response = FileResponse(handle, content_type="image/jpeg")
    response["Cache-Control"] = "public, max-age=31536000, immutable"
    response["X-Robots-Tag"] = "noindex"
    return response
