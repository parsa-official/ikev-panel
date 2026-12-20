import re
import shutil

from django.conf import settings
from django.core.management.base import BaseCommand

from vpn.backend import CLIENT_FILE_NAMES, BackendError, get_backend


class Command(BaseCommand):
    help = "Checks that the panel can reach strongSwan and the brooog-ikev2 command. Changes nothing. Run as root."

    def handle(self, *args, **opts):
        ok = True
        self.stdout.write("backend: %s" % settings.VPN_BACKEND)
        if settings.VPN_BACKEND == "brooog":
            for name, cmd in (
                ("add user", settings.VPN_ADD_USER_CMD), ("del user", settings.VPN_DEL_USER_CMD),
                ("add cert", settings.VPN_ADD_CERT_CMD), ("del cert", settings.VPN_DEL_CERT_CMD),
                ("new psk", settings.VPN_PSK_NEW_CMD),
            ):
                found = shutil.which(cmd[0])
                self.stdout.write("%s command: %s -> %s" % (name, " ".join(cmd), found or "NOT FOUND"))
                ok = ok and bool(found)
            self.stdout.write("vici socket: %s" % settings.VPN_VICI_SOCKET)
            self.check_sign_in_methods()
        try:
            sessions = get_backend().list_sessions()
        except BackendError as exc:
            self.stdout.write(self.style.ERROR("reading connections failed: %s" % exc))
            ok = False
        else:
            self.stdout.write(self.style.SUCCESS("connections right now: %d" % len(sessions)))
            for s in sessions:
                total = sum(c.bytes_total for c in s.children)
                self.stdout.write("  %-24s from %-16s %8.1f MB" % (s.username or "?", s.remote_host, total / 1048576))
        self.stdout.write(self.style.SUCCESS("all good") if ok else self.style.ERROR("something is missing, see above"))

    def check_sign_in_methods(self):
        """Which sign-in methods brooog-ikev2 has turned on, and whether the files the panel reads are there."""
        try:
            conf = settings.VPN_CONF_FILE.read_text("utf-8")
        except OSError:
            self.stdout.write(self.style.WARNING("can't read %s: sign-in methods unknown" % settings.VPN_CONF_FILE))
            return
        m = re.search(r'^AUTH="([^"]*)"', conf, re.MULTILINE)
        auth = [a for a in (m.group(1) if m else "").split(",") if a] or ["eap", "psk", "cert"]  # empty = all
        self.stdout.write("sign-in methods on the server: %s" % ",".join(auth))
        info = get_backend().server_info()
        self.stdout.write("server: %s, certificate: %s, strongSwan (%s): %s, pool %s (%s addresses)" % (
            info.host or "?", info.cert_type or "?", settings.VPN_SERVICE_NAME,
            "active" if info.strongswan_active else "NOT ACTIVE", info.pool or "?", info.pool_size))
        if info.cert_expires_at:
            self.stdout.write("server certificate expires: %s" % info.cert_expires_at.date())
        for method, label in (("eap", "username + password"), ("psk", "pre-shared key"), ("cert", "certificate")):
            if method not in auth:
                self.stdout.write(self.style.WARNING(
                    "  %s is OFF on the server; turn it on with: brooog-ikev2 --auth %s  (re-runs the install, restarts strongSwan)"
                    % (label, ",".join(auth + [method]))))
        if "psk" in auth:
            self.stdout.write("pre-shared key file %s: %s" % (
                settings.VPN_PSK_FILE, "readable" if settings.VPN_PSK_FILE.is_file() else "NOT FOUND"))
        found = [n for n in CLIENT_FILE_NAMES if (settings.VPN_CLIENT_DIR / n).is_file()]
        self.stdout.write("CA files in %s: %s" % (settings.VPN_CLIENT_DIR, ", ".join(found) or "none"))
