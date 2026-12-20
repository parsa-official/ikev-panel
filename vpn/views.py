import json
import os
import re
import time
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q, Sum
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import UserCreateForm, UserEditForm
from .models import (
    USERNAME_PATTERN, DisconnectRequest, PSKState, ServerInfo, UnmanagedLogin, VPNUser, WorkerState,
)

S = VPNUser.Status
SAFE_USERNAME = re.compile(USERNAME_PATTERN)

FILTERS = {
    "all": ("همه", Q()),
    "eap": ("رمز", Q(auth_type=VPNUser.AuthType.EAP)),
    "cert": ("گواهی", Q(auth_type=VPNUser.AuthType.CERT)),
    "active": ("فعال", Q(status=S.ACTIVE)),
    "online": ("آنلاین", Q(online__gt=0)),
    "expired": ("منقضی", Q(status=S.EXPIRED)),
    "quota": ("حجم تمام", Q(status=S.QUOTA)),
    "disabled": ("غیرفعال", Q(status=S.DISABLED)),
    "soon": ("نزدیک انقضا", Q(status=S.ACTIVE, expires_at__isnull=False)),  # narrowed below
}

METHOD_LABELS = {"eap": "رمز", "cert": "گواهی", "psk": "PSK", "other": "ناشناس"}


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
    labels = (("eap", "نام کاربری و رمز"), ("cert", "گواهی"), ("psk", "کلید مشترک (PSK)"))
    return [{"label": label, "command": info.enable_command(m)} for m, label in labels if info.known and not info.has(m)]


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

    # A tab per method, but only for methods that are on (or that existing users still use).
    present = set(users.values_list("auth_type", flat=True))
    hidden = {m for m in ("eap", "cert") if not info.has(m) and m not in present}
    filters = [(k, v[0]) for k, v in FILTERS.items() if k not in hidden]

    current = request.GET.get("f", "all")
    if current not in FILTERS:
        current = "all"
    listed = users.filter(FILTERS[current][1])
    if current == "soon":
        listed = listed.filter(expires_at__lte=timezone.now() + timedelta(days=3))
    q = request.GET.get("q", "").strip()
    if q:
        listed = listed.filter(Q(username__icontains=q) | Q(note__icontains=q))

    taken = {n.lower() for n in VPNUser.objects.values_list("username", flat=True)}
    unmanaged = [
        {"row": row, "conflict": row.name.lower() in taken}
        for row in UnmanagedLogin.objects.all()
    ]

    state, health = worker_health()
    return render(request, "vpn/dashboard.html", {
        "counts": counts,
        "users": listed,
        "filters": filters,
        "current": current,
        "q": q,
        "worker": state,
        "health": health,
        "unmanaged": unmanaged,
        "hints": server_hints(info),
    })


@login_required
def user_create(request):
    info = ServerInfo.get()
    methods = [m for m in ("eap", "cert") if info.has(m)]
    form = UserCreateForm(request.POST or None, methods=methods)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        messages.success(request, "یوزر %s ساخته شد. تا یکی دو دقیقه‌ی دیگه روی سرور فعال می‌شه." % user.username)
        return redirect("user_detail", pk=user.pk)
    return render(request, "vpn/user_form.html", {
        "form": form,
        "creating": True,
        "hints": [h for h in server_hints(info) if h["label"] != "کلید مشترک (PSK)"],
        "no_methods": not methods,
    })


@login_required
def user_detail(request, pk):
    user = get_object_or_404(VPNUser, pk=pk)
    if user.status == S.DELETING:
        raise Http404
    info = ServerInfo.get()
    form = UserEditForm(request.POST or None, user=user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "تغییرات ذخیره شد.")
        return redirect("user_detail", pk=user.pk)
    return render(request, "vpn/user_form.html", {
        "form": form,
        "creating": False,
        "u": user,
        "server_address": info.address,
        "cert_files": cert_files_for(user),
        "client_files": client_files_available(info),
        "cert_off": user.is_cert and not info.has("cert"),
        "enable_cert": info.enable_command("cert"),
    })


@login_required
@require_POST
def user_delete(request, pk):
    user = get_object_or_404(VPNUser, pk=pk)
    VPNUser.objects.filter(pk=user.pk).update(status=S.DELETING)
    messages.success(request, "یوزر %s حذف می‌شه (اتصالش هم قطع می‌شه)." % user.username)
    return redirect("dashboard")


@login_required
@require_POST
def user_extend(request, pk):
    """Quick +30 days from the list: counts from today if already expired, else from the current end."""
    user = get_object_or_404(VPNUser, pk=pk)
    if user.status == S.DELETING:
        raise Http404
    now = timezone.now()
    base = user.expires_at if user.expires_at and user.expires_at > now else now
    user.expires_at = base + timedelta(days=30)
    if user.status == S.EXPIRED:
        user.refresh_from_db(fields=["used_bytes"])
        user.status = user.status_after_change()
    user.save(update_fields=["expires_at", "status", "updated_at"])
    messages.success(request, "%s سی روز تمدید شد." % user.username)
    return redirect(request.POST.get("next") or "dashboard")


@login_required
@require_POST
def unmanaged_import(request, pk):
    """Adopt a login that already exists on the server: no expiry, no limit, nothing to re-add on the server."""
    row = get_object_or_404(UnmanagedLogin, pk=pk)
    if VPNUser.objects.filter(username__iexact=row.name).exists():
        messages.error(request, "یوزری با نام %s توی پنل هست. اول اون رو عوض یا حذف کن." % row.name)
        return redirect("dashboard")
    is_cert = row.kind == VPNUser.AuthType.CERT
    with transaction.atomic():
        VPNUser.objects.create(
            username=row.name,
            auth_type=row.kind,
            password="" if is_cert else row.password,
            synced_password="" if is_cert else row.password,
            p12_password=row.password if is_cert else "",
            provisioned=True,  # it is already on the server
            status=S.ACTIVE,
        )
        row.delete()
    messages.success(request, "%s به پنل اضافه شد." % row.name)
    return redirect("dashboard")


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
    managed = {(u.auth_type, u.username): u for u in VPNUser.objects.exclude(status=S.DELETING)}
    tz = timezone.get_current_timezone()
    rows = []
    for s in data["sessions"]:
        kind = s["kind"]
        if kind == "psk":
            login = "PSK"
        elif s["login"]:
            login = s["login"]
        else:
            login = "ناشناس"
        rows.append({
            "ike_id": s["ike_id"],
            "kind": kind,
            "method": METHOD_LABELS.get(kind, METHOD_LABELS["other"]),
            "login": login,
            "user": managed.get((kind, s["login"])),
            "remote_host": s["remote_host"],
            "virtual_ip": s["virtual_ip"],
            "started": s["started"],
            "since": datetime.fromtimestamp(s["started"], tz),
            "bytes": s["bytes"],
            "speed": s["speed"],
        })
    rows.sort(key=lambda r: r["started"], reverse=True)
    return rows


@login_required
def live_page(request):
    info = ServerInfo.get()
    data = read_live()
    rows = live_rows(data)
    return render(request, "vpn/live.html", {
        "rows": rows,
        "live": data,
        "pool_used": len(rows),
        "pool_size": info.pool_size,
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
    messages.success(request, "درخواست قطع اتصال ثبت شد. تا چند ثانیه‌ی دیگه (حداکثر یه چرخه‌ی worker) قطع می‌شه.")
    return redirect("psk" if request.POST.get("next") == "psk" else "live")


# ---------------------------------------------------------------- downloads
# Everything is served from PANEL_DATA_DIR only (copied there by the worker), by exact file name
# from a fixed list or from the user's own name: nothing taken from the request is used as a path.
CLIENT_FILES = {
    "ca.mobileconfig": ("آیفون / آیپد / مک", "application/x-apple-aspen-config", True),
    "ca.pem": ("اندروید", "application/x-pem-file", True),
    "ca.cer": ("ویندوز", "application/pkix-cert", True),
    "windows-setup.ps1": ("ویندوز: نصب خودکار", "text/plain; charset=utf-8", False),
}


def _inside(base, path):
    base = os.path.realpath(str(base))
    path = os.path.realpath(str(path))
    return path.startswith(base + os.sep)


def _send(base, path, content_type):
    if not _inside(base, path) or not os.path.isfile(str(path)):
        raise Http404
    response = FileResponse(open(str(path), "rb"), as_attachment=True, filename=os.path.basename(str(path)), content_type=content_type)
    response["Cache-Control"] = "no-store"
    return response


def client_files_available(info):
    """The CA files each device needs once. Only a server with its own CA needs them (Let's Encrypt is trusted already)."""
    if not info.own_ca:
        return []
    return [
        {"name": name, "label": label, "is_ca": is_ca}
        for name, (label, _type, is_ca) in CLIENT_FILES.items()
        if (settings.CLIENT_FILES_DIR / name).is_file()
    ]


def cert_files_for(user):
    if not user.is_cert or not user.files_ready or not SAFE_USERNAME.match(user.username):
        return []
    name = "%s.p12" % user.username
    return [{"name": name}] if (settings.CERTS_DIR / user.username / name).is_file() else []


@login_required
def client_download(request, filename):
    if filename not in CLIENT_FILES:
        raise Http404
    return _send(settings.CLIENT_FILES_DIR, settings.CLIENT_FILES_DIR / filename, CLIENT_FILES[filename][1])


@login_required
def cert_download(request, pk, filename):
    user = get_object_or_404(VPNUser, pk=pk, auth_type=VPNUser.AuthType.CERT)
    if user.status == S.DELETING or not user.files_ready or not SAFE_USERNAME.match(user.username):
        raise Http404
    if filename != "%s.p12" % user.username:
        raise Http404
    return _send(settings.CERTS_DIR, settings.CERTS_DIR / user.username / filename, "application/x-pkcs12")


# ---------------------------------------------------------------- shared key (PSK)
@login_required
def psk_page(request):
    info = ServerInfo.get()
    state = PSKState.get()
    rows = [r for r in live_rows(read_live()) if r["kind"] == "psk"]
    return render(request, "vpn/psk.html", {
        "psk": state,
        "server_address": info.address,
        "enabled": info.has("psk"),
        "enable_cmd": info.enable_command("psk"),
        "rows": rows,
    })


@login_required
@require_POST
def psk_regenerate(request):
    """Only sets a flag; the root worker makes the key."""
    if not ServerInfo.get().has("psk"):
        raise Http404
    PSKState.objects.filter(pk=PSKState.get().pk).update(regenerate_requested=True, last_error="")
    messages.success(request, "درخواست ساخت کلید جدید ثبت شد. تا یکی دو دقیقه‌ی دیگه ساخته می‌شه.")
    return redirect("psk")
