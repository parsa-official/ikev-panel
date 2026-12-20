import csv
import io
import json
import os
import re
import secrets
import time
import zipfile
from datetime import date, datetime, timedelta

import segno
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q, Sum
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.http import require_POST

from . import delivery, hostctl, naming, prefs, sysstat
from .forms import (
    TIMEZONES, AccessForm, AdminAccountForm, BulkCreateForm, DefaultsForm, DisplayForm, RateLimitForm, UserCreateForm, UserEditForm,
)
from .models import (
    GB, USERNAME_PATTERN, AdminProfile, DisconnectRequest, PanelRequest, PanelSettings, PSKState, ServerInfo, UnmanagedLogin, UsageDaily,
    VPNUser, WorkerState, generate_token,
)

S = VPNUser.Status
SAFE_USERNAME = re.compile(USERNAME_PATTERN)

FILTERS = {
    "all": (gettext_lazy("All"), Q()),
    "eap": (gettext_lazy("Username & password"), Q(has_eap=True)),
    "cert": (gettext_lazy("Android file"), Q(has_cert=True)),
    "active": (gettext_lazy("Active"), Q(status=S.ACTIVE)),
    "online": (gettext_lazy("Online"), Q(online__gt=0)),
    "expired": (gettext_lazy("Expired"), Q(status=S.EXPIRED)),
    "quota": (gettext_lazy("Out of traffic"), Q(status=S.QUOTA)),
    "disabled": (gettext_lazy("Disabled"), Q(status=S.DISABLED)),
    "soon": (gettext_lazy("Expiring soon"), Q(status=S.ACTIVE, expires_at__isnull=False)),  # narrowed below
}

METHOD_LABELS = {"eap": gettext_lazy("Password"), "cert": gettext_lazy("Certificate"), "psk": "PSK", "other": gettext_lazy("Unknown")}


# ---------------------------------------------------------------- small helpers
def is_htmx(request):
    return request.headers.get("HX-Request") == "true"


def with_events(response, message=None, level="ok", **events):
    """Tell the page (through htmx's HX-Trigger header) to show a toast and/or fire events. ASCII-safe JSON."""
    payload = dict(events)
    if message:
        payload["toast"] = {"message": message, "level": level}
    if payload:
        response["HX-Trigger"] = json.dumps(payload, ensure_ascii=True)
    return response


def methods_on(info):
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


def server_hints(info):
    """For every sign-in method that is off at the server: how to turn it on."""
    labels = (("eap", _("Username and password")), ("cert", _("Android file (certificate)")), ("psk", _("Shared key (PSK)")))
    return [{"key": m, "label": label, "command": info.enable_command(m)} for m, label in labels if info.known and not info.has(m)]


def user_queryset(request):
    users = VPNUser.objects.exclude(status=S.DELETING)
    current = request.GET.get("f") or request.POST.get("f") or "all"
    if current not in FILTERS:
        current = "all"
    listed = users.filter(FILTERS[current][1])
    if current == "soon":
        listed = listed.filter(expires_at__lte=timezone.now() + timedelta(days=3))
    q = (request.GET.get("q") or request.POST.get("q") or "").strip()
    if q:
        listed = listed.filter(Q(username__icontains=q) | Q(note__icontains=q))
    return users, listed, current, q


def filter_tabs(users, info):
    present_eap = users.filter(has_eap=True).exists()
    present_cert = users.filter(has_cert=True).exists()
    hidden = set()
    if not info.has("eap") and not present_eap:
        hidden.add("eap")
    if not info.has("cert") and not present_cert:
        hidden.add("cert")
    return [(k, v[0]) for k, v in FILTERS.items() if k not in hidden]


def list_context(request):
    users, listed, current, q = user_queryset(request)
    return {"users": listed, "current": current, "q": q, "filters": filter_tabs(users, ServerInfo.get())}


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
                     "date": datetime(day.year, day.month, day.day, 12, tzinfo=prefs.tzinfo()), "bytes": b})
    return {"bars": bars, "total": sum(by_day.values()), "peak": peak, "days": days}


def top_users_this_month(limit=5):
    since = month_start(local_today())
    rows = (UsageDaily.objects.filter(date__gte=since, user__isnull=False)
            .values("user_id", "user__username").annotate(total=Sum("bytes")).order_by("-total")[:limit])
    top = max((r["total"] for r in rows), default=0)
    return [{"id": r["user_id"], "name": r["user__username"], "bytes": r["total"],
             "pct": round(100.0 * r["total"] / top) if top else 0} for r in rows]


# ---------------------------------------------------------------- server status cards
def status_context():
    snap = sysstat.snapshot()
    info = ServerInfo.get()
    return {
        "s": snap, "info": info,
        "levels": {k: sysstat.level(snap[k + "_percent"]) for k in ("cpu", "mem", "swap", "disk")},
        "vpn_online": info.devices_online,
    }


@login_required
def status_partial(request):
    return render(request, "vpn/_status_cards.html", status_context())


# ---------------------------------------------------------------- dashboard / users
@login_required
def dashboard(request):
    info = ServerInfo.get()
    users = VPNUser.objects.exclude(status=S.DELETING)
    counts = {
        "total": users.count(),
        "active": users.filter(status=S.ACTIVE).count(),
        "online_users": users.filter(online__gt=0).count(),
        "online_devices": users.aggregate(n=Sum("online"))["n"] or 0,
        "expired": users.filter(status=S.EXPIRED).count(),
        "quota": users.filter(status=S.QUOTA).count(),
        "disabled": users.filter(status=S.DISABLED).count(),
        "traffic": users.aggregate(n=Sum("used_bytes"))["n"] or 0,
    }
    taken = {n.lower() for n in VPNUser.objects.values_list("username", flat=True)}
    unmanaged = []
    for row in UnmanagedLogin.objects.all():
        existing = VPNUser.objects.filter(username__iexact=row.name).first()
        mergeable = bool(existing) and not (existing.has_cert if row.kind == "cert" else existing.has_eap)
        unmanaged.append({"row": row, "conflict": row.name.lower() in taken and not mergeable, "merge": mergeable})
    state, health = worker_health()
    ctx = {
        "counts": counts, "worker": state, "health": health, "unmanaged": unmanaged, "hints": server_hints(info),
        "chart": daily_series(None, 30), "top": top_users_this_month(), "online_now": users.filter(online__gt=0).order_by("-last_seen")[:6],
    }
    ctx.update(status_context())
    return render(request, "vpn/dashboard.html", ctx)


@login_required
def users_page(request):
    ctx = list_context(request)
    ctx["worker"], ctx["health"] = worker_health()
    return render(request, "vpn/users.html", ctx)


@login_required
def users_list_partial(request):
    return render(request, "vpn/_user_list.html", list_context(request))


def create_ctx(form, info, **extra):
    ctx = {
        "form": form, "info": info, "hints": [h for h in server_hints(info) if h["key"] != "psk"],
        "no_methods": not methods_on(info), "ps": prefs.panel_settings(),
        "methods": set(methods_on(info)),
    }
    ctx.update(extra)
    return ctx


@login_required
def user_create(request):
    info, ps = ServerInfo.get(), prefs.panel_settings()
    form = UserCreateForm(request.POST or None, methods=methods_on(info), defaults=ps)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        if is_htmx(request):
            resp = render(request, "vpn/_delivery_sheet.html", {"u": user, "d": delivery.build(user, request), "created": True})
            return with_events(resp, _("User %(name)s was created.") % {"name": user.username}, usersChanged=True)
        messages.success(request, _("User %(name)s was created. It will be active on the server within a minute or two.") % {"name": user.username})
        return redirect("user_detail", pk=user.pk)
    template = "vpn/_create_sheet.html" if is_htmx(request) else "vpn/user_new.html"
    return render(request, template, create_ctx(form, info))


@login_required
def user_detail(request, pk):
    user = get_object_or_404(VPNUser, pk=pk)
    if user.status == S.DELETING:
        raise Http404
    info = ServerInfo.get()
    form = UserEditForm(request.POST or None, user=user, methods=methods_on(info))
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Changes saved."))
        return redirect("user_detail", pk=user.pk)
    link = delivery.customer_url(request, user)
    return render(request, "vpn/user_detail.html", {
        "form": form, "u": user, "info": info, "d": delivery.build(user, request),
        "chart": daily_series(user, 30), "link": link, "qr": qr_svg(link),
        "cert_off": user.has_cert and not info.has("cert"), "enable_cert": info.enable_command("cert"),
        "methods": set(methods_on(info)),
    })


def qr_svg(url):
    return mark_safe(segno.make(url, error="m").svg_inline(scale=4, border=2, dark="#111827", light="#ffffff", omitsize=True))


@login_required
def user_delivery(request, pk):
    """The delivery card. Opening it counts as "sent again" for a re-issued Android file."""
    user = get_object_or_404(VPNUser, pk=pk)
    if user.status == S.DELETING:
        raise Http404
    if user.android_file_changed:
        VPNUser.objects.filter(pk=user.pk).update(android_file_changed=False)
        user.refresh_from_db()
        user.android_file_changed = True  # still shown in this one render, so the admin sees why it matters
    if not is_htmx(request):
        return redirect(reverse("user_detail", args=[user.pk]) + "#delivery")
    ctx = {"u": user, "d": delivery.build(user, request), "created": False}
    if request.GET.get("part") == "card":  # the polling refresh while the Android file is still being made
        return render(request, "vpn/_delivery.html", ctx)
    return render(request, "vpn/_delivery_sheet.html", ctx)


@login_required
@require_POST
def user_token_regenerate(request, pk):
    user = get_object_or_404(VPNUser, pk=pk)
    VPNUser.objects.filter(pk=user.pk).update(token=generate_token())
    messages.success(request, _("A new link was made. The old link no longer works."))
    return redirect(reverse("user_detail", args=[user.pk]) + "#link")


@login_required
@require_POST
def user_delete(request, pk):
    user = get_object_or_404(VPNUser, pk=pk)
    VPNUser.objects.filter(pk=user.pk).update(status=S.DELETING)
    msg = _("User %(name)s is being deleted (their connection is cut too).") % {"name": user.username}
    if is_htmx(request) and request.POST.get("from") == "list":
        resp = render(request, "vpn/_user_list.html", list_context(request))
        return with_events(resp, msg)
    messages.success(request, msg)
    return redirect("dashboard")


@login_required
@require_POST
def user_quick(request, pk, action):
    """One-tap actions from the list: +30 days, more traffic, reset usage, enable/disable."""
    user = get_object_or_404(VPNUser, pk=pk)
    if user.status == S.DELETING:
        raise Http404
    now = timezone.now()
    msg = None
    level = "ok"
    if action == "extend30":
        if user.waiting_first_use:
            user.first_use_days += 30
            user.save(update_fields=["first_use_days", "updated_at"])
        else:
            base = user.expires_at if user.expires_at and user.expires_at > now else now
            user.expires_at = base + timedelta(days=30)
            if user.status == S.EXPIRED:
                user.refresh_from_db(fields=["used_bytes"])
                user.status = user.status_after_change()
            user.save(update_fields=["expires_at", "status", "updated_at"])
        msg = _("%(name)s was extended by 30 days.") % {"name": user.username}
    elif action in ("traffic10", "traffic50"):
        if user.traffic_limit is None:
            msg, level = _("%(name)s has unlimited traffic.") % {"name": user.username}, "warn"
        else:
            user.traffic_limit += (10 if action == "traffic10" else 50) * GB
            user.refresh_from_db(fields=["used_bytes"])
            if user.status == S.QUOTA:
                user.status = user.status_after_change()
            user.save(update_fields=["traffic_limit", "status", "updated_at"])
            msg = _("Traffic of %(name)s was increased.") % {"name": user.username}
    elif action == "reset_usage":
        user.used_bytes = 0
        if user.status == S.QUOTA:
            user.status = user.status_after_change()
        user.save(update_fields=["used_bytes", "status", "updated_at"])
        msg = _("Usage of %(name)s was reset.") % {"name": user.username}
    elif action == "toggle":
        if user.status == S.DISABLED:
            user.refresh_from_db(fields=["used_bytes"])
            user.status = user.status_after_change()
            msg = _("%(name)s was enabled.") % {"name": user.username}
        else:
            user.status = S.DISABLED
            msg = _("%(name)s was disabled.") % {"name": user.username}
        user.save(update_fields=["status", "updated_at"])
    else:
        raise Http404
    if is_htmx(request):
        return with_events(render(request, "vpn/_user_list.html", list_context(request)), msg, level)
    messages.success(request, msg)
    return redirect(request.POST.get("next") or "dashboard")


# ---------------------------------------------------------------- import a login that exists only on the server
@login_required
@require_POST
def unmanaged_import(request, pk):
    """Adopt a login that already exists on the server: no expiry, no limit, nothing to re-add on the server.
    When the panel already has a customer with that name but only the other login, the login is attached to them."""
    row = get_object_or_404(UnmanagedLogin, pk=pk)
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
            messages.error(request, _("A user named %(name)s already exists in the panel and has this login. Change or delete it first.") % {"name": row.name})
            return redirect("dashboard")
        row.delete()
    messages.success(request, _("%(name)s was added to the panel.") % {"name": row.name})
    return redirect("dashboard")


@login_required
def next_username(request):
    """The next free username for the configured prefix (plain text; the «Next» button on the create form uses it)."""
    ps = prefs.panel_settings()
    resp = HttpResponse(naming.next_username(ps.username_prefix, ps.username_digits), content_type="text/plain; charset=utf-8")
    resp["Cache-Control"] = "no-store"
    return resp


# ---------------------------------------------------------------- language
def _safe_next(request, fallback):
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return target
    return fallback


@require_POST
def set_language(request):
    """EN / فا switch of the admin area and the login page: saved for the signed-in admin and in a cookie."""
    lang = request.POST.get("language")
    if lang not in prefs.SUPPORTED_LANGUAGES:
        lang = prefs.DEFAULT_LANGUAGE
    response = redirect(_safe_next(request, reverse("dashboard") if request.user.is_authenticated else reverse("login")))
    response.set_cookie(prefs.LANG_COOKIE, lang, max_age=365 * 24 * 3600, samesite="Lax", secure=request.is_secure())
    if request.user.is_authenticated:
        AdminProfile.objects.update_or_create(user=request.user, defaults={"language": lang})
    return response


# ---------------------------------------------------------------- bulk create
@login_required
def bulk_create(request):
    info, ps = ServerInfo.get(), prefs.panel_settings()
    form = BulkCreateForm(request.POST or None, methods=methods_on(info), defaults=ps)
    if request.method == "POST" and form.is_valid():
        batch = secrets.token_hex(4)
        form.save(batch)
        return redirect("bulk_result", batch=batch)
    return render(request, "vpn/bulk_form.html", create_ctx(form, info))


def _batch_users(batch):
    if not re.fullmatch(r"[0-9a-f]{8}", batch):
        raise Http404
    users = list(VPNUser.objects.filter(batch=batch).exclude(status=S.DELETING).order_by("id"))
    if not users:
        raise Http404
    return users


def _batch_rows(request, users):
    rows = []
    for u in users:
        rows.append({
            "u": u, "link": delivery.customer_url(request, u),
            "p12_ready": u.has_cert and u.files_ready,
            "pending": (u.has_cert and not u.files_ready) or (u.has_eap and not u.eap_provisioned),
        })
    return rows


@login_required
def bulk_result(request, batch):
    users = _batch_users(batch)
    rows = _batch_rows(request, users)
    has_certs = any(u.has_cert for u in users)
    ctx = {
        "batch": batch, "rows": rows, "count": len(rows),
        "ready_p12": sum(1 for r in rows if r["p12_ready"]), "has_certs": has_certs,
        "pending": sum(1 for r in rows if r["pending"]),
        "all_text": "\n".join("%s  %s  %s" % (r["u"].username, r["u"].password or "-", r["link"]) for r in rows),
    }
    if is_htmx(request):
        return render(request, "vpn/_bulk_table.html", ctx)
    return render(request, "vpn/bulk_result.html", ctx)


@login_required
def bulk_csv(request, batch):
    users = _batch_users(batch)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["username", "password", "p12_password", "status_link", "status"])
    for r in _batch_rows(request, users):
        u = r["u"]
        writer.writerow([u.username, u.password if u.has_eap else "", u.p12_password if u.has_cert else "", r["link"],
                         "pending" if r["pending"] else u.status])
    resp = HttpResponse("\ufeff" + out.getvalue(), content_type="text/csv; charset=utf-8")  # BOM: Excel reads Persian notes right
    resp["Content-Disposition"] = 'attachment; filename="users-%s.csv"' % batch
    resp["Cache-Control"] = "no-store"
    return resp


@login_required
def bulk_zip(request, batch):
    users = _batch_users(batch)
    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for u in users:
            if u.has_cert and u.files_ready and SAFE_USERNAME.match(u.username):
                path = settings.CERTS_DIR / u.username / ("%s.p12" % u.username)
                if _inside(settings.CERTS_DIR, path) and path.is_file():
                    zf.write(str(path), "%s.p12" % u.username)
                    count += 1
    if not count:
        raise Http404
    resp = HttpResponse(buf.getvalue(), content_type="application/zip")
    resp["Content-Disposition"] = 'attachment; filename="android-files-%s.zip"' % batch
    resp["Cache-Control"] = "no-store"
    return resp


@login_required
def bulk_print(request, batch):
    users = _batch_users(batch)
    return render(request, "vpn/bulk_print.html", {"rows": _batch_rows(request, users), "batch": batch})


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
    managed = {u.username: u for u in VPNUser.objects.exclude(status=S.DELETING)}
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


@login_required
def live_page(request):
    info = ServerInfo.get()
    data = read_live()
    rows = live_rows(data)
    return render(request, "vpn/live.html", {
        "rows": rows, "live": data, "pool_used": len(rows), "pool_size": info.pool_size,
        "total_speed": sum(r["speed"] for r in rows),
    })


@login_required
@require_POST
def live_disconnect(request):
    """Only records the request; the root worker cuts the connection on its next cycle."""
    ike_id = request.POST.get("ike_id", "")
    started = request.POST.get("started", "0")
    if not (ike_id.isdigit() and len(ike_id) <= 18 and started.isdigit() and len(started) <= 12):
        raise Http404
    DisconnectRequest.objects.create(ike_id=ike_id, started=int(started))
    messages.success(request, _("Disconnect requested. It happens within a few seconds (at most one worker cycle)."))
    return redirect("psk" if request.POST.get("next") == "psk" else "live")


# ---------------------------------------------------------------- downloads
# Everything is served from PANEL_DATA_DIR only (copied there by the worker), by exact file name
# from a fixed list or from the user's own name: nothing taken from the request is used as a path.
CLIENT_FILES = {
    "ca.mobileconfig": "application/x-apple-aspen-config",
    "ca.pem": "application/x-pem-file",
    "ca.cer": "application/pkix-cert",
    "windows-setup.ps1": "text/plain; charset=utf-8",
}


def _inside(base, path):
    base = os.path.realpath(str(base))
    path = os.path.realpath(str(path))
    return path.startswith(base + os.sep)


def send_file(base, path, content_type):
    if not _inside(base, path) or not os.path.isfile(str(path)):
        raise Http404
    response = FileResponse(open(str(path), "rb"), as_attachment=True, filename=os.path.basename(str(path)), content_type=content_type)
    response["Cache-Control"] = "no-store"
    return response


@login_required
def client_download(request, filename):
    if filename not in CLIENT_FILES:
        raise Http404
    return send_file(settings.CLIENT_FILES_DIR, settings.CLIENT_FILES_DIR / filename, CLIENT_FILES[filename])


def p12_response(user, filename):
    """The user's CURRENT .p12 (only when it is valid and was copied)."""
    if user.status == S.DELETING or not user.has_cert or not user.files_ready or not SAFE_USERNAME.match(user.username):
        raise Http404
    if filename != "%s.p12" % user.username:
        raise Http404
    return send_file(settings.CERTS_DIR, settings.CERTS_DIR / user.username / filename, "application/x-pkcs12")


@login_required
def cert_download(request, pk, filename):
    user = get_object_or_404(VPNUser, pk=pk)
    response = p12_response(user, filename)
    if user.android_file_changed:  # the admin has the new file now
        VPNUser.objects.filter(pk=user.pk).update(android_file_changed=False)
    return response


# ---------------------------------------------------------------- shared key (PSK)
@login_required
def psk_page(request):
    info = ServerInfo.get()
    state = PSKState.get()
    rows = [r for r in live_rows(read_live()) if r["kind"] == "psk"]
    return render(request, "vpn/psk.html", {
        "psk": state, "server_address": info.address, "enabled": info.has("psk"),
        "enable_cmd": info.enable_command("psk"), "rows": rows,
    })


@login_required
@require_POST
def psk_regenerate(request):
    """Only sets a flag; the root worker makes the key."""
    if not ServerInfo.get().has("psk"):
        raise Http404
    PSKState.objects.filter(pk=PSKState.get().pk).update(regenerate_requested=True, last_error="")
    messages.success(request, _("A new key was requested. It will be made within a minute or two."))
    return redirect("psk")


# ---------------------------------------------------------------- settings
def current_panel_access(request):
    """Port / scheme the panel runs with now, from the process's own environment (not from root's files)."""
    env = dict(os.environ)
    cur = hostctl.current_access(env)
    host = request.get_host().split(":")[0] if request.get_host() else ""
    port = cur["port"] if env.get("PANEL_BIND") else (int(request.get_port()) if request.get_port().isdigit() else cur["port"])
    scheme = "https" if request.is_secure() else cur["scheme"]
    return {"port": port, "scheme": scheme, "host": host, "url": request.build_absolute_uri("/")}


@login_required
def settings_page(request):
    ps = prefs.panel_settings()
    access = current_panel_access(request)
    which = request.POST.get("form") if request.method == "POST" else ""
    account = AdminAccountForm(request.POST if which == "account" else None, admin=request.user)
    access_form = AccessForm(request.POST if which == "access" else None, current_port=access["port"],
                             initial={"port": access["port"], "address": access["host"] if access["host"] not in ("127.0.0.1", "localhost") else ""})
    defaults = DefaultsForm(request.POST if which == "defaults" else None, instance=PanelSettings.get())
    display = DisplayForm(request.POST if which == "display" else None, instance=PanelSettings.get())
    ratelimit = RateLimitForm(request.POST if which == "ratelimit" else None, instance=PanelSettings.get())

    if request.method == "POST":
        if which == "account" and account.is_valid():
            admin = account.save()
            update_session_auth_hash(request, admin)
            messages.success(request, _("Admin login details changed."))
            return redirect("settings")
        if which == "access" and access_form.is_valid():
            PanelRequest.objects.filter(state=PanelRequest.State.PENDING).delete()
            PanelRequest.objects.create(port=access_form.cleaned_data["port"], address=access_form.cleaned_data["address"])
            messages.success(request, _("Request saved. The worker applies it within a minute or two and the panel restarts."))
            return redirect("settings")
        if which == "defaults" and defaults.is_valid():
            defaults.save()
            prefs.invalidate()
            messages.success(request, _("New-user defaults saved."))
            return redirect("settings")
        if which == "ratelimit" and ratelimit.is_valid():
            ratelimit.save()
            prefs.invalidate()
            messages.success(request, _("Rate-limit settings saved. The worker applies them within a minute."))
            return redirect("settings")
        if which == "display" and display.is_valid():
            display.save()
            prefs.invalidate()
            messages.success(request, _("Display settings saved."))
            return redirect("settings")
    last_request = PanelRequest.objects.order_by("-id").first()
    return render(request, "vpn/settings.html", {
        "account": account, "access_form": access_form, "defaults": defaults, "display": display, "access": access, "ratelimit": ratelimit, "next_name": naming.next_username(ps.username_prefix, ps.username_digits),
        "last_request": last_request, "reserved": sorted(settings.PANEL_RESERVED_PORTS),
        "timezones": TIMEZONES, "ps": ps,
    })
