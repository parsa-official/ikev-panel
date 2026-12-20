from django import template
from django.utils import timezone

register = template.Library()

_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


@register.filter
def fa(value):
    """Persian digits, for numbers shown as text (not for usernames or passwords)."""
    if value is None:
        return ""
    return str(value).translate(_DIGITS)


@register.filter
def size(value):
    """Bytes as a short Persian size: ۱٫۵ گیگ"""
    if value is None:
        return "نامحدود"
    value = float(value)
    for unit in ("بایت", "کیلو", "مگ", "گیگ", "ترا"):
        if value < 1024 or unit == "ترا":
            text = ("%d" % value) if unit == "بایت" or value >= 100 else ("%.1f" % value).rstrip("0").rstrip(".")
            return "%s %s" % (text.replace(".", "٫").translate(_DIGITS), unit)
        value /= 1024


@register.filter
def jdate(value, with_time=False):
    """Shamsi date in the panel's time zone."""
    if not value:
        return ""
    import jdatetime

    local = timezone.localtime(value)
    j = jdatetime.datetime.fromgregorian(datetime=local)
    text = j.strftime("%Y/%m/%d %H:%M" if with_time else "%Y/%m/%d")
    return text.translate(_DIGITS)


@register.filter
def ago(value):
    """Short 'how long ago' in Persian."""
    if not value:
        return "هرگز"
    seconds = int((timezone.now() - value).total_seconds())
    if seconds < 60:
        return "همین الان"
    if seconds < 3600:
        return "%s دقیقه پیش" % fa(seconds // 60)
    if seconds < 86400:
        return "%s ساعت پیش" % fa(seconds // 3600)
    return "%s روز پیش" % fa(seconds // 86400)


@register.filter
def speed(value):
    """Bytes per second as a short Persian speed."""
    if not value:
        return "۰"
    return "%s در ثانیه" % size(value)


@register.filter
def ago_epoch(value):
    """Like ago, for a unix timestamp."""
    from datetime import datetime, timezone as dt_tz

    try:
        return ago(datetime.fromtimestamp(int(value), dt_tz.utc))
    except (TypeError, ValueError, OverflowError):
        return "هرگز"
