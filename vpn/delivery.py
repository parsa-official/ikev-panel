"""What to hand a customer: per-device tabs (iPhone / Android / Windows) with the login details, the files to
download and step-by-step setup for the phone's or PC's BUILT-IN VPN client, plus one ready-to-paste message.

Used by the admin's delivery card and by the customer's own status page (which only differs in the download links).
Every sentence is translated; the message for Telegram is built in whatever language is active when it is made.
"""
from __future__ import annotations

from django.conf import settings
from django.urls import reverse
from django.utils.translation import gettext as _

from . import prefs, profiles
from .models import ServerInfo

CA_FILES = {  # file -> which device needs it
    "ca.mobileconfig": "apple",
    "ca.pem": "android",
    "ca.cer": "windows",
}
PUBLIC_FILES = ("ca.mobileconfig", "ca.pem", "ca.cer", "windows-setup.ps1")


def existing_client_files():
    """Names of the CA files / windows-setup.ps1 the worker has copied for the panel."""
    try:
        return {n for n in PUBLIC_FILES if (settings.CLIENT_FILES_DIR / n).is_file()}
    except OSError:
        return set()


def customer_base_url(request):
    """Scheme + host (+ port) customers open: the admin's setting, else the address the admin is using now."""
    configured = prefs.panel_settings().public_url
    if configured:
        return configured.rstrip("/")
    return request.build_absolute_uri("/").rstrip("/")


def customer_url(request, user):
    return customer_base_url(request) + reverse("customer", args=[user.token])


def public_url(request, user, name):
    """Absolute token link of a one-tap file: ca.pem, NAME.p12, NAME.mobileconfig or NAME.sswan."""
    return customer_base_url(request) + reverse("customer_download", args=[user.token, name])


def _profile_url(user, name, public):
    if public:
        return reverse("customer_download", args=[user.token, name])
    return reverse("api_user_profile", args=[user.pk, name])


def profile_files(user, info=None):
    """Which one-tap files this user can get now: {"apple": "NAME.mobileconfig" or None, "sswan": "NAME.sswan" or None}."""
    info = info or ServerInfo.get()
    ca_ok = (not info.own_ca) or profiles.ca_der() is not None
    p12_ready = user.has_cert and user.files_ready and user.cert_provisioned
    return {
        "apple": "%s.mobileconfig" % user.username if (user.has_eap and info.address and ca_ok) else None,
        "sswan": "%s.sswan" % user.username if (info.address and (p12_ready or (user.has_eap and ca_ok))) else None,
    }


def _file_url(user, name, public):
    if public:
        return reverse("customer_file", args=[user.token, name])
    if name.endswith(".p12"):
        return reverse("api_cert_download", args=[user.pk, name])
    return reverse("api_client_download", args=[name])


# ---------------------------------------------------------------- the setup guides
def _apple_steps(server, ca):
    steps = []
    if ca:
        steps.append(_("Download %(file)s and open it. When the phone says a profile was downloaded, install it in "
                       "Settings → General → VPN & Device Management.") % {"file": ca})
        steps.append(_("If asked, turn on full trust for it: Settings → General → About → Certificate Trust Settings."))
    steps.append(_("Open Settings → General → VPN & Device Management → VPN → Add VPN Configuration."))
    steps.append(_("Type: IKEv2. Server: %(server)s. Remote ID: %(server)s. Local ID: leave it empty.") % {"server": server})
    steps.append(_("User Authentication: Username. Type the username and password from above, tap Done and turn the VPN on."))
    return [{"title": "", "items": steps}]


def _apple_profile_steps():
    return [
        _("Open the link in Safari (not in Telegram or Chrome) and tap Allow to download the profile."),
        _("Open Settings: at the top it says Profile Downloaded. Tap it, then Install and type the phone's passcode."),
        _("Turn the VPN on: Settings → VPN."),
    ]


def _android_eap_steps(server, ca):
    new = []
    if ca:
        new.append(_("Download %(file)s and install it as a CA certificate: Settings → Security → Encryption & credentials → "
                     "Install a certificate → CA certificate.") % {"file": ca})
    new.append(_("Add a VPN (Settings → Network & internet → VPN → +): Type: IKEv2/IPSec MSCHAPv2."))
    new.append(_("Server address: %(server)s. Server identifier: %(server)s. If it asks for a CA certificate, pick the one you installed.") % {"server": server})
    new.append(_("Type the username and password from above, save and connect."))
    return [
        {"title": _("Android 11 and newer"), "items": new},
        {"title": _("Android 10 and older"), "items": [
            _("Android 10 and older have no built-in IKEv2. Install the strongSwan app from Google Play and add a profile with server %(server)s, "
              "type \"IKEv2 EAP (Username/Password)\", and the username and password from above.") % {"server": server}]},
    ]


def _android_p12_steps(server, p12):
    new = [
        _("Download %(file)s and install it as a VPN & app user certificate: Settings → Security → Encryption & credentials → "
          "Install a certificate → VPN & app user certificate. Pick the file and type the file password from above.") % {"file": p12},
        _("Add a VPN (Settings → Network & internet → VPN → +): Type: IKEv2/IPSec RSA."),
        _("Server address: %(server)s. Server identifier: %(server)s. IPSec user certificate: pick the certificate you just installed. "
          "Its CA comes with it, no separate CA file is needed.") % {"server": server},
        _("Save and connect."),
    ]
    return [
        {"title": _("Android 11 and newer"), "items": new},
        {"title": _("Android 10 and older"), "items": [
            _("Android 10 and older have no built-in IKEv2. Install the strongSwan app from Google Play, import %(file)s in it (with the "
              "file password) and add a profile with server %(server)s and type \"IKEv2 Certificate\".") % {"file": p12, "server": server}]},
    ]


def _windows_steps(server, ca, has_script):
    steps = []
    if ca:
        steps.append(_("Install %(file)s once: double-click it → Install Certificate → Local Machine → \"Place all certificates in the "
                       "following store\" → Trusted Root Certification Authorities.") % {"file": ca})
    if has_script:
        steps.append(_("Easiest: right-click windows-setup.ps1 → Run with PowerShell as administrator. It adds the VPN for you."))
    steps.append(_("Or by hand: Settings → Network & internet → VPN → Add VPN. VPN provider: Windows (built-in). Server name: %(server)s. "
                   "VPN type: IKEv2. Type of sign-in info: User name and password. Then type the username and password from above.") % {"server": server})
    return [{"title": "", "items": steps}]


def build(user, request, public=False):
    """The delivery data for one customer. `public` switches the download links to token links."""
    info = ServerInfo.get()
    server = info.address
    have = existing_client_files()
    show_ca = info.own_ca  # a server with a Let's Encrypt certificate needs nothing installed on the device
    link = customer_url(request, user)
    p12 = "%s.p12" % user.username
    p12_ready = user.has_cert and user.files_ready and user.cert_provisioned

    def ca(name):
        if show_ca and name in have:
            return {"name": name, "url": _file_url(user, name, public)}
        return None

    def fields(include_password=True):
        out = [
            {"label": _("Server"), "value": server, "ltr": True},
            {"label": _("Remote ID"), "value": server, "ltr": True},
            {"label": _("Username"), "value": user.username, "ltr": True},
        ]
        if include_password:
            out.append({"label": _("Password"), "value": user.password, "ltr": True, "secret": True})
        return out

    one_tap = profile_files(user, info)
    sswan = {"name": one_tap["sswan"], "url": _profile_url(user, one_tap["sswan"], public),
             "public_url": public_url(request, user, one_tap["sswan"])} if one_tap["sswan"] else None

    tabs = []
    if user.has_eap:
        apple_file = ca("ca.mobileconfig")
        profile = None
        if one_tap["apple"]:
            profile = {"name": one_tap["apple"], "url": _profile_url(user, one_tap["apple"], public),
                       "public_url": public_url(request, user, one_tap["apple"])}
        tabs.append({
            "key": "apple", "title": _("iPhone / iPad / Mac"), "short": _("iPhone / Mac"), "icon": "📱",
            "fields": fields(),
            "files": [apple_file] if apple_file else [],
            "profile": profile,
            "profile_steps": _apple_profile_steps(),
            "sections": _apple_steps(server, apple_file["name"] if apple_file else ""),
        })
    if user.has_cert:
        if p12_ready:
            tabs.append({
                "key": "android", "title": _("Android"), "short": _("Android"), "icon": "🤖",
                "fields": [{"label": _("File password"), "value": user.p12_password, "ltr": True, "secret": True},
                           {"label": _("Server"), "value": server, "ltr": True}],
                "files": [{"name": p12, "url": _file_url(user, p12, public), "primary": True}],
                "sections": _android_p12_steps(server, p12),
                "sswan": sswan,
                "changed": user.android_file_changed,
            })
        else:
            tabs.append({
                "key": "android", "title": _("Android"), "short": _("Android"), "icon": "🤖", "fields": [], "files": [], "pending": True,
                "sections": [], "pending_text": _("The Android file is being made (about half a minute)."),
            })
    elif user.has_eap:
        android_file = ca("ca.pem")
        tabs.append({
            "key": "android", "title": _("Android"), "short": _("Android"), "icon": "🤖",
            "fields": fields(),
            "files": [android_file] if android_file else [],
            "sections": _android_eap_steps(server, android_file["name"] if android_file else ""),
            "sswan": sswan,
        })
    if user.has_eap:
        win_ca = ca("ca.cer")
        win_files = [f for f in (win_ca,) if f]
        if "windows-setup.ps1" in have:
            win_files.append({"name": "windows-setup.ps1", "url": _file_url(user, "windows-setup.ps1", public)})
        tabs.append({
            "key": "windows", "title": _("Windows"), "short": _("Windows"), "icon": "💻",
            "fields": fields(),
            "files": win_files,
            "sections": _windows_steps(server, win_ca["name"] if win_ca else "", "windows-setup.ps1" in have),
        })

    for tab in tabs:
        tab["text"] = _tab_message(tab, user)
    return {
        "tabs": tabs,
        "full_text": short_message(user, request),
        "link": link,
        "pending": any(t.get("pending") for t in tabs),
        "public": public,
        "brand_note": _("Menu names differ a little between phone brands (Samsung, Xiaomi, Huawei...): look for the same words."),
    }


def short_message(user, request, conf=None):
    """The short "copy full text" message, in the active language. The setup guides stay on the pages, not here."""
    conf = conf or prefs.panel_settings()
    info = ServerInfo.get()
    lines = ["🔐 VPN – %s" % user.username, "",
             "%s: %s" % (_("Server"), info.address),
             "%s: %s" % (_("Username"), user.username)]
    if user.has_eap:
        lines.append("%s: %s" % (_("Password"), user.password))
    extra = []
    p12_ready = user.has_cert and user.files_ready and user.cert_provisioned
    if conf.message_android or (user.has_cert and not user.has_eap):  # a certificate-only user has nothing else to use
        if p12_ready:
            extra.append("🤖 " + _("Android file: %(url)s – file password: %(password)s") % {
                "url": public_url(request, user, "%s.p12" % user.username), "password": user.p12_password})
        elif user.has_eap and info.own_ca and "ca.pem" in existing_client_files():
            extra.append("🤖 %s: %s" % (_("Android (install once)"), public_url(request, user, "ca.pem")))
    if conf.message_iphone:
        apple = profile_files(user, info)["apple"]
        if apple:
            extra.append("📱 %s: %s" % (_("iPhone (open in Safari)"), public_url(request, user, apple)))
    if conf.message_status:
        extra.append("ℹ️ %s: %s" % (_("Status"), customer_url(request, user)))
    if extra:
        lines += [""] + extra
    return "\n".join(lines)


def _tab_message(tab, user):
    """The login details of one device tab (the per-device copy button): no guide, no links."""
    lines = ["🔐 VPN – %s" % user.username, ""]
    for f in tab["fields"]:
        lines.append("%s: %s" % (f["label"], f["value"]))
    return "\n".join(lines).strip()
