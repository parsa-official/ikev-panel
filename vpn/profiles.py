"""One-tap device files made on the fly for one customer: an Apple .mobileconfig (iPhone / iPad / Mac) and a
strongSwan .sswan profile (Android strongSwan app).

They are built from what the web app may read: the database row and the CA file the worker copied into
PANEL_DATA_DIR/client. Nothing here runs a command or touches a root file.
"""
from __future__ import annotations

import base64
import binascii
import json
import plistlib
import re
import uuid

from django.conf import settings

from .models import ServerInfo

_PEM_RE = re.compile(rb"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", re.S)
SA_PARAMS = {
    "EncryptionAlgorithm": "AES-256-GCM",
    "IntegrityAlgorithm": "SHA2-256",
    "DiffieHellmanGroup": 19,
    "LifeTimeInMinutes": 1440,
}


class ProfileUnavailable(Exception):
    """This user cannot get this profile right now (no such login, file not ready...)."""


def ca_der():
    """The server CA as DER bytes, or None if the worker has not copied a (valid) ca.pem."""
    path = settings.CLIENT_FILES_DIR / "ca.pem"
    try:
        data = path.read_bytes()
    except OSError:
        return None
    m = _PEM_RE.search(data)
    if not m:
        return None
    try:
        return base64.b64decode(b"".join(m.group(1).split()), validate=True)
    except (binascii.Error, ValueError):
        return None


def _uid(server, username, part):
    """A stable UUID per server + user + payload, so installing again REPLACES the profile instead of adding one."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "ikevpanel://%s/%s/%s" % (server, username, part))).upper()


def _ident(server, username, part):
    safe_server = re.sub(r"[^A-Za-z0-9.-]", "-", server) or "server"
    safe_user = re.sub(r"[^A-Za-z0-9.-]", "-", username) or "user"
    return "ikevpanel.%s.%s.%s" % (safe_server, safe_user, part)


def display_name(user):
    """The name the VPN gets on the device: Settings → Setup page → brand name ("{brand}" or "{brand} – {username}")."""
    from . import prefs

    return prefs.panel_settings().display_name(user.username)


def mobileconfig(user, include_password=True):
    """The .mobileconfig bytes for a username + password (eap) login."""
    if not user.has_eap:
        raise ProfileUnavailable("no username/password login")
    info = ServerInfo.get()
    server = info.address
    if not server:
        raise ProfileUnavailable("server address unknown")
    name = display_name(user)
    payloads = []
    if info.own_ca:
        der = ca_der()
        if der is None:
            raise ProfileUnavailable("CA file not copied yet")
        payloads.append({
            "PayloadType": "com.apple.security.root",
            "PayloadVersion": 1,
            "PayloadIdentifier": _ident(server, user.username, "ca"),
            "PayloadUUID": _uid(server, user.username, "ca"),
            "PayloadDisplayName": "%s CA (%s)" % (_brand(), server),
            "PayloadContent": der,
        })
    ikev2 = {
        "RemoteAddress": server,
        "RemoteIdentifier": server,
        "LocalIdentifier": user.username,
        "AuthenticationMethod": "None",
        "ExtendedAuthEnabled": 1,
        "AuthName": user.username,
        "DeadPeerDetectionRate": "Medium",
        "DisableMOBIKE": 0,
        "DisableRedirect": 1,
        "EnablePFS": 1,
        "IKESecurityAssociationParameters": dict(SA_PARAMS),
        "ChildSecurityAssociationParameters": dict(SA_PARAMS),
    }
    if include_password:
        ikev2["AuthPassword"] = user.password
    payloads.append({
        "PayloadType": "com.apple.vpn.managed",
        "PayloadVersion": 1,
        "PayloadIdentifier": _ident(server, user.username, "vpn"),
        "PayloadUUID": _uid(server, user.username, "vpn"),
        "PayloadDisplayName": name,
        "UserDefinedName": name,
        "VPNType": "IKEv2",
        "IKEv2": ikev2,
    })
    profile = {
        "PayloadType": "Configuration",
        "PayloadVersion": 1,
        "PayloadIdentifier": _ident(server, user.username, "profile"),
        "PayloadUUID": _uid(server, user.username, "profile"),
        "PayloadDisplayName": name,
        "PayloadRemovalDisallowed": False,
        "PayloadContent": payloads,
    }
    return plistlib.dumps(profile, fmt=plistlib.FMT_XML, sort_keys=True)


def _brand():
    from . import prefs

    return prefs.panel_settings().display_name()


def _nopw_bytes(user):
    """The passwordless copy the worker made (certs/NAME/NAME-nopw.p12), only when it belongs to the CURRENT
    certificate. The password-protected NAME.p12 is never put inside a .sswan."""
    from .views import SAFE_USERNAME

    if not (user.nopw_ready and SAFE_USERNAME.match(user.username)):
        return None
    path = settings.CERTS_DIR / user.username / ("%s-nopw.p12" % user.username)
    try:
        return path.read_bytes()
    except OSError:
        return None


def sswan_kind(user):
    """What the strongSwan profile of this user carries: "cert" (the passwordless .p12 inside: nothing to type),
    "eap" (username; the password is typed on import) or None (nothing yet). Same choice as sswan() below."""
    if user.has_cert and _nopw_bytes(user) is not None:
        return "cert" if (not ServerInfo.get().own_ca or ca_der() is not None) else None
    return "eap" if user.has_eap else None


def sswan(user):
    """The strongSwan app profile (JSON). Certificate users get "ikev2-cert" with the passwordless .p12 (client cert
    + key) and the CA as the remote certificate; others get "ikev2-eap" + the CA. No password is ever in it."""
    info = ServerInfo.get()
    server = info.address
    if not server:
        raise ProfileUnavailable("server address unknown")
    profile = {
        "uuid": _uid(server, user.username, "sswan").lower(),
        "name": display_name(user),
        "remote": {"addr": server, "id": server},
    }
    p12 = _nopw_bytes(user) if user.has_cert else None
    if p12 is not None:
        profile["type"] = "ikev2-cert"
        profile["local"] = {"p12": base64.b64encode(p12).decode("ascii")}
    elif user.has_eap:
        profile["type"] = "ikev2-eap"
        profile["local"] = {"eap_id": user.username}
    else:
        raise ProfileUnavailable("the Android file is not ready yet")
    if info.own_ca:  # the server certificate comes from our own CA: the profile carries it (the .p12 has no chain)
        der = ca_der()
        if der is None:
            raise ProfileUnavailable("CA file not copied yet")
        profile["remote"]["cert"] = base64.b64encode(der).decode("ascii")
    return json.dumps(profile, ensure_ascii=False, indent=2).encode("utf-8")
