"""Public pages and files that belong to no account (no token, no secret): the server's CA under short paths
(/ca, /ca.mobileconfig, /ca.cer) and the setup guide with pictures (/g). Rate limited and noindex like the customer pages."""
from __future__ import annotations

import re

from django.conf import settings
from django.http import FileResponse, Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import get_language, gettext as _
from django.views.decorators.cache import never_cache

from . import delivery
from .models import GuideImage, ServerInfo
from .views import send_file
from .views_public import _blocked, _private, _throttled, _too_many

CA_ROUTES = {  # short public path -> (file the worker copied, content type, download name)
    "ca": ("ca.pem", "application/x-x509-ca-cert", "ca.pem"),
    "ca.mobileconfig": ("ca.mobileconfig", "application/x-apple-aspen-config", "ca.mobileconfig"),
    "ca.cer": ("ca.cer", "application/pkix-cert", "ca.cer"),
}
CA_URL_NAMES = {"ca": "public_ca", "ca.mobileconfig": "public_ca_mobileconfig", "ca.cer": "public_ca_cer"}
DEVICES = ("iphone", "android", "windows")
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
    """The guide tab that probably fits the visitor's device ("" = unknown)."""
    agent = request.META.get("HTTP_USER_AGENT", "")
    if re.search(r"iPhone|iPad|iPod|Macintosh", agent):
        return "iphone"
    if "Android" in agent:
        return "android"
    if "Windows" in agent:
        return "windows"
    return ""


def guide_slides(device_key, lang):
    rows = GuideImage.objects.filter(device=device_key).order_by("position", "id")
    return [{"src": reverse("guide_image", args=[r.file]), "w": r.width, "h": r.height,
             "caption": (r.caption_fa if lang == "fa" else r.caption_en) or (r.caption_en or r.caption_fa)} for r in rows]


@never_cache
def guide_page(request):
    if _limited(request):
        return _too_many()
    info = ServerInfo.get()
    server = info.address
    have = delivery.existing_client_files() if info.own_ca else set()
    lang = get_language() or "en"
    ca_links = {name: reverse(CA_URL_NAMES[name]) for name in CA_ROUTES if CA_ROUTES[name][0] in have}
    wanted = request.GET.get("d", "")
    active = wanted if wanted in DEVICES else (device_from_agent(request) or "iphone")
    app_slides = guide_slides(GuideImage.Device.IPHONE_APP, lang)
    tabs = [
        {"key": "iphone", "title": _("iPhone / iPad"), "icon": "📱", "subtabs": [
            {"key": "app", "title": _("With the Brooog VPN app"), "slides": app_slides, "text": []},
            {"key": "builtin", "title": _("Built-in VPN (no app)"), "slides": guide_slides(GuideImage.Device.IPHONE_BUILTIN, lang),
             "text": delivery._apple_steps(server, "ca.mobileconfig" if "ca.mobileconfig" in ca_links else "")},
        ] if app_slides else [
            {"key": "builtin", "title": "", "slides": guide_slides(GuideImage.Device.IPHONE_BUILTIN, lang),
             "text": delivery._apple_steps(server, "ca.mobileconfig" if "ca.mobileconfig" in ca_links else "")},
        ], "files": [("ca.mobileconfig", ca_links["ca.mobileconfig"])] if "ca.mobileconfig" in ca_links else []},
        {"key": "android", "title": _("Android"), "icon": "🤖", "subtabs": [
            {"key": "main", "title": "", "slides": guide_slides(GuideImage.Device.ANDROID, lang),
             "text": delivery._android_eap_steps(server, "ca.pem" if "ca" in ca_links else "")
             + [{"title": _("With an Android file (.p12)"), "items": delivery._android_p12_steps(server, "NAME.p12")[0]["items"]}]},
        ], "files": [("ca.pem", ca_links["ca"])] if "ca" in ca_links else []},
        {"key": "windows", "title": _("Windows"), "icon": "💻", "subtabs": [
            {"key": "main", "title": "", "slides": guide_slides(GuideImage.Device.WINDOWS, lang),
             "text": delivery._windows_steps(server, "ca.cer" if "ca.cer" in ca_links else "", False)},
        ], "files": [("ca.cer", ca_links["ca.cer"])] if "ca.cer" in ca_links else []},
    ]
    response = render(request, "vpn/guide.html", {
        "tabs": tabs, "active": active, "server": server,
        "lang_next": reverse("guide") + ("?d=%s" % active),
        "brand_note": _("Menu names differ a little between phone brands (Samsung, Xiaomi, Huawei...): look for the same words."),
    })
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
