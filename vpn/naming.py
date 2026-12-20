"""Suggesting the next free username: <prefix><number>, zero-padded (user01, user02 ... user99, user100).

The number is the highest one already used with that prefix, plus one. Gaps are not refilled. It counts the panel's
own users AND the logins that exist on the server but not in the panel, so a suggestion is never a name that is taken.
"""
import re

from .models import UnmanagedLogin, VPNUser


def all_names():
    """Every name in use: panel users (any status) and server-only logins."""
    names = list(VPNUser.objects.values_list("username", flat=True))
    names += list(UnmanagedLogin.objects.values_list("name", flat=True))
    return names


def highest_number(prefix, names=None):
    pattern = re.compile(r"^%s(\d+)$" % re.escape(prefix), re.IGNORECASE)
    top = 0
    for name in (all_names() if names is None else names):
        m = pattern.match(name)
        if m:
            top = max(top, int(m.group(1)))
    return top


def format_name(prefix, number, digits):
    return "%s%s" % (prefix, str(number).zfill(digits))


def next_number(prefix):
    return highest_number(prefix) + 1


def next_username(prefix, digits):
    return format_name(prefix, next_number(prefix), digits)


def taken(name, has_eap=True, has_cert=False):
    """Is this name unavailable for a customer with these logins? A panel user with the name (any case) blocks it; so
    does a server-only login of the same kind, because adding it would overwrite that login on the server."""
    if VPNUser.objects.filter(username__iexact=name).exists():
        return True
    kinds = [k for k, on in (("eap", has_eap), ("cert", has_cert)) if on]
    return UnmanagedLogin.objects.filter(name__iexact=name, kind__in=kinds).exists()
