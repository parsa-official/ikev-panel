"""The admin's display preferences (time zone, Jalali dates), cached for a few seconds so every request doesn't query them."""
from __future__ import annotations

import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings

_cache = {"t": 0.0, "obj": None}
TTL = 3.0


def invalidate():
    _cache.update({"t": 0.0, "obj": None})


def panel_settings():
    from .models import PanelSettings

    now = time.monotonic()
    if _cache["obj"] is None or now - _cache["t"] > TTL:
        _cache.update({"t": now, "obj": PanelSettings.get()})
    return _cache["obj"]


def tzinfo():
    name = panel_settings().time_zone or settings.TIME_ZONE
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(settings.TIME_ZONE)


def is_valid_timezone(name):
    try:
        ZoneInfo(name)
        return True
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return False


LANG_COOKIE = "django_language"  # the admin area (and the login page)
CUSTOMER_COOKIE = "cust_lang"  # the public customer pages: a different visitor than the admin
SUPPORTED_LANGUAGES = ("en", "fa")
DEFAULT_LANGUAGE = "en"
CUSTOMER_PREFIX = "/s/"
GUIDE_PATH = "/g"  # the public setup page (same visitor and cookie as the customer pages)
SETUP_PREFIX = "/i/"  # the setup page of one account


def is_public_path(path):
    return (path.startswith(CUSTOMER_PREFIX) or path.startswith(SETUP_PREFIX) or path in (GUIDE_PATH, GUIDE_PATH + "/")
            or path.startswith(GUIDE_PATH + "/"))


def _setup_default_language():
    """The setup pages (/i/, /g) open in the language of the message when the visitor has not chosen one."""
    lang = panel_settings().message_language
    return lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


def pick_language(request):
    """Customer pages: their own cookie. Admin area: the signed-in admin's saved language, else the cookie, else English.
    The browser's Accept-Language is deliberately ignored."""
    if is_public_path(request.path_info):
        # ?lang= comes from the links in the message, so the page opens in the message's language
        wanted = request.GET.get("lang")
        if wanted in SUPPORTED_LANGUAGES:
            return wanted
        lang = request.COOKIES.get(CUSTOMER_COOKIE)
        if lang in SUPPORTED_LANGUAGES:
            return lang
        path = request.path_info
        if path.startswith(SETUP_PREFIX) or path in (GUIDE_PATH, GUIDE_PATH + "/"):
            return _setup_default_language()
        return DEFAULT_LANGUAGE
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        from .models import AdminProfile

        saved = AdminProfile.objects.filter(user_id=user.pk).values_list("language", flat=True).first()
        if saved in SUPPORTED_LANGUAGES:
            return saved
    lang = request.COOKIES.get(LANG_COOKIE)
    return lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


class PanelSettingsMiddleware:
    """Activates the language and the admin's time zone for the request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.utils import timezone, translation

        lang = pick_language(request)
        translation.activate(lang)
        request.LANGUAGE_CODE = lang
        timezone.activate(tzinfo())
        try:
            response = self.get_response(request)
        finally:
            timezone.deactivate()
        response.headers.setdefault("Content-Language", lang)
        translation.deactivate()
        return response
