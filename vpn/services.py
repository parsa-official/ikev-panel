"""What the panel does, independent of how it is shown: used by the JSON API (the Vue admin app) and by the legacy
Django pages under /legacy/. Nothing here runs a command or reads a root file: changes are rows the worker applies.
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy

from . import prefs, sysstat
from .models import GB, SHORT_TOKEN_LENGTH, DisconnectRequest, PSKState, ServerInfo, UnmanagedLogin, UsageDaily, VPNUser, WorkerState, generate_token

S = VPNUser.Status

FILTERS = {
    "all": (gettext_lazy("All"), Q()),
    "eap": (gettext_lazy("Username & password"), Q(has_eap=True)),
    "cert": (gettext_lazy("Android file"), Q(has_cert=True)),
    "active": (gettext_lazy("Active"), Q(status=S.ACTIVE)),
    "online": (gettext_lazy("Online"), Q(online__gt=0)),
    "expired": (gettext_lazy("Expired"), Q(status=S.EXPIRED)),
    "quota": (gettext_lazy("Out of traffic"), Q(status=S.QUOTA)),
    "disabled": (gettext_lazy("Disabled"), Q(status=S.DISABLED)),
    "soon": (gettext_lazy("Expiring soon"), Q(status=S.ACTIVE, expires_at__isnull=False)),  # narrowed in filtered_users
}
SOON_DAYS = 3

METHOD_LABELS = {"eap": gettext_lazy("Password"), "cert": gettext_lazy("Certificate"), "psk": "PSK", "other": gettext_lazy("Unknown")}


# ---------------------------------------------------------------- server / worker
def methods_on(info=None):
    info = info or ServerInfo.get()
    return [m for m in ("eap", "cert") if info.has(m)]


def worker_health():
    state = WorkerState.get()
    if not state.last_run:
        return state, "never"
    stale = timezone.now() - state.last_run > timedelta(seconds=settings.WORKER_INTERVAL * 3 + 30)
    if stale:
        return state, "stale"
    if state.last_error:
        return state, "error"
    return state, "ok"


def server_hints(info=None):
    """For every sign-in method that is off at the server: how to turn it on."""
    info = info or ServerInfo.get()
    labels = (("eap", _("Username and password")), ("cert", _("Android file (certificate)")), ("psk", _("Shared key (PSK)")))
    return [{"key": m, "label": label, "command": info.enable_command(m)} for m, label in labels if info.known and not info.has(m)]


def status_snapshot():
    snap = sysstat.snapshot()
    info = ServerInfo.get()
    return {
        "s": snap, "info": info,
        "levels": {k: sysstat.level(snap[k + "_percent"]) for k in ("cpu", "mem", "swap", "disk")},
        "vpn_online": info.devices_online,
    }


# ---------------------------------------------------------------- users list
def active_users():
    return VPNUser.objects.exclude(status=S.DELETING)


def filter_keys(info=None):
    """Filters worth showing: a login kind that the server does not have and no user has is hidden."""
    info = info or ServerInfo.get()
    users = active_users()
    hidden = set()
    if not info.has("eap") and not users.filter(has_eap=True).exists():
        hidden.add("eap")
    if not info.has("cert") and not users.filter(has_cert=True).exists():
        hidden.add("cert")
    return [k for k in FILTERS if k not in hidden]


def filtered_users(current="all", q=""):
    if current not in FILTERS:
        current = "all"
    listed = active_users().filter(FILTERS[current][1])
    if current == "soon":
        listed = listed.filter(expires_at__lte=timezone.now() + timedelta(days=SOON_DAYS))
    q = (q or "").strip()
    if q:
        listed = listed.filter(Q(username__icontains=q) | Q(note__icontains=q))
    return listed, current, q


def dashboard_counts():
    users = active_users()
    return {
        "total": users.count(),
        "active": users.filter(status=S.ACTIVE).count(),
        "online_users": users.filter(online__gt=0).count(),
        "online_devices": users.aggregate(n=Sum("online"))["n"] or 0,
        "expired": users.filter(status=S.EXPIRED).count(),
        "quota": users.filter(status=S.QUOTA).count(),
        "disabled": users.filter(status=S.DISABLED).count(),
        "traffic": users.aggregate(n=Sum("used_bytes"))["n"] or 0,
    }


def unmanaged_rows():
    """Logins that exist only on the server, with whether importing them is possible."""
    taken = {n.lower() for n in VPNUser.objects.values_list("username", flat=True)}
    rows = []
    for row in UnmanagedLogin.objects.all():
        existing = VPNUser.objects.filter(username__iexact=row.name).first()
        mergeable = bool(existing) and not (existing.has_cert if row.kind == "cert" else existing.has_eap)
        rows.append({"row": row, "conflict": row.name.lower() in taken and not mergeable, "merge": mergeable})
    return rows


# ---------------------------------------------------------------- charts
def month_start(today):
    """First day of the current month (Jalali when the admin uses Jalali dates)."""
    if prefs.panel_settings().jalali:
        import jdatetime

        j = jdatetime.date.fromgregorian(date=today)
        return jdatetime.date(j.year, j.month, 1).togregorian()
    return today.replace(day=1)


def local_today():
    return timezone.localtime(timezone.now(), prefs.tzinfo()).date()


def daily_series(user=None, days=30):
    """Bars for the last `days` days (oldest first), geometry for a 300x100 SVG."""
    today = local_today()
    first = today - timedelta(days=days - 1)
    rows = UsageDaily.objects.filter(date__gte=first, date__lte=today, user=user)
    by_day = {r.date: r.bytes for r in rows}
    values = [(first + timedelta(days=i)) for i in range(days)]
    peak = max(by_day.values(), default=0)
    width, gap = 300.0 / days, 2.0
    bars = []
    for i, day in enumerate(values):
        b = by_day.get(day, 0)
        h = max(1.5, 92.0 * b / peak) if b and peak else 0.8
        bars.append({"x": round(i * width + gap / 2, 2), "w": round(width - gap, 2), "y": round(100 - h, 2), "h": round(h, 2),
                     "date": datetime(day.year, day.month, day.day, 12, tzinfo=prefs.tzinfo()), "day": day, "bytes": b})
    return {"bars": bars, "total": sum(by_day.values()), "peak": peak, "days": days}


def top_users_this_month(limit=5):
    since = month_start(local_today())
    rows = (UsageDaily.objects.filter(date__gte=since, user__isnull=False)
            .values("user_id", "user__username").annotate(total=Sum("bytes")).order_by("-total")[:limit])
    top = max((r["total"] for r in rows), default=0)
    return [{"id": r["user_id"], "name": r["user__username"], "bytes": r["total"],
             "pct": round(100.0 * r["total"] / top) if top else 0} for r in rows]


# ---------------------------------------------------------------- one-user actions
class ActionError(Exception):
    """An action that cannot be done; the message is translated and shown to the admin."""


def extend(user, days=30):
    """Add days: to the first-use days while it has not started, else to the expiry (from now if already past)."""
    days = _check_days(days)
    now = timezone.now()
    if user.waiting_first_use:
        user.first_use_days += days
        user.save(update_fields=["first_use_days", "updated_at"])
    else:
        base = user.expires_at if user.expires_at and user.expires_at > now else now
        user.expires_at = base + timedelta(days=days)
        if user.status == S.EXPIRED:
            user.refresh_from_db(fields=["used_bytes"])
            user.status = user.status_after_change()
        user.save(update_fields=["expires_at", "status", "updated_at"])
    return _("%(name)s was extended by %(days)s days.") % {"name": user.username, "days": days}


def add_traffic(user, gb):
    amount = _check_gb(gb)
    if user.traffic_limit is None:
        raise ActionError(_("%(name)s has unlimited traffic.") % {"name": user.username})
    user.traffic_limit += int(amount * GB)
    user.refresh_from_db(fields=["used_bytes"])
    if user.status == S.QUOTA:
        user.status = user.status_after_change()
    user.save(update_fields=["traffic_limit", "status", "updated_at"])
    return _("Traffic of %(name)s was increased.") % {"name": user.username}


def reset_usage(user):
    user.used_bytes = 0
    if user.status == S.QUOTA:
        user.status = user.status_after_change()
    user.save(update_fields=["used_bytes", "status", "updated_at"])
    return _("Usage of %(name)s was reset.") % {"name": user.username}


def set_enabled(user, enabled):
    if enabled:
        if user.status != S.DISABLED:
            return _("%(name)s was enabled.") % {"name": user.username}
        user.refresh_from_db(fields=["used_bytes"])
        user.status = user.status_after_change()
        msg = _("%(name)s was enabled.") % {"name": user.username}
    else:
        user.status = S.DISABLED
        msg = _("%(name)s was disabled.") % {"name": user.username}
    user.save(update_fields=["status", "updated_at"])
    return msg


def toggle(user):
    return set_enabled(user, user.status == S.DISABLED)


def delete(user):
    """Marks the user; the worker removes the logins from the server (and cuts the connection) and then the row."""
    VPNUser.objects.filter(pk=user.pk).update(status=S.DELETING)
    return _("User %(name)s is being deleted (their connection is cut too).") % {"name": user.username}


def regenerate_token(user):
    VPNUser.objects.filter(pk=user.pk).update(token=generate_token())
    return _("A new link was made. The old link no longer works.")


def mark_android_file_sent(user):
    """Opening the delivery card / downloading the new file counts as "sent again". Returns whether it had changed."""
    if user.android_file_changed:
        VPNUser.objects.filter(pk=user.pk).update(android_file_changed=False)
        return True
    return False


BULK_ACTIONS = ("extend", "traffic", "enable", "disable", "delete", "reset_usage", "shorten_link", "add_cert")


def _check_cert_on():
    if not ServerInfo.get().has("cert"):
        raise ActionError(_("The server has no certificate login. Turn it on first: %(cmd)s") % {
            "cmd": ServerInfo.get().enable_command("cert")})


def add_cert_login(user, checked=False):
    """«Add Android file login»: the worker makes the certificate (--add-cert). The password login is left alone."""
    if not checked:
        _check_cert_on()
    if user.has_cert:
        raise ActionError(_("%(name)s already has an Android file login.") % {"name": user.username})
    if user.username.lower() == "ca":
        raise ActionError(_("This name is reserved for the server's own certificate. Pick another."))
    VPNUser.objects.filter(pk=user.pk, has_cert=False).update(has_cert=True, updated_at=timezone.now())
    return _("The Android file login of %(name)s is being made (about half a minute).") % {"name": user.username}


def _check_days(days):
    try:
        days = int(days)
    except (TypeError, ValueError):
        raise ActionError(_("Choose a number from 1 to 3650."))
    if not 1 <= days <= 3650:
        raise ActionError(_("Choose a number from 1 to 3650."))
    return days


def _check_gb(gb):
    try:
        amount = float(gb)
    except (TypeError, ValueError):
        raise ActionError(_("Choose a number from 0.1 to 100000."))
    if not 0.1 <= amount <= 100000:
        raise ActionError(_("Choose a number from 0.1 to 100000."))
    return amount


def bulk_action(users, action, days=None, gb=None):
    """Apply one action to many users. Returns (done, messages of the skipped ones). A bad number refuses everything."""
    if action not in BULK_ACTIONS:
        raise ActionError(_("Unknown action."))
    if action == "extend":
        days = _check_days(30 if days is None else days)
    if action == "traffic":
        gb = _check_gb(10 if gb is None else gb)
    if action == "add_cert":
        _check_cert_on()  # refuses everything at once
    done, skipped = 0, []
    for user in users:
        try:
            if action == "extend":
                extend(user, days)
            elif action == "traffic":
                add_traffic(user, gb)
            elif action == "enable":
                set_enabled(user, True)
            elif action == "disable":
                set_enabled(user, False)
            elif action == "reset_usage":
                reset_usage(user)
            elif action == "delete":
                delete(user)
            elif action == "shorten_link":
                if len(user.token) <= SHORT_TOKEN_LENGTH:
                    raise ActionError(_("%(name)s already has a short link.") % {"name": user.username})
                regenerate_token(user)
            elif action == "add_cert":
                add_cert_login(user, checked=True)
            done += 1
        except ActionError as exc:  # e.g. "has unlimited traffic"
            skipped.append(str(exc))
    return done, skipped


# ---------------------------------------------------------------- import a login that exists only on the server
def import_unmanaged(row):
    """Adopt a login that already exists on the server: no expiry, no limit, nothing to re-add on the server.
    When the panel already has a customer with that name but only the other login, the login is attached to them."""
    is_cert = row.kind == "cert"
    existing = VPNUser.objects.filter(username__iexact=row.name).first()
    with transaction.atomic():
        if existing is None:
            VPNUser.objects.create(
                username=row.name, has_eap=not is_cert, has_cert=is_cert,
                password="" if is_cert else row.password, synced_password="" if is_cert else row.password,
                eap_provisioned=not is_cert, cert_provisioned=is_cert, cert_generation=1 if is_cert else 0,
                p12_password=row.password if is_cert else "", status=S.ACTIVE,
            )
        elif is_cert and not existing.has_cert and not existing.cert_provisioned:
            VPNUser.objects.filter(pk=existing.pk).update(
                has_cert=True, cert_provisioned=True, cert_generation=1, p12_password=row.password, files_ready=False)
        elif not is_cert and not existing.has_eap and not existing.eap_provisioned:
            VPNUser.objects.filter(pk=existing.pk).update(
                has_eap=True, eap_provisioned=True, password=row.password, synced_password=row.password)
        else:
            raise ActionError(_("A user named %(name)s already exists in the panel and has this login. Change or delete it first.") % {"name": row.name})
        row.delete()
    return _("%(name)s was added to the panel.") % {"name": row.name}


# ---------------------------------------------------------------- live connections
def read_live():
    """The worker's snapshot of live connections (it holds public IPs, so it is a file in memory, not the database)."""
    try:
        with open(str(settings.PANEL_LIVE_FILE), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    data["stale"] = time.time() - data.get("updated", 0) > data.get("interval", settings.WORKER_INTERVAL) * 3 + 30
    return data


def live_rows(data):
    """Rows for the live page, with the login's panel user (if any)."""
    if not data:
        return []
    managed = {u.username: u for u in active_users()}
    tz = prefs.tzinfo()
    rows = []
    for s in data["sessions"]:
        kind = s["kind"]
        if kind == "psk":
            login = "PSK"
        elif s["login"]:
            login = s["login"]
        else:
            login = _("Unknown")
        user = managed.get(s["login"]) if kind in ("eap", "cert") else None
        rows.append({
            "ike_id": s["ike_id"], "kind": kind, "method": METHOD_LABELS.get(kind, METHOD_LABELS["other"]), "login": login, "raw_login": s["login"],
            "user": user, "remote_host": s["remote_host"], "virtual_ip": s["virtual_ip"], "started": s["started"],
            "since": datetime.fromtimestamp(s["started"], tz), "bytes": s["bytes"], "speed": s["speed"],
        })
    rows.sort(key=lambda r: r["started"], reverse=True)
    return rows


def request_disconnect(ike_id, started):
    """Only records the request; the root worker cuts the connection on its next cycle."""
    ike_id, started = str(ike_id), str(started)
    if not (ike_id.isdigit() and len(ike_id) <= 18 and started.isdigit() and len(started) <= 12):
        raise ActionError(_("Unknown connection."))
    DisconnectRequest.objects.create(ike_id=ike_id, started=int(started))
    return _("Disconnect requested. It happens within a few seconds (at most one worker cycle).")


# ---------------------------------------------------------------- shared key
def request_new_psk():
    """Only sets a flag; the root worker makes the key."""
    if not ServerInfo.get().has("psk"):
        raise ActionError(_("The shared key (PSK) is not turned on on the server."))
    PSKState.objects.filter(pk=PSKState.get().pk).update(regenerate_requested=True, last_error="")
    return _("A new key was requested. It will be made within a minute or two.")


def date_or_none(value):
    return value.isoformat() if isinstance(value, (date, datetime)) else None
