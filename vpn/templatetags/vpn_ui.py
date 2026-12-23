"""Template helpers. Everything that shows a number, size, date or "x ago" follows the active language:
English = Western digits and Gregorian dates; Persian = Persian digits and (when the admin leaves it on) Jalali dates."""
import json
import re
from pathlib import Path
from datetime import datetime, timezone as dt_tz

from django import template
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.utils.translation import get_language, gettext as _, ngettext, pgettext

from .. import prefs

register = template.Library()

_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def is_fa():
    return (get_language() or "en").startswith("fa")


def digits(text):
    """Persian digits in Persian, untouched in English."""
    text = str(text)
    return text.translate(_FA_DIGITS) if is_fa() else text


@register.filter
def num(value):
    """A number for display (not for usernames, passwords, IPs or keys: those are always Western digits)."""
    if value is None:
        return ""
    return digits(value)


@register.filter
def size(value):
    """Bytes as a short size: 1.5 GB / ۱٫۵ گیگ"""
    if value is None:
        return _("Unlimited")
    value = float(value)
    units = (pgettext("size unit", "B"), pgettext("size unit", "KB"), pgettext("size unit", "MB"),
             pgettext("size unit", "GB"), pgettext("size unit", "TB"))
    for i, unit in enumerate(units):
        if value < 1024 or i == len(units) - 1:
            text = ("%d" % value) if i == 0 or value >= 100 else ("%.1f" % value).rstrip("0").rstrip(".")
            if is_fa():
                text = text.replace(".", "٫")
            return "%s %s" % (digits(text), unit)
        value /= 1024


@register.filter
def jdate(value, with_time=False):
    """A date in the panel's time zone: Jalali in Persian (when the admin keeps it on), Gregorian otherwise."""
    if not value:
        return ""
    local = timezone.localtime(value) if timezone.is_aware(value) else value
    if is_fa() and prefs.panel_settings().jalali:
        import jdatetime

        j = jdatetime.datetime.fromgregorian(datetime=local)
        return digits(j.strftime("%Y/%m/%d %H:%M" if with_time else "%Y/%m/%d"))
    return digits(local.strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d"))


@register.filter
def ago(value):
    """Short 'how long ago'."""
    if not value:
        return _("never")
    seconds = int((timezone.now() - value).total_seconds())
    if seconds < 60:
        return _("just now")
    if seconds < 3600:
        n = seconds // 60
        return ngettext("%(n)s minute ago", "%(n)s minutes ago", n) % {"n": digits(n)}
    if seconds < 86400:
        n = seconds // 3600
        return ngettext("%(n)s hour ago", "%(n)s hours ago", n) % {"n": digits(n)}
    n = seconds // 86400
    return ngettext("%(n)s day ago", "%(n)s days ago", n) % {"n": digits(n)}


@register.filter
def ago_epoch(value):
    """Like ago, for a unix timestamp."""
    try:
        return ago(datetime.fromtimestamp(int(value), dt_tz.utc))
    except (TypeError, ValueError, OverflowError):
        return _("never")


@register.filter
def speed(value):
    """Bytes per second as a short speed."""
    return _("%(size)s/s") % {"size": size(value or 0)}


@register.filter
def duration(value):
    """Seconds as '3 days, 4 hours'."""
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return ""
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    d = ngettext("%(n)s day", "%(n)s days", days) % {"n": digits(days)}
    h = ngettext("%(n)s hour", "%(n)s hours", hours) % {"n": digits(hours)}
    m = ngettext("%(n)s minute", "%(n)s minutes", minutes) % {"n": digits(minutes)}
    if days:
        return _("%(first)s and %(second)s") % {"first": d, "second": h}
    if hours:
        return _("%(first)s and %(second)s") % {"first": h, "second": m}
    return m


@register.filter
def pct(value):
    try:
        return digits("%.0f" % float(value))
    except (TypeError, ValueError):
        return ""


@register.simple_tag
def icon(name, cls=""):
    """Inline SVG icon from the sprite in base.html."""
    return mark_safe('<svg class="i %s" aria-hidden="true"><use href="#i-%s"/></svg>' % (cls, name))


_PLATFORM_FILES = {"apple": "apple", "iphone": "apple", "ios": "apple", "android": "android", "windows": "windows",
                   "telegram": "telegram", "googleplay": "googleplay"}
_platform_cache = {}


@register.simple_tag
def platform_icon(name):
    """Inline SVG logo of a platform (apple / android / windows / telegram / googleplay; "iphone" and "ios" = apple). It takes the text colour.
    Unknown name -> nothing."""
    key = _PLATFORM_FILES.get(name)
    if not key:
        return ""
    if key not in _platform_cache:
        path = Path(__file__).resolve().parent.parent / "static" / "vpn" / "platform" / (key + ".svg")
        try:
            _platform_cache[key] = mark_safe(path.read_text("utf-8").strip())
        except OSError:
            _platform_cache[key] = ""
    return _platform_cache[key]


_LATIN_RUN = re.compile(r"«[^»]*»|\"[^\"]*\"|'[^']*'|[A-Za-z][A-Za-z0-9 ()._&+/:-]*[A-Za-z0-9)]|[A-Za-z]")


@register.filter
def isolate_latin(text):
    """Persian pages: wrap English menu names («Profile Downloaded», Settings, Add VPN Connection...) in <bdi>, so a
    run of English words, its quotes and punctuation are not scrambled inside a right-to-left sentence."""
    from django.utils.html import escape
    from django.utils.translation import get_language_bidi

    if not get_language_bidi():
        return text
    out, last = [], 0
    for m in _LATIN_RUN.finditer(str(text)):
        if not re.search(r"[A-Za-z]", m.group(0)):
            continue
        out.append(escape(str(text)[last:m.start()]))
        out.append('<bdi dir="ltr">%s</bdi>' % escape(m.group(0)))
        last = m.end()
    out.append(escape(str(text)[last:]))
    return mark_safe("".join(out))


_ESCAPES = {ord(">"): "\\u003E", ord("<"): "\\u003C", ord("&"): "\\u0026"}


def _json_script(element_id, data):
    return mark_safe('<script id="%s" type="application/json">%s</script>' % (element_id, json.dumps(data).translate(_ESCAPES)))


@register.simple_tag
def messages_json(messages):
    """Django messages as a JSON <script>, so panel.js can show them as toasts."""
    data = [{"message": str(m), "level": "error" if "error" in m.tags else ("warn" if "warning" in m.tags else "ok")} for m in messages]
    return _json_script("django-messages", data)


@register.simple_tag
def js_catalog():
    """The few strings panel.js needs, in the active language (read by panel.js as window.I18N)."""
    return _json_script("i18n-catalog", {
        "copied": _("Copied"),
        "copy_failed": _("Copy failed"),
        "show": _("Show"),
        "hide": _("Hide"),
        "apply_access": _("After applying, the panel restarts and you must open this address:"),
        "are_you_sure": _("Are you sure?"),
        "invalid_response": _("Could not load the next name"),
    })


@register.simple_tag(takes_context=True)
def customer_link(context, user):
    """The absolute /s/<token>/ link of a customer (for the copy-link menu item)."""
    from .. import delivery

    return delivery.customer_url(context["request"], user)


# a neutral "settings profile" mark for the one-file iPhone profile (no app behind it)
_PROFILE_SVG = ('<svg viewBox="0 0 48 48" aria-hidden="true"><rect width="48" height="48" fill="#8e8e93"/>'
                '<g fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round">'
                '<circle cx="24" cy="24" r="6.5"/><path d="M24 9v5M24 34v5M9 24h5M34 24h5M13.4 13.4l3.5 3.5M31.1 31.1l3.5 3.5'
                'M13.4 34.6l3.5-3.5M31.1 16.9l3.5-3.5"/></g></svg>')


@register.simple_tag
def app_icon(name, px=40):
    """The app's own icon (strongswan / ikev2: WebP with a PNG fallback) or the neutral profile mark ("profile"), with
    rounded corners like on a phone. Decorative: the app's name is always written next to it."""
    from django.templatetags.static import static

    px = int(px)
    if name == "profile":
        return mark_safe('<span class="app-ico" style="--ico:%dpx">%s</span>' % (px, _PROFILE_SVG))
    if name not in ("strongswan", "ikev2"):
        return ""
    def src(size, ext):
        return static("vpn/apps/%s-%d.%s" % (name, size, ext))

    # 1x / 2x: a 44 px icon on a phone screen needs the 192 px file
    webp = "%s 1x, %s 2x" % (src(96, "webp"), src(192, "webp")) if px <= 48 else src(192, "webp")
    png = "%s 1x, %s 2x" % (src(96, "png"), src(192, "png")) if px <= 48 else src(192, "png")
    return mark_safe(
        '<span class="app-ico" style="--ico:%dpx"><picture><source type="image/webp" srcset="%s">'
        '<img src="%s" srcset="%s" width="%d" height="%d" alt="" decoding="async"></picture></span>'
        % (px, webp, src(96, "png"), png, px, px))
