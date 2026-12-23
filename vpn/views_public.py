"""Pages that need no login: the customer's own status page (by secret link) and the PWA files."""
import json

from django.conf import settings
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import get_language, get_language_bidi, gettext as _
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import delivery, prefs, profiles
from .models import VPNUser
from .views import SAFE_USERNAME, send_file, p12_response  # noqa: F401  (shared download helpers)

S = VPNUser.Status

# Per visitor address: many requests are fine for a customer, guessing links is not.
LIMIT_ALL = (90, 60)  # requests, seconds
LIMIT_MISS = (12, 300)  # wrong links, seconds


def _client_ip(request):
    return request.META.get("REMOTE_ADDR", "unknown")  # never X-Forwarded-For: anybody can send that


def _hit(key, limit, window):
    """Count one event; True while still within the limit."""
    cache.add(key, 0, window)
    try:
        return cache.incr(key) <= limit
    except ValueError:  # expired between add and incr
        cache.set(key, 1, window)
        return True


def _throttled(request, miss=False):
    ip = _client_ip(request)
    if not _hit("cust-all-%s" % ip, *LIMIT_ALL):
        return True
    if miss and not _hit("cust-miss-%s" % ip, *LIMIT_MISS):
        return True
    return False


def _blocked(request):
    ip = _client_ip(request)
    return (cache.get("cust-miss-%s" % ip, 0) >= LIMIT_MISS[0]) or (cache.get("cust-all-%s" % ip, 0) >= LIMIT_ALL[0])


def _find(request, token):
    if _blocked(request):
        raise _TooMany()
    # 10-character tokens since v2.1; the 43-character ones made before keep working
    user = VPNUser.objects.filter(token=token).exclude(status=S.DELETING).first() if 10 <= len(token) <= 64 else None
    if user is None:
        _throttled(request, miss=True)
        raise Http404
    _throttled(request)
    return user


class _TooMany(Exception):
    pass


def _too_many():
    resp = HttpResponse("Too many requests. Try again in a few minutes.", status=429, content_type="text/plain; charset=utf-8")
    resp["Retry-After"] = "300"
    return resp


def _private(response):
    response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response["Cache-Control"] = "no-store"
    # not "no-referrer": with that, browsers send "Origin: null" on the page's own forms (the EN / فا switch) and CSRF refuses them.
    # "same-origin" still never tells another site which secret link the customer came from.
    response["Referrer-Policy"] = "same-origin"
    return response


@never_cache
def customer_page(request, token):
    try:
        user = _find(request, token)
    except _TooMany:
        return _too_many()
    from django.urls import reverse
    from django.utils.translation import get_language

    from .views_guide import device_from_agent

    device = device_from_agent(request) or ("android" if user.has_cert and not user.has_eap else "")
    guide = reverse("setup", args=[user.token]) + "?lang=" + (get_language() or "en") + ("&d=" + device if device else "")
    return _private(render(request, "vpn/customer.html", {"u": user, "d": delivery.build(user, request, public=True), "guide_link": guide}))


@never_cache
def setup_page(request, token):
    """/i/<token>: the setup page of one account (the "📲 Setup" link of the message)."""
    from .views_guide import render_setup

    try:
        user = _find(request, token)
    except _TooMany:
        return _too_many()
    return render_setup(request, user)


@never_cache
def customer_file(request, token, filename):
    try:
        user = _find(request, token)
    except _TooMany:
        return _too_many()
    if filename.endswith(".p12"):
        return _private(p12_response(user, filename))
    if filename not in delivery.PUBLIC_FILES:
        raise Http404
    from .views import CLIENT_FILES

    return _private(send_file(settings.CLIENT_FILES_DIR, settings.CLIENT_FILES_DIR / filename, CLIENT_FILES[filename]))


def _attachment(data, filename, content_type):
    resp = HttpResponse(data, content_type=content_type)
    resp["Content-Disposition"] = 'attachment; filename="%s"' % filename
    resp["Content-Length"] = str(len(data))
    return resp


def profile_response(user, filename, conf=None):
    """NAME.mobileconfig / NAME.sswan of this user, built now. Http404 when it does not apply or is not ready."""
    try:
        if filename == "%s.mobileconfig" % user.username:
            conf = conf or prefs.panel_settings()
            return _attachment(profiles.mobileconfig(user, include_password=conf.profile_password), filename,
                               "application/x-apple-aspen-config")
        if filename == "%s.sswan" % user.username:
            return _attachment(profiles.sswan(user), filename, "application/vnd.strongswan.profile")
    except profiles.ProfileUnavailable:
        raise Http404
    raise Http404


@never_cache
def customer_download(request, token, filename):
    """One-tap links from the short message: ca.pem, NAME.p12, NAME.mobileconfig, NAME.sswan (same checks as the page)."""
    try:
        user = _find(request, token)
    except _TooMany:
        return _too_many()
    if user.status == S.DELETING:
        raise Http404
    if filename == "ca.pem":
        from .models import ServerInfo

        if not ServerInfo.get().own_ca:
            raise Http404
        path = settings.CLIENT_FILES_DIR / "ca.pem"
        if not path.is_file():
            raise Http404
        return _private(send_file(settings.CLIENT_FILES_DIR, path, "application/x-x509-ca-cert"))
    if filename.endswith(".p12"):
        return _private(p12_response(user, filename))
    return _private(profile_response(user, filename))


@require_POST
def customer_language(request):
    """EN / فا switch of the customer pages (its own cookie, default English)."""
    lang = request.POST.get("language")
    if lang not in prefs.SUPPORTED_LANGUAGES:
        lang = prefs.DEFAULT_LANGUAGE
    target = request.POST.get("next", "")
    if not (prefs.is_public_path(target.split("?")[0]) and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()})):
        target = prefs.CUSTOMER_PREFIX
    response = redirect(target)
    response.set_cookie(prefs.CUSTOMER_COOKIE, lang, max_age=365 * 24 * 3600, samesite="Lax", secure=request.is_secure())
    return response


# ---------------------------------------------------------------- PWA (admin area)
def manifest(request):
    data = {
        "name": _("IKEv2 Panel"), "short_name": _("VPN Panel"), "lang": get_language() or "en", "dir": "rtl" if get_language_bidi() else "ltr",
        "start_url": reverse("dashboard"), "scope": reverse("dashboard"), "display": "standalone",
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


def service_worker(request):
    """Caches only /static/ files (never pages or data), so the panel opens fast on a phone."""
    js = """const CACHE = 'ikevpanel-static-v1';
const STATIC = %s;
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(
  caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())
));
self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== self.location.origin || !url.pathname.startsWith(STATIC)) return;
  e.respondWith(caches.match(e.request).then((hit) => hit || fetch(e.request).then((res) => {
    if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); }
    return res;
  })));
});
""" % json.dumps(settings.STATIC_URL if settings.STATIC_URL.startswith("/") else "/" + settings.STATIC_URL)
    resp = HttpResponse(js, content_type="text/javascript; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["Service-Worker-Allowed"] = reverse("dashboard")
    return resp
