import csv
import io
import json
import os
import re
import secrets
import zipfile

import segno
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash, views as auth_views
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from . import delivery, hostctl, lockout, naming, prefs, services
from .services import (  # noqa: F401  (re-exported: older code and tests import them from here)
    FILTERS, METHOD_LABELS, daily_series, live_rows, local_today, methods_on, month_start, read_live, server_hints,
    top_users_this_month, worker_health,
)
from .forms import (
    TIMEZONES, AccessForm, AdminAccountForm, BulkCreateForm, DefaultsForm, DisplayForm, MessageForm, RateLimitForm, UserCreateForm, UserEditForm,
)
from .models import (
    USERNAME_PATTERN, AdminProfile, PanelRequest, PanelSettings, PSKState, ServerInfo, UnmanagedLogin, VPNUser,
)

S = VPNUser.Status
SAFE_USERNAME = re.compile(USERNAME_PATTERN)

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


def list_context(request):
    listed, current, q = services.filtered_users(request.GET.get("f") or request.POST.get("f") or "all",
                                                 request.GET.get("q") or request.POST.get("q") or "")
    return {"users": listed, "current": current, "q": q, "filters": [(k, FILTERS[k][0]) for k in services.filter_keys()]}


# ---------------------------------------------------------------- server status cards
def status_context():
    return services.status_snapshot()


@login_required
def status_partial(request):
    return render(request, "vpn/_status_cards.html", status_context())


# ---------------------------------------------------------------- dashboard / users
@login_required
def dashboard(request):
    info = ServerInfo.get()
    users = services.active_users()
    unmanaged = services.unmanaged_rows()
    state, health = worker_health()
    ctx = {
        "counts": services.dashboard_counts(), "worker": state, "health": health, "unmanaged": unmanaged, "hints": server_hints(info),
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
    if services.mark_android_file_sent(user):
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
    messages.success(request, services.regenerate_token(user))
    return redirect(reverse("user_detail", args=[user.pk]) + "#link")


@login_required
@require_POST
def user_delete(request, pk):
    user = get_object_or_404(VPNUser, pk=pk)
    msg = services.delete(user)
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
    level = "ok"
    try:
        if action == "extend30":
            msg = services.extend(user, 30)
        elif action in ("traffic10", "traffic50"):
            msg = services.add_traffic(user, 10 if action == "traffic10" else 50)
        elif action == "reset_usage":
            msg = services.reset_usage(user)
        elif action == "toggle":
            msg = services.toggle(user)
        else:
            raise Http404
    except services.ActionError as exc:
        msg, level = str(exc), "warn"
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
    try:
        messages.success(request, services.import_unmanaged(row))
    except services.ActionError as exc:
        messages.error(request, str(exc))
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
    try:
        messages.success(request, services.request_disconnect(request.POST.get("ike_id", ""), request.POST.get("started", "0")))
    except services.ActionError:
        raise Http404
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
    services.mark_android_file_sent(user)  # the admin has the new file now
    return response


@login_required
def setup_qr_png(request, pk):
    """The QR code of a user's setup link (/i/<token>) as a PNG to download and send."""
    from . import message

    user = get_object_or_404(VPNUser, pk=pk)
    url = message.setup_url(request, user, message.default_language(request))
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="png", scale=10, border=4)
    response = HttpResponse(buf.getvalue(), content_type="image/png")
    response["Content-Disposition"] = 'attachment; filename="setup-%s.png"' % (user.username if SAFE_USERNAME.match(user.username) else user.pk)
    response["Cache-Control"] = "no-store"
    return response


@login_required
def user_profile(request, pk, filename):
    """The admin's copy of a user's one-tap file (NAME.mobileconfig / NAME.sswan)."""
    from .views_public import profile_response

    user = get_object_or_404(VPNUser, pk=pk)
    if user.status == S.DELETING:
        raise Http404
    return profile_response(user, filename)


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
    try:
        messages.success(request, services.request_new_psk())
    except services.ActionError:
        raise Http404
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
    message = MessageForm(request.POST if which == "message" else None, instance=PanelSettings.get())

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
        if which == "message" and message.is_valid():
            message.save()
            prefs.invalidate()
            messages.success(request, _("Message settings saved."))
            return redirect("settings")
        if which == "display" and display.is_valid():
            display.save()
            prefs.invalidate()
            messages.success(request, _("Display settings saved."))
            return redirect("settings")
    last_request = PanelRequest.objects.order_by("-id").first()
    return render(request, "vpn/settings.html", {
        "account": account, "access_form": access_form, "defaults": defaults, "display": display, "access": access, "ratelimit": ratelimit, "message": message, "next_name": naming.next_username(ps.username_prefix, ps.username_digits),
        "last_request": last_request, "reserved": sorted(settings.PANEL_RESERVED_PORTS),
        "timezones": TIMEZONES, "ps": ps,
    })


# ---------------------------------------------------------------- login (legacy page) with the address lockout
class LockoutLoginView(auth_views.LoginView):
    template_name = "vpn/login.html"
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        left = lockout.locked_for(request)
        if left:
            form = self.get_form()
            form.errors.clear()
            form.add_error(None, _("Too many failed logins from this address. Try again in %(n)d minutes.") % {"n": max(1, (left + 59) // 60)})
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        if lockout.failed(self.request):
            form.add_error(None, _("Too many failed logins from this address. Try again in %(n)d minutes.") % {"n": max(1, (settings.LOGIN_LOCK_SECONDS + 59) // 60)})
        return super().form_invalid(form)

    def form_valid(self, form):
        lockout.succeeded(self.request)
        return super().form_valid(form)
