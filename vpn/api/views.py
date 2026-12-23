"""The admin JSON API (/api/) used by the Vue admin app.

Session login and CSRF like the pages (no tokens). The web app only writes rows; the root worker applies them.
Input is validated by the same Django forms as the legacy pages.
"""
from __future__ import annotations

import secrets

from django.conf import settings
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout, update_session_auth_hash
from django.db.models import Case, F, Value, When
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.csrf import ensure_csrf_cookie
from django.utils.decorators import method_decorator
from rest_framework import status
from rest_framework.authentication import CSRFCheck
from rest_framework.decorators import api_view
from rest_framework.exceptions import NotAuthenticated, PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView, exception_handler as drf_exception_handler

from .. import lockout, naming, prefs, services
from ..forms import (
    TIMEZONES, AccessForm, AdminAccountForm, BulkCreateForm, DefaultsForm, DisplayForm, MessageForm, RateLimitForm, SetupPageForm, UserCreateForm,
    UserEditForm, default_login_for,
)
from ..models import AdminProfile, PanelRequest, PanelSettings, PSKState, ServerInfo, UnmanagedLogin, VPNUser
from .serializers import (
    UserSerializer, chart, delivery_payload, edit_initial, form_errors, live_row, panel_settings_payload, qr_svg, server_payload,
    user_secrets,
)

S = VPNUser.Status
# the Online column: active users first (by how many devices are online), then the inactive ones, either direction
_INACTIVE_LAST = Case(When(status=S.ACTIVE, then=Value(0)), default=Value(1)).asc()
ORDERINGS = {
    "username": "username", "-username": "-username", "created": "created_at", "-created": "-created_at",
    "used": "used_bytes", "-used": "-used_bytes", "expires": F("expires_at").asc(nulls_last=True),
    "-expires": F("expires_at").desc(nulls_last=True), "online": (_INACTIVE_LAST, "online"), "-online": (_INACTIVE_LAST, "-online"), "status": "status", "-status": "-status",
}
MAX_PAGE = 200


def exception_handler(exc, context):
    """401 (not 403) for "not logged in", so the app knows to show the login page."""
    response = drf_exception_handler(exc, context)
    if response is not None and isinstance(exc, NotAuthenticated):
        response.status_code = status.HTTP_401_UNAUTHORIZED
        response.data = {"detail": str(exc.detail), "code": "not_authenticated"}
    return response


def enforce_csrf(request):
    """DRF checks CSRF only for logged-in sessions; login / language must be protected as well."""
    check = CSRFCheck(lambda req: None)
    django_request = request._request
    check.process_request(django_request)
    reason = check.process_view(django_request, None, (), {})
    if reason:
        raise PermissionDenied("CSRF Failed: %s" % reason)


def ok(message="", **data):
    if message:
        data["message"] = message
    return Response(data)


def invalid(form_or_errors, message=None):
    errors = form_or_errors if isinstance(form_or_errors, dict) else form_errors(form_or_errors)
    body = {"errors": errors}
    body["detail"] = message or _("Please correct the errors below.")
    return Response(body, status=status.HTTP_400_BAD_REQUEST)


def refused(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({"detail": message}, status=code)


def get_user(pk):
    user = get_object_or_404(VPNUser, pk=pk)
    if user.status == S.DELETING:
        raise Http404
    return user


def data_of(request):
    return request.data if isinstance(request.data, dict) else {}


# ---------------------------------------------------------------- session
def session_payload(request):
    user = request.user
    lang = getattr(request, "LANGUAGE_CODE", prefs.DEFAULT_LANGUAGE)
    return {"authenticated": bool(user.is_authenticated), "username": user.get_username() if user.is_authenticated else "",
            "language": lang, "version": settings.PANEL_VERSION}


@method_decorator(ensure_csrf_cookie, name="dispatch")
class SessionView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        return Response(session_payload(request))


@method_decorator(ensure_csrf_cookie, name="dispatch")
class LoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        enforce_csrf(request)
        left = lockout.locked_for(request._request)
        if left:
            return self._locked(left)
        data = data_of(request)
        username, password = str(data.get("username", ""))[:150], str(data.get("password", ""))[:256]
        user = authenticate(request._request, username=username, password=password) if username and password else None
        if user is None or not user.is_active:
            locked = lockout.failed(request._request)
            if locked:
                return self._locked(locked)
            return refused(_("Wrong username or password."), status.HTTP_400_BAD_REQUEST)
        lockout.succeeded(request._request)
        auth_login(request._request, user)
        request.user = user
        saved = AdminProfile.objects.filter(user=user).values_list("language", flat=True).first()
        payload = session_payload(request)
        if saved in prefs.SUPPORTED_LANGUAGES:
            payload["language"] = saved
        return Response(payload)

    @staticmethod
    def _locked(seconds):
        minutes = max(1, (seconds + 59) // 60)
        resp = Response({"detail": _("Too many failed logins from this address. Try again in %(n)d minutes.") % {"n": minutes},
                         "code": "locked", "retry_after": seconds}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        resp["Retry-After"] = str(seconds)
        return resp


class LogoutView(APIView):
    def post(self, request):
        auth_logout(request._request)
        return Response({"authenticated": False})


class LanguageView(APIView):
    """EN / فا: saved for the signed-in admin and in a cookie (the login page uses the cookie)."""

    permission_classes = [AllowAny]

    def post(self, request):
        enforce_csrf(request)
        lang = data_of(request).get("language")
        if lang not in prefs.SUPPORTED_LANGUAGES:
            return refused(_("Unknown language."))
        resp = Response({"language": lang})
        resp.set_cookie(prefs.LANG_COOKIE, lang, max_age=365 * 24 * 3600, samesite="Lax", secure=request.is_secure())
        if request.user.is_authenticated:
            AdminProfile.objects.update_or_create(user=request.user, defaults={"language": lang})
        return resp


# ---------------------------------------------------------------- what the app needs to know
@api_view(["GET"])
def meta(request):
    info = ServerInfo.get()
    ps = prefs.panel_settings()
    state, health = services.worker_health()
    methods = services.methods_on(info)
    return Response({
        "version": settings.PANEL_VERSION,
        "username": request.user.get_username(),
        "language": getattr(request, "LANGUAGE_CODE", prefs.DEFAULT_LANGUAGE),
        "server": server_payload(info),
        "settings": dict(panel_settings_payload(ps), login_default=default_login_for(ps, methods)),
        "create_methods": methods,
        "hints": services.server_hints(info),
        "worker": {"health": health, "last_run": state.last_run, "last_ok": state.last_ok, "last_error": state.last_error,
                   "cycle_ms": state.cycle_ms},
        "filters": [{"key": k, "label": str(services.FILTERS[k][0])} for k in services.filter_keys(info)],
    })


@api_view(["GET"])
def stats(request):
    snap = services.status_snapshot()
    info = snap["info"]
    return Response({
        "system": snap["s"], "levels": snap["levels"], "vpn_online": snap["vpn_online"],
        "strongswan_active": info.strongswan_active, "counts": services.dashboard_counts(),
        "worker": services.worker_health()[1],
    })


@api_view(["GET"])
def dashboard(request):
    users = services.active_users()
    state, health = services.worker_health()
    return Response({
        "counts": services.dashboard_counts(),
        "unmanaged": [{"id": r["row"].pk, "name": r["row"].name, "kind": r["row"].kind, "online": getattr(r["row"], "online", 0),
                       "conflict": r["conflict"], "merge": r["merge"]} for r in services.unmanaged_rows()],
        "hints": services.server_hints(),
        "chart": chart(None, 30),
        "top": services.top_users_this_month(),
        "online_now": UserSerializer(users.filter(online__gt=0).order_by("-last_seen")[:6], many=True).data,
        "worker": {"health": health, "last_run": state.last_run, "last_error": state.last_error, "unmanaged_online": state.unmanaged_online},
    })


@api_view(["POST"])
def unmanaged_import(request, pk):
    row = get_object_or_404(UnmanagedLogin, pk=pk)
    try:
        return ok(services.import_unmanaged(row))
    except services.ActionError as exc:
        return refused(str(exc), status.HTTP_409_CONFLICT)


# ---------------------------------------------------------------- users
class UsersView(APIView):
    def get(self, request):
        listed, current, q = services.filtered_users(request.query_params.get("f", "all"), request.query_params.get("q", ""))
        order = ORDERINGS.get(request.query_params.get("ordering", ""), "-created_at")
        listed = listed.order_by(*(order if isinstance(order, tuple) else (order,)), "-id")
        try:
            page = max(1, int(request.query_params.get("page", 1)))
            size = min(MAX_PAGE, max(1, int(request.query_params.get("page_size", 25))))
        except ValueError:
            page, size = 1, 25
        total = listed.count()
        rows = listed[(page - 1) * size: page * size]
        counts = {}
        for key in services.filter_keys():
            counts[key] = services.filtered_users(key, q)[0].count()
        return Response({"count": total, "page": page, "page_size": size, "filter": current, "q": q,
                         "results": UserSerializer(rows, many=True).data, "filter_counts": counts})

    def post(self, request):
        info, ps = ServerInfo.get(), prefs.panel_settings()
        form = UserCreateForm(data_of(request), methods=services.methods_on(info), defaults=ps)
        if not form.is_valid():
            return invalid(form)
        user = form.save()
        payload = delivery_payload(user, request._request)
        payload["message_toast"] = _("User %(name)s was created.") % {"name": user.username}
        return Response(payload, status=status.HTTP_201_CREATED)


@api_view(["GET"])
def next_username(request):
    ps = prefs.panel_settings()
    return Response({"username": naming.next_username(ps.username_prefix, ps.username_digits)})


class UserView(APIView):
    def get(self, request, pk):
        user = get_user(pk)
        info = ServerInfo.get()
        form = UserEditForm(user=user, methods=services.methods_on(info))
        data = services.read_live()
        sessions = [live_row(r) for r in services.live_rows(data) if r["raw_login"] == user.username and r["kind"] in ("eap", "cert")]
        return Response({
            "user": UserSerializer(user).data, "secrets": user_secrets(user), "initial": edit_initial(form),
            "chart": chart(user, 30), "sessions": sessions, "cert_off": user.has_cert and not info.has("cert"),
            "enable_cert": info.enable_command("cert"), "methods": services.methods_on(info),
        })

    def put(self, request, pk):
        user = get_user(pk)
        form = UserEditForm(data_of(request), user=user, methods=services.methods_on())
        if not form.is_valid():
            return invalid(form)
        form.save()
        user.refresh_from_db()
        return ok(_("Changes saved."), user=UserSerializer(user).data, secrets=user_secrets(user))

    def delete(self, request, pk):
        return ok(services.delete(get_user(pk)))


@api_view(["POST"])
def user_action(request, pk):
    """extend {days}, traffic {gb}, reset_usage, enable, disable, regenerate_link / shorten_link (a new short token),
    add_cert (add the Android file login next to the password login)."""
    user = get_user(pk)
    data = data_of(request)
    action = data.get("action")
    try:
        if action == "extend":
            msg = services.extend(user, data.get("days", 30))
        elif action == "traffic":
            msg = services.add_traffic(user, data.get("gb", 10))
        elif action == "reset_usage":
            msg = services.reset_usage(user)
        elif action in ("enable", "disable"):
            msg = services.set_enabled(user, action == "enable")
        elif action in ("regenerate_link", "shorten_link"):
            msg = services.regenerate_token(user)
        elif action == "add_cert":
            msg = services.add_cert_login(user)
        else:
            return refused(_("Unknown action."))
    except services.ActionError as exc:
        return refused(str(exc))
    user.refresh_from_db()
    return ok(msg, user=UserSerializer(user).data)


@api_view(["POST"])
def users_bulk_action(request):
    data = data_of(request)
    ids = data.get("ids")
    if not isinstance(ids, list) or not ids or len(ids) > 1000 or not all(isinstance(i, int) for i in ids):
        return refused(_("Choose at least one user."))
    users = list(services.active_users().filter(pk__in=ids))
    try:
        done, skipped = services.bulk_action(users, data.get("action"), data.get("days"), data.get("gb"))
    except services.ActionError as exc:
        return refused(str(exc))
    msg = _("Done for %(n)d users.") % {"n": done}
    if skipped:
        msg += " " + _("Skipped %(n)d: %(why)s") % {"n": len(skipped), "why": skipped[0]}
    return ok(msg, done=done, skipped=len(skipped))


@api_view(["GET"])
def user_delivery(request, pk):
    """The delivery card. Opening it counts as "sent again" for a re-issued Android file."""
    user = get_user(pk)
    changed = services.mark_android_file_sent(user)
    payload = delivery_payload(user, request._request)
    if changed:
        for tab in payload["tabs"]:
            if tab["key"] == "android":
                tab["changed"] = True
    return Response(payload)


# ---------------------------------------------------------------- bulk create
class BulkCreateView(APIView):
    def get(self, request):
        """Starting values of the form."""
        ps = prefs.panel_settings()
        form = BulkCreateForm(methods=services.methods_on(), defaults=ps)
        return Response({k: form.initial.get(k) for k in ("prefix", "padding", "start")} | {"count": 10})

    def post(self, request):
        ps = prefs.panel_settings()
        form = BulkCreateForm(data_of(request), methods=services.methods_on(), defaults=ps)
        if not form.is_valid():
            return invalid(form)
        batch = secrets.token_hex(4)
        users = form.save(batch)
        return Response({"batch": batch, "count": len(users),
                         "message": _("%(n)d users were created.") % {"n": len(users)}}, status=status.HTTP_201_CREATED)


@api_view(["GET"])
def batch(request, batch):
    from ..views import _batch_rows, _batch_users

    users = _batch_users(batch)
    rows = _batch_rows(request._request, users)
    out = [{"id": r["u"].pk, "username": r["u"].username, "has_eap": r["u"].has_eap, "has_cert": r["u"].has_cert,
            "password": r["u"].password if r["u"].has_eap else "", "p12_password": r["u"].p12_password if r["u"].has_cert else "",
            "link": r["link"], "p12_ready": r["p12_ready"], "pending": r["pending"], "status": r["u"].status,
            "status_label": r["u"].get_status_display()} for r in rows]
    return Response({
        "batch": batch, "rows": out, "count": len(out), "pending": sum(1 for r in out if r["pending"]),
        "ready_p12": sum(1 for r in out if r["p12_ready"]), "has_certs": any(r["has_cert"] for r in out),
        "all_text": "\n".join("%s  %s  %s" % (r["username"], r["password"] or "-", r["link"]) for r in out),
    })


# ---------------------------------------------------------------- live / PSK
@api_view(["GET"])
def live(request):
    info = ServerInfo.get()
    data = services.read_live()
    rows = [live_row(r) for r in services.live_rows(data)]
    return Response({"rows": rows, "pool_used": len(rows), "pool_size": info.pool_size, "total_speed": sum(r["speed"] for r in rows),
                     "available": data is not None, "stale": bool(data and data.get("stale")), "updated": data.get("updated") if data else None})


@api_view(["POST"])
def live_disconnect(request):
    data = data_of(request)
    try:
        return ok(services.request_disconnect(data.get("ike_id", ""), data.get("started", "")))
    except services.ActionError as exc:
        return refused(str(exc))


class PSKView(APIView):
    def get(self, request):
        info = ServerInfo.get()
        state = PSKState.get()
        rows = [live_row(r) for r in services.live_rows(services.read_live()) if r["kind"] == "psk"]
        return Response({"enabled": info.has("psk"), "key": state.key, "changed_at": state.changed_at,
                         "requested": state.regenerate_requested, "last_error": state.last_error, "server": info.address,
                         "enable_cmd": info.enable_command("psk"), "rows": rows})

    def post(self, request):
        try:
            return ok(services.request_new_psk())
        except services.ActionError as exc:
            return refused(str(exc))


# ---------------------------------------------------------------- settings
def current_access(request):
    from ..views import current_panel_access

    return current_panel_access(request._request)


class SettingsView(APIView):
    FORMS = {"defaults": DefaultsForm, "message": MessageForm, "ratelimit": RateLimitForm, "display": DisplayForm, "setup": SetupPageForm}
    MESSAGES = {
        "defaults": gettext_lazy("New-user defaults saved."), "message": gettext_lazy("Message settings saved."),
        "setup": gettext_lazy("Setup page settings saved."),
        "ratelimit": gettext_lazy("Rate-limit settings saved. The worker applies them within a minute."),
        "display": gettext_lazy("Display settings saved."),
    }

    def get(self, request):
        ps = prefs.panel_settings()
        last = PanelRequest.objects.order_by("-id").first()
        return Response({
            "account": {"username": request.user.get_username()},
            "access": current_access(request),
            "last_request": None if last is None else {"state": last.state, "state_label": last.get_state_display(), "message": last.message,
                                                       "port": last.port, "address": last.address, "created_at": last.created_at},
            "reserved_ports": sorted(settings.PANEL_RESERVED_PORTS),
            "values": panel_settings_payload(ps) | {"days_presets": ps.days_presets, "gb_presets": ps.gb_presets},
            "next_name": naming.next_username(ps.username_prefix, ps.username_digits),
            "timezones": TIMEZONES,
            "ike_limit": {"state": ServerInfo.get().ike_limit_state, "error": ServerInfo.get().ike_limit_error},
        })

    def post(self, request, section):
        data = data_of(request)
        if section == "account":
            form = AdminAccountForm(data, admin=request.user)
            if not form.is_valid():
                return invalid(form)
            admin = form.save()
            update_session_auth_hash(request._request, admin)
            return ok(_("Admin login details changed."), username=admin.get_username())
        if section == "access":
            access = current_access(request)
            form = AccessForm(data, current_port=access["port"])
            if not form.is_valid():
                return invalid(form)
            PanelRequest.objects.filter(state=PanelRequest.State.PENDING).delete()
            PanelRequest.objects.create(port=form.cleaned_data["port"], address=form.cleaned_data["address"])
            return ok(_("Request saved. The worker applies it within a minute or two and the panel restarts."))
        form_class = self.FORMS.get(section)
        if form_class is None:
            raise Http404
        instance = PanelSettings.get()
        merged = {name: (form_class(instance=instance).initial.get(name)) for name in form_class.base_fields}
        merged.update(data)  # a partial save keeps the other values of this section
        form = form_class(merged, instance=instance)
        if not form.is_valid():
            return invalid(form)
        form.save()
        prefs.invalidate()
        return ok(str(self.MESSAGES[section]), values=panel_settings_payload(PanelSettings.get()))


@api_view(["GET"])
def user_message(request, pk):
    """The copy message of one user, independent of the panel's language (also for a Telegram bot):
    ?lang=en|fa (default: the "Default message language" setting), ?format=telegram|plain|html (default: all three)."""
    from .. import message

    user = get_user(pk)
    lang = request.query_params.get("lang") or message.default_language(request._request)
    if lang not in message.LANGUAGES:
        return refused(_("Unknown language."))
    fmt = request.query_params.get("format")
    if fmt and fmt not in message.FORMATS:
        return refused(_("Unknown format."))
    data = message.all_formats(user, request._request, lang)
    if fmt:
        return Response({"language": lang, "format": fmt, "text": data[fmt], "structure": data["structure"]})
    return Response(data)


@api_view(["GET"])
def qr(request, pk):
    from .. import delivery

    user = get_user(pk)
    return Response({"svg": qr_svg(delivery.customer_url(request._request, user))})

