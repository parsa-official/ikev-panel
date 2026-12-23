"""JSON shapes of the admin API. Validation of what the admin sends is done by the same Django forms the legacy pages use
(vpn.forms), so both interfaces accept and refuse exactly the same input."""
from __future__ import annotations

import segno
from django.urls import reverse
from rest_framework import serializers

from .. import delivery, prefs, services
from ..forms import choice_from_user
from ..models import SHORT_TOKEN_LENGTH, ServerInfo, VPNUser

S = VPNUser.Status


def form_errors(form):
    """{field: [messages]} (field "__all__" for form-wide errors)."""
    return {name: [e["message"] for e in errs] for name, errs in form.errors.get_json_data().items()}


def split_numbers(value):
    return [int(p) for p in (value or "").split(",") if p.strip().isdigit()]


class UserSerializer(serializers.ModelSerializer):
    """A row of the users list (and the top of the user page)."""

    status_label = serializers.CharField(source="get_status_display")
    reset_label = serializers.CharField(source="get_reset_interval_display")
    in_sync = serializers.BooleanField()
    waiting_first_use = serializers.BooleanField()
    days_left = serializers.IntegerField(allow_null=True)
    time_percent = serializers.IntegerField(allow_null=True)
    usage_percent = serializers.IntegerField(allow_null=True)
    remaining_bytes = serializers.IntegerField(allow_null=True)
    login_type = serializers.SerializerMethodField()
    cert_pending = serializers.SerializerMethodField()
    short_link = serializers.SerializerMethodField()

    class Meta:
        model = VPNUser
        fields = [
            "id", "username", "note", "has_eap", "has_cert", "login_type", "status", "status_label", "online", "max_devices",
            "used_bytes", "traffic_limit", "usage_percent", "remaining_bytes", "expires_at", "days_left", "time_percent",
            "waiting_first_use", "first_use_days", "reset_interval", "reset_label", "next_reset_at", "in_sync", "eap_provisioned",
            "cert_provisioned", "files_ready", "android_file_changed", "cert_pending", "last_seen", "last_error", "created_at", "batch",
            "short_link",
        ]

    def get_login_type(self, u):
        return choice_from_user(u)

    def get_short_link(self, u):
        """False for a link made before v2.1 (43 characters); «Shorten link» issues a short one."""
        return len(u.token) <= SHORT_TOKEN_LENGTH

    def get_cert_pending(self, u):
        return u.has_cert and not (u.files_ready and u.cert_provisioned)


def user_secrets(u):
    return {"password": u.password if u.has_eap else "", "p12_password": u.p12_password if u.has_cert else ""}


def edit_initial(form):
    """The values the edit form starts with (JSON-safe)."""
    out = {}
    for name in form.fields:
        value = form.initial.get(name)
        if value is not None and not isinstance(value, (bool, int, str)):
            value = float(value)  # Decimal GB
        out[name] = value
    out.setdefault("reset_usage", False)
    return out


def chart(user=None, days=30):
    series = services.daily_series(user, days)
    return {"days": [{"date": b["day"].isoformat(), "bytes": b["bytes"]} for b in series["bars"]],
            "total": series["total"], "peak": series["peak"]}


def qr_svg(url):
    return segno.make(url, error="m").svg_inline(scale=4, border=2, dark="#111827", light="#ffffff", omitsize=True)


def delivery_payload(user, request):
    d = delivery.build(user, request)
    tabs = []
    for t in d["tabs"]:
        tab = {k: t.get(k) for k in ("key", "title", "short", "icon", "fields", "files", "sections", "text", "profile", "profile_steps",
                                     "sswan", "changed", "pending", "pending_text")}
        tab["files"] = tab["files"] or []
        tab["fields"] = tab["fields"] or []
        tab["sections"] = tab["sections"] or []
        tabs.append(tab)
    from .. import message

    messages = {lang: message.all_formats(user, request, lang) for lang in message.LANGUAGES}
    default_lang = message.default_language(request)
    return {
        "user": UserSerializer(user).data,
        "tabs": tabs,
        "message": messages[default_lang]["telegram"],
        "messages": messages,  # {en|fa: {telegram, plain, html, structure}}: the card switches language without a request
        "message_language": default_lang,
        "message_language_setting": prefs.panel_settings().message_language,
        "link": d["link"],
        # the setup page (/i/<token>) in the message's default language: what the QR code opens
        "setup_link": message.setup_url(request, user, default_lang),
        "setup_qr": qr_svg(message.setup_url(request, user, default_lang)),
        "setup_qr_png": reverse("api_setup_qr_png", args=[user.pk]),
        "qr": qr_svg(d["link"]),
        "pending": d["pending"],
        "brand_note": d["brand_note"],
        # admin only: without a certificate login the strongSwan import asks for the password; offer to add one
        "android_hint": bool(user.has_eap and not user.has_cert and user.status != VPNUser.Status.DELETING
                             and user.username.lower() != "ca" and ServerInfo.get().has("cert")),
    }


def live_row(r):
    user = r["user"]
    return {
        "ike_id": r["ike_id"], "kind": r["kind"], "method": str(r["method"]), "login": r["login"],
        "user_id": user.pk if user else None, "remote_host": r["remote_host"], "virtual_ip": r["virtual_ip"],
        "started": r["started"], "bytes": r["bytes"], "speed": r["speed"],
    }


def panel_settings_payload(ps=None):
    ps = ps or prefs.panel_settings()
    return {
        "default_login": ps.default_login, "default_days": ps.default_days,
        "default_gb": float(ps.default_gb) if ps.default_gb is not None else None, "default_devices": ps.default_devices,
        "days_presets": split_numbers(ps.days_presets), "gb_presets": split_numbers(ps.gb_presets),
        "username_prefix": ps.username_prefix, "username_digits": ps.username_digits,
        "first_use_default": ps.first_use_default, "numeric_passwords": ps.numeric_passwords, "password_length": ps.password_length,
        "jalali": ps.jalali, "time_zone": ps.time_zone, "public_url": ps.public_url,
        "message_android": ps.message_android, "message_iphone": ps.message_iphone, "message_status": ps.message_status,
        "message_guide": ps.message_guide, "message_language": ps.message_language, "profile_password": ps.profile_password,
        "setup_ios": ps.setup_ios, "setup_android": ps.setup_android, "brand_name": ps.brand_name,
        "brand_with_username": ps.brand_with_username,
        "ike_limit_enabled": ps.ike_limit_enabled, "ike_limit_rate": ps.ike_limit_rate, "ike_limit_burst": ps.ike_limit_burst,
    }


def server_payload(info):
    return {
        "known": info.known, "address": info.address, "host": info.host, "cert_type": info.cert_type, "own_ca": info.own_ca,
        "methods": list(info.methods), "eap": info.has("eap"), "cert": info.has("cert"), "psk": info.has("psk"),
        "pool": info.pool, "pool_size": info.pool_size, "strongswan_active": info.strongswan_active,
        "cert_expires_at": info.cert_expires_at, "cert_days_left": info.cert_days_left, "devices_online": info.devices_online,
        "updated_at": info.updated_at, "ike_limit_state": info.ike_limit_state, "ike_limit_error": info.ike_limit_error,
        "enable_cert": info.enable_command("cert"), "enable_eap": info.enable_command("eap"), "enable_psk": info.enable_command("psk"),
    }
