"""Login lockout per client address (admin login of the new app, and the legacy login page).

After LOGIN_FAIL_LIMIT wrong logins within LOGIN_FAIL_WINDOW seconds, the address may not try again for
LOGIN_LOCK_SECONDS. Counters live in the shared cache under a hash of the address: no address is written to the
database or to a log.
"""
from __future__ import annotations

import hashlib
import time

from django.conf import settings
from django.core.cache import cache


def client_ip(request):
    return request.META.get("REMOTE_ADDR", "unknown")  # never X-Forwarded-For: anybody can send that


def _key(kind, request):
    digest = hashlib.sha256(("%s|%s" % (settings.SECRET_KEY, client_ip(request))).encode()).hexdigest()[:32]
    return "login-%s-%s" % (kind, digest)


def locked_for(request):
    """Seconds left of a lockout of this address (0 = not locked)."""
    until = cache.get(_key("lock", request))
    if not until:
        return 0
    left = int(until - time.time())
    return left if left > 0 else 0


def failed(request):
    """Count one wrong login. Returns the seconds of lockout it started (0 = not locked yet)."""
    key = _key("fail", request)
    cache.add(key, 0, settings.LOGIN_FAIL_WINDOW)
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, settings.LOGIN_FAIL_WINDOW)
        count = 1
    if count >= settings.LOGIN_FAIL_LIMIT:
        cache.set(_key("lock", request), time.time() + settings.LOGIN_LOCK_SECONDS, settings.LOGIN_LOCK_SECONDS)
        cache.delete(key)
        return settings.LOGIN_LOCK_SECONDS
    return 0


def succeeded(request):
    cache.delete(_key("fail", request))
