"""The admin app (Vue, built into vpn/static/vpn/app/ on the developer's computer and committed).

One HTML shell for every admin route: it loads the built files listed in Vite's manifest, sets the CSRF cookie and
tells the app where it lives (window.__PANEL__). The server never needs Node.
"""
from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import get_language, get_language_bidi, gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie

APP_DIR = Path(__file__).resolve().parent / "static" / "vpn" / "app"
MANIFEST = APP_DIR / "manifest.json"
ENTRY = "src/main.js"
_cache = {"mtime": None, "data": None}


def load_manifest():
    try:
        mtime = MANIFEST.stat().st_mtime
    except OSError:
        return None
    if _cache["mtime"] != mtime:
        try:
            _cache.update({"mtime": mtime, "data": json.loads(MANIFEST.read_text("utf-8"))})
        except (OSError, ValueError):
            return None
    return _cache["data"]


def app_url(name):
    """URL of a built file. Vite already put a content hash in its name, so it is served as is."""
    base = settings.STATIC_URL if settings.STATIC_URL.startswith("/") else "/" + settings.STATIC_URL
    return base.rstrip("/") + "/vpn/app/" + name


def assets():
    """(entry js, css files, preloaded chunks) of the built app, or None when it is not built."""
    manifest = load_manifest()
    if not manifest or ENTRY not in manifest:
        return None
    entry = manifest[ENTRY]
    css, preload, seen = list(entry.get("css", [])), [], set()

    def walk(key):
        for imp in manifest.get(key, {}).get("imports", []):
            if imp in seen:
                continue
            seen.add(imp)
            chunk = manifest[imp]
            preload.append(chunk["file"])
            css.extend(c for c in chunk.get("css", []) if c not in css)
            walk(imp)

    walk(ENTRY)
    return {"js": app_url(entry["file"]), "css": [app_url(c) for c in css], "preload": [app_url(p) for p in preload]}


def base_path():
    return reverse("spa", kwargs={"path": ""})


@never_cache
@ensure_csrf_cookie
def shell(request, path=""):
    files = assets()
    lang = get_language() or "en"
    panel = {"basePath": base_path(), "language": lang, "version": settings.PANEL_VERSION, "staticUrl": app_url(""),
             "legacyPath": reverse("dashboard")}
    ctx = {"files": files, "panel_json": json.dumps(panel), "lang": lang, "dir": "rtl" if get_language_bidi() else "ltr",
           "title": _("IKEv2 Panel")}
    response = render(request, "vpn/spa.html", ctx, status=200 if files else 503)
    response["Referrer-Policy"] = "same-origin"
    return response


def service_worker(request):
    """The app's service worker (built by vite-plugin-pwa), served from the admin root so it can control the app's pages."""
    path = APP_DIR / "sw.js"
    try:
        body = path.read_text("utf-8")
    except OSError:
        raise Http404
    resp = HttpResponse(body, content_type="text/javascript; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["Service-Worker-Allowed"] = base_path()
    return resp


def workbox_file(request, name):
    """workbox-*.js next to sw.js (same reason as above)."""
    if not (name.startswith("workbox-") and name.endswith(".js") and "/" not in name):
        raise Http404
    path = APP_DIR / name
    if not path.is_file():
        raise Http404
    resp = HttpResponse(path.read_bytes(), content_type="text/javascript; charset=utf-8")
    resp["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


def manifest(request):
    from django.utils.translation import get_language as gl

    data = {
        "name": _("IKEv2 Panel"), "short_name": _("VPN Panel"), "lang": gl() or "en", "dir": "rtl" if get_language_bidi() else "ltr",
        "start_url": base_path(), "scope": base_path(), "display": "standalone",
        "background_color": "#0f766e", "theme_color": "#0f766e",
        "icons": [
            {"src": static("vpn/icons/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("vpn/icons/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": static("vpn/icons/maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    resp = HttpResponse(json.dumps(data, ensure_ascii=False), content_type="application/manifest+json; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    return resp
