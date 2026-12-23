"""The only part of the panel that touches the VPN server.

Two backends:
  * BrooogBackend - adds/removes logins with the brooog-ikev2 command, reads its files and
    reads connections and traffic from strongSwan's control socket (vici, the same socket
    swanctl uses). Needs root, so only the worker uses it.
  * FakeBackend   - keeps everything in a JSON file, for trying the panel on a laptop.
    Edit the "sessions" list in that file to simulate connections.

If your server works differently, this file is the one to change. Checked against
brooog-ikev2.sh 2.0 (https://brooog.com/download/ikev2/brooog-ikev2.sh; not shipped in this repo).
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import secrets
import shutil
import socket
import string
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from typing import Dict, List

from django.conf import settings

from . import hostctl, ikelimit

log = logging.getLogger("vpn.backend")


class BackendError(Exception):
    pass


CA_FILE_NAMES = ("ca.mobileconfig", "ca.pem", "ca.cer")
CLIENT_FILE_NAMES = CA_FILE_NAMES + ("windows-setup.ps1",)

# Test CA of the fake backend (a self-signed certificate made only for tests; there is no key for it anywhere).
FAKE_CA_PEM = b"""-----BEGIN CERTIFICATE-----
MIIBjDCCATOgAwIBAgIUBQE9Z86xLjcKq3ZdYkOIyqbZiQowCgYIKoZIzj0EAwIw
GzEZMBcGA1UEAwwQRmFrZSBWUE4gUm9vdCBDQTAgFw0yNjEyMjAxNzU0NDZaGA8y
MTI2MTEyNjE3NTQ0NlowGzEZMBcGA1UEAwwQRmFrZSBWUE4gUm9vdCBDQTBZMBMG
ByqGSM49AgEGCCqGSM49AwEHA0IABACCJEtv3FyLejh8X7RDEEshWTSMIuiLpgY0
bgumyyK72H8LGtLFsHTgkwfFR5daVHR7PfuVbJQ8o9WlgoAOsGyjUzBRMB0GA1Ud
DgQWBBST7ilwIQumMwJ4xZDj+IdWWzBoijAfBgNVHSMEGDAWgBST7ilwIQumMwJ4
xZDj+IdWWzBoijAPBgNVHRMBAf8EBTADAQH/MAoGCCqGSM49BAMCA0cAMEQCIHlE
ACFhUsC6oS2jcmRNR1qmWq+/MwbtTpO/dnjxzluGAiB/O8DIIghhYxuQpel3ZtGN
tS1m1tidpkBYiKufD+lR2Q==
-----END CERTIFICATE-----
"""
ALL_METHODS = ("eap", "psk", "cert")

# How the session signed in. Decided by the strongSwan connection brooog-ikev2 used, never by
# the name the device claims: a PSK device may use any Local ID (often an empty one), even a real username.
KIND_EAP, KIND_CERT, KIND_PSK, KIND_OTHER = "eap", "cert", "psk", "other"


@dataclass
class ChildCounter:
    key: str  # unique per CHILD_SA
    bytes_total: int  # bytes in + out since that CHILD_SA started


@dataclass
class IkeSession:
    ike_id: str
    username: str  # EAP identity (eap) or certificate name (cert); free text or empty for psk
    remote_host: str  # public IP: shown on the live page only, never stored
    children: List[ChildCounter] = field(default_factory=list)
    kind: str = KIND_EAP
    conn: str = ""  # strongSwan connection name: brooog-eap, brooog-cert, brooog-psk ...
    virtual_ip: str = ""  # address from the VPN pool
    started: float = 0.0  # unix time the connection was established

    @property
    def bytes_total(self):
        return sum(c.bytes_total for c in self.children)


@dataclass
class ServerData:
    host: str = ""
    cert_type: str = ""  # own-ca | letsencrypt
    auth: List[str] = field(default_factory=list)
    devices: List[str] = field(default_factory=list)
    pool: str = ""
    pool_size: int = 0
    strongswan_active: bool = False
    cert_expires_at: object = None


def _fill(template, **values):
    return [part.format(**values) for part in template]


def kind_from_connection(conn_name, has_eap_id):
    """brooog-ikev2 names its connections brooog-eap, brooog-eap-win, brooog-cert, brooog-psk."""
    name = (conn_name or "").lower()
    if name.startswith("brooog-cert"):
        return KIND_CERT
    if name.startswith("brooog-psk"):
        return KIND_PSK
    if name.startswith("brooog-eap"):
        return KIND_EAP
    return KIND_EAP if has_eap_id else KIND_OTHER


_CN_RE = re.compile(r"(?:^|,)\s*CN=([^,]+)", re.IGNORECASE)


def cert_username(remote_id):
    """A certificate login shows up as its subject 'CN=name' (brooog issues CN=name, SAN=name) or as 'name'."""
    m = _CN_RE.search(remote_id or "")
    return m.group(1).strip() if m else (remote_id or "").strip()


_PSK_RE = re.compile(r'^\s*secret\s*=\s*"(.*)"\s*$', re.MULTILINE)
_CONF_RE = re.compile(r'^([A-Z_]+)=(?:"(.*)"|(\S*))\s*$', re.MULTILINE)
_MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}


def parse_brooog_conf(text):
    """/etc/brooog-ikev2.conf is shell variables (HOST="...", AUTH="eap,psk"). Parsed, never sourced."""
    return {m.group(1): (m.group(2) if m.group(2) is not None else m.group(3)) for m in _CONF_RE.finditer(text)}


def parse_users_file(text):
    """brooog-users.conf: secrets { eap-N { id = "NAME" secret = "PW" } } -> {name: password}"""
    users, current = {}, None
    for line in text.splitlines():
        m = re.match(r'^\s*id = "(.*)"\s*$', line)
        if m:
            current = m.group(1)
            continue
        m = re.match(r'^\s*secret = "(.*)"\s*$', line)
        if m and current is not None:
            users[current] = m.group(1)
            current = None
    return users


def parse_openssl_end_date(line):
    """'notAfter=Dec 16 20:25:21 2036 GMT' -> aware datetime (month names by table, not by locale)."""
    m = re.search(r"=\s*([A-Za-z]{3})\s+(\d+)\s+(\d+):(\d+):(\d+)\s+(\d{4})", line)
    if not m or m.group(1) not in _MONTHS:
        return None
    return datetime(int(m.group(6)), _MONTHS[m.group(1)], int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)),
                    tzinfo=dt_timezone.utc)


def pool_hosts(cidr):
    try:
        net = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return 0
    return max(net.num_addresses - 2, 1) if net.prefixlen < 31 else net.num_addresses


def _auth_list(value):
    found = [m for m in (value or "").split(",") if m in ALL_METHODS]
    return found or list(ALL_METHODS)  # brooog: empty AUTH means everything


class BrooogBackend:
    def __init__(self):
        self.add_cmd = settings.VPN_ADD_USER_CMD
        self.del_cmd = settings.VPN_DEL_USER_CMD
        self.add_cert_cmd = settings.VPN_ADD_CERT_CMD
        self.del_cert_cmd = settings.VPN_DEL_CERT_CMD
        self.psk_new_cmd = settings.VPN_PSK_NEW_CMD
        self.timeout = settings.VPN_COMMAND_TIMEOUT
        self.socket_path = settings.VPN_VICI_SOCKET

    # ------------------------------------------------------------ commands
    def _run(self, cmd, secret="", already_ok=""):
        shown = " ".join(cmd).replace(secret, "***") if secret else " ".join(cmd)
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=self.timeout,
                check=False,
            )
        except FileNotFoundError:
            raise BackendError("command not found: %s" % cmd[0])
        except subprocess.TimeoutExpired:
            raise BackendError("command timed out after %s s: %s" % (self.timeout, shown))
        output = proc.stdout.decode("utf-8", "replace").strip()
        if secret:
            output = output.replace(secret, "***")
        if proc.returncode != 0:
            if already_ok and already_ok in output:  # already gone: that is what we wanted
                log.info("ran %s (%s)", shown, already_ok)
                return output
            raise BackendError("%s (exit %s): %s" % (shown, proc.returncode, output[-300:]))
        log.info("ran %s", shown)  # never the output: it contains passwords
        return output

    # ------------------------------------------------------------ username + password
    def add_user(self, username, password):  # adds or overwrites
        self._run(_fill(self.add_cmd, username=username, password=password), secret=password)

    def del_user(self, username):
        self._run(_fill(self.del_cmd, username=username, password=""), already_ok="no login called")

    # ------------------------------------------------------------ certificate logins
    def add_cert(self, username):
        """Makes the certificate and returns the p12 password (read from brooog's own file, not from the output)."""
        self._run(_fill(self.add_cert_cmd, username=username, password=""))
        try:
            return (settings.VPN_CERT_CLIENTS_DIR / ("%s.pass" % username)).read_text("utf-8").strip()
        except OSError as exc:
            raise BackendError("could not read the .p12 password file: %s" % exc)

    def del_cert(self, username):
        """brooog REVOKES it (CRL, revocation = strict), so it can never connect again. Open sessions are cut by the worker."""
        self._run(_fill(self.del_cert_cmd, username=username, password=""), already_ok="no certificate called")

    def cert_files(self, username):
        """{file name: path} of this certificate's device file (NAME.p12) if it exists."""
        path = settings.VPN_CLIENT_DIR / ("%s.p12" % username)
        return {path.name: path} if path.is_file() else {}

    def passwordless_p12(self, username, password=None):
        """A passwordless copy of NAME.p12 (client cert + key only) for the strongSwan one-file import; see certconv."""
        from . import certconv

        try:
            return certconv.passwordless_p12(settings.VPN_CLIENT_DIR / ("%s.p12" % username),
                                             settings.VPN_CERT_CLIENTS_DIR / ("%s.pass" % username), username, password)
        except certconv.ConvertError as exc:
            raise BackendError("passwordless copy of %s.p12: %s" % (username, exc))

    def client_files(self):
        """CA files and windows-setup.ps1 that exist right now."""
        return {n: settings.VPN_CLIENT_DIR / n for n in CLIENT_FILE_NAMES if (settings.VPN_CLIENT_DIR / n).is_file()}

    # ------------------------------------------------------------ what exists on the server
    def list_server_logins(self):
        """{"eap": {name: password}, "cert": {name: p12 password}} exactly as brooog has them."""
        eap, cert = {}, {}
        try:
            eap = parse_users_file(settings.VPN_USERS_FILE.read_text("utf-8"))
        except OSError:
            pass
        try:
            for crt in sorted(settings.VPN_CERT_CLIENTS_DIR.glob("*.crt")):
                try:
                    cert[crt.stem] = crt.with_suffix(".pass").read_text("utf-8").strip()
                except OSError:
                    cert[crt.stem] = ""
        except OSError:
            pass
        return {"eap": eap, "cert": cert}

    def server_info(self):
        data = ServerData()
        try:
            conf = parse_brooog_conf(settings.VPN_CONF_FILE.read_text("utf-8"))
        except OSError:
            conf = {}
        data.host = conf.get("HOST", "")
        data.cert_type = conf.get("CERT", "")
        data.auth = _auth_list(conf.get("AUTH", ""))
        data.devices = [d for d in conf.get("DEVICES", "").split(",") if d]
        data.pool = conf.get("POOL", "")
        data.pool_size = pool_hosts(data.pool) if data.pool else 0
        try:
            out = subprocess.run(["systemctl", "is-active", settings.VPN_SERVICE_NAME], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=False)
            data.strongswan_active = out.stdout.decode().strip() == "active"
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            out = subprocess.run(["openssl", "x509", "-noout", "-enddate", "-in", str(settings.VPN_SERVER_CERT)],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=False)
            data.cert_expires_at = parse_openssl_end_date(out.stdout.decode())
        except (OSError, subprocess.TimeoutExpired):
            pass
        return data

    # ------------------------------------------------------------ shared key
    def psk_get(self):
        try:
            text = settings.VPN_PSK_FILE.read_text("utf-8")
        except OSError:
            return ""
        m = _PSK_RE.search(text)
        return m.group(1) if m else ""

    def psk_new(self):
        self._run(self.psk_new_cmd)

    # ------------------------------------------------------------ rate limit on new IKE connections (iptables raw)
    def _iptables(self, args):
        try:
            proc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=20, check=False)
        except FileNotFoundError:
            return 127, "iptables not found"
        except subprocess.TimeoutExpired:
            return 124, "iptables timed out"
        return proc.returncode, proc.stdout.decode("utf-8", "replace")

    def ike_limit_sync(self, enabled, rate, burst):
        try:
            return ikelimit.sync(self._iptables, enabled, rate, burst)
        except ikelimit.LimitError as exc:
            raise BackendError("IKE rate limit: %s" % exc)

    def ike_limit_remove(self):
        try:
            return ikelimit.remove(self._iptables)
        except ikelimit.LimitError as exc:
            raise BackendError("IKE rate limit: %s" % exc)

    # ------------------------------------------------------------ the panel itself
    def apply_panel_access(self, port, address):
        """New port/address: edit the env file, open the firewall for the port. The caller restarts the web unit."""
        if not shutil.which(settings.PANEL_FW_CMD[0]):
            raise BackendError("firewall helper not found: %s (run deploy/install.sh again)" % settings.PANEL_FW_CMD[0])
        url = hostctl.update_access(settings.PANEL_ENV_FILE, port, address)
        self._run(settings.PANEL_FW_CMD)
        return url

    def restart_panel_web(self):
        self._run(settings.PANEL_RESTART_CMD)

    # ------------------------------------------------------------ sessions
    def _session(self):
        try:
            import vici
        except ImportError:
            raise BackendError("the vici package is not installed (pip install vici)")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(15)
        try:
            sock.connect(self.socket_path)
        except OSError as exc:
            sock.close()
            raise BackendError("could not connect to strongSwan (%s): %s" % (self.socket_path, exc))
        return vici.Session(sock), sock

    @staticmethod
    def _text(value):
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        return "" if value is None else str(value)

    def list_sessions(self):
        session, sock = self._session()
        result = []
        now = time.time()
        try:
            for entry in session.list_sas():
                for conn_name, ike in entry.items():
                    t = self._text
                    if t(ike.get("state")) != "ESTABLISHED":
                        continue
                    ike_id = t(ike.get("uniqueid"))
                    eap_id = t(ike.get("remote-eap-id")) or t(ike.get("remote-xauth-id"))
                    kind = kind_from_connection(conn_name, bool(eap_id))
                    if kind == KIND_CERT:
                        username = cert_username(t(ike.get("remote-id")))
                    elif kind == KIND_PSK:
                        username = ""  # whatever the device says is not an identity we trust
                    else:
                        username = eap_id or t(ike.get("remote-id"))
                    vips = ike.get("remote-vips") or []
                    if isinstance(vips, (bytes, str)):
                        vips = [vips]
                    try:
                        started = now - int(t(ike.get("established")) or 0)
                    except ValueError:
                        started = now
                    item = IkeSession(
                        ike_id=ike_id, username=username, remote_host=t(ike.get("remote-host")), kind=kind,
                        conn=str(conn_name), virtual_ip=t(vips[0]) if vips else "", started=started,
                    )
                    for _cname, child in (ike.get("child-sas") or {}).items():
                        total = int(t(child.get("bytes-in")) or 0) + int(t(child.get("bytes-out")) or 0)
                        item.children.append(ChildCounter(key="%s:%s" % (ike_id, t(child.get("uniqueid"))), bytes_total=total))
                    result.append(item)
        except Exception as exc:  # vici raises its own exception types
            raise BackendError("could not read connections from strongSwan: %s" % exc)
        finally:
            sock.close()
        return result

    def terminate(self, ike_id):
        session, sock = self._session()
        try:
            for _ in session.terminate({"ike-id": str(ike_id), "timeout": "5000"}):
                pass
        except Exception as exc:
            raise BackendError("could not terminate connection %s: %s" % (ike_id, exc))
        finally:
            sock.close()


class FakeBackend:
    """Everything in one JSON file: users, certs, psk, server settings and sessions.

    Device files are written to VPN_FAKE_CLIENT_DIR (tiny dummy files) so downloads can be tried.
    Put {"server": {"auth": ["eap"], "cert_type": "letsencrypt"}} in the file to change the "server".
    """

    def __init__(self):
        self.path = settings.VPN_FAKE_STATE

    def _load(self):
        state = {"users": {}, "certs": {}, "psk": "", "sessions": [], "next_id": 1, "server": {}}
        if self.path.exists():
            state.update(json.loads(self.path.read_text("utf-8")))
        return state

    def _save(self, state):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(state, indent=2, ensure_ascii=False), "utf-8")

    @staticmethod
    def _random(n):
        return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(n))

    def add_user(self, username, password):
        state = self._load()
        state["users"][username] = password
        self._save(state)

    def del_user(self, username):
        state = self._load()
        if username in state["users"]:  # already gone = fine, like BrooogBackend
            del state["users"][username]
            self._save(state)

    # certificates
    def _p12(self, username):
        return settings.VPN_FAKE_CLIENT_DIR / ("%s.p12" % username)

    def add_cert(self, username):
        state = self._load()
        if username in state["certs"]:
            raise BackendError("a certificate called %s exists: --del-cert %s first" % (username, username))
        password = self._random(12)
        state["certs"][username] = password
        self._save(state)
        self._p12(username).parent.mkdir(parents=True, exist_ok=True)
        self._p12(username).write_bytes(b"FAKE-P12 " + username.encode())
        return password

    def del_cert(self, username):
        state = self._load()
        if username in state["certs"]:  # already gone = fine, like BrooogBackend
            del state["certs"][username]
            self._save(state)
        self._p12(username).unlink(missing_ok=True)

    def cert_files(self, username):
        return {self._p12(username).name: self._p12(username)} if self._p12(username).is_file() else {}

    def passwordless_p12(self, username, password=None):
        if not self._p12(username).is_file():
            raise BackendError("%s.p12 not found on the server" % username)
        return b"FAKE-P12-NOPW " + username.encode()

    def client_files(self):
        d = settings.VPN_FAKE_CLIENT_DIR
        d.mkdir(parents=True, exist_ok=True)
        for n in CLIENT_FILE_NAMES:
            if n == "ca.pem":  # a real (test) certificate, so the iPhone / Android profiles can be built from it
                if not (d / n).exists() or (d / n).read_bytes() != FAKE_CA_PEM:
                    (d / n).write_bytes(FAKE_CA_PEM)
            elif not (d / n).exists():
                (d / n).write_bytes(b"FAKE-CLIENT-FILE " + n.encode())
        return {n: d / n for n in CLIENT_FILE_NAMES}

    # what exists on the server
    def list_server_logins(self):
        state = self._load()
        return {"eap": dict(state["users"]), "cert": dict(state["certs"])}

    def server_info(self):
        state = self._load()
        s = state.get("server", {})
        pool = s.get("pool", "10.10.10.0/24")
        return ServerData(
            host=s.get("host", "vpn.example.test"),
            cert_type=s.get("cert_type", "own-ca"),
            auth=_auth_list(",".join(s.get("auth", ALL_METHODS))),
            devices=s.get("devices", ["apple", "android", "windows"]),
            pool=pool,
            pool_size=pool_hosts(pool),
            strongswan_active=s.get("strongswan_active", True),
            cert_expires_at=datetime.now(dt_timezone.utc) + timedelta(days=s.get("cert_days", 3650)),
        )

    # shared key
    def psk_get(self):
        state = self._load()
        if not state["psk"]:
            state["psk"] = self._random(24)
            self._save(state)
        return state["psk"]

    def psk_new(self):
        state = self._load()
        state["psk"] = self._random(24)
        self._save(state)

    # rate limit on new IKE connections: a tiny fake raw table kept in the state file
    def _fake_iptables(self, args):
        state = self._load()
        rules = state.setdefault("raw_rules", [])
        if args[:3] != ["iptables", "-t", "raw"]:
            return 1, "fake iptables only knows the raw table"
        action, rest = args[3], args[4:]
        if action == "-S":
            return 0, "-P PREROUTING ACCEPT\n" + "".join("-A PREROUTING %s\n" % r for r in rules)
        spec = " ".join(rest[1:])
        if action == "-C":
            return (0, "") if spec in rules else (1, "no such rule")
        if action == "-I":
            rules.insert(0, spec)
        elif action == "-D":
            if spec not in rules:
                return 1, "no such rule"
            rules.remove(spec)
        self._save(state)
        return 0, ""

    def ike_limit_sync(self, enabled, rate, burst):
        try:
            return ikelimit.sync(self._fake_iptables, enabled, rate, burst)
        except ikelimit.LimitError as exc:
            raise BackendError("IKE rate limit: %s" % exc)

    def ike_limit_remove(self):
        try:
            return ikelimit.remove(self._fake_iptables)
        except ikelimit.LimitError as exc:
            raise BackendError("IKE rate limit: %s" % exc)

    # the panel itself: only the (fake) env file is edited
    def apply_panel_access(self, port, address):
        return hostctl.update_access(settings.PANEL_ENV_FILE, port, address)

    def restart_panel_web(self):
        state = self._load()
        state["web_restarts"] = state.get("web_restarts", 0) + 1
        self._save(state)

    def list_sessions(self):
        state = self._load()
        out = []
        for s in state["sessions"]:
            kind = s.get("kind", KIND_EAP)
            out.append(IkeSession(
                ike_id=str(s["ike_id"]),
                username=s["username"],
                remote_host=s.get("remote_host", "203.0.113.7"),
                kind=kind,
                conn=s.get("conn", "brooog-%s" % kind),
                virtual_ip=s.get("virtual_ip", "10.10.10.%d" % (int(s["ike_id"]) + 1)),
                started=s.get("started", time.time() - 60),
                children=[ChildCounter(key="%s:%s" % (s["ike_id"], c["id"]), bytes_total=int(c["bytes"])) for c in s.get("children", [])],
            ))
        return out

    def terminate(self, ike_id):
        state = self._load()
        state["sessions"] = [s for s in state["sessions"] if str(s["ike_id"]) != str(ike_id)]
        self._save(state)

    # test helpers
    def connect(self, username, bytes_total, child_id=1, kind=KIND_EAP, new=False, started=None, remote_host=None):
        """Create or update a session. new=True adds another device for the same login."""
        state = self._load()
        if not new:
            for s in state["sessions"]:
                if s["username"] == username and s.get("kind", KIND_EAP) == kind:
                    s["children"] = [{"id": child_id, "bytes": bytes_total}]
                    self._save(state)
                    return s["ike_id"]
        ike_id = state["next_id"]
        item = {"ike_id": ike_id, "username": username, "kind": kind, "children": [{"id": child_id, "bytes": bytes_total}]}
        if started is not None:
            item["started"] = started
        if remote_host:
            item["remote_host"] = remote_host
        state["sessions"].append(item)
        state["next_id"] += 1
        self._save(state)
        return ike_id

    def add_unmanaged(self, kind, name, password):
        """A login somebody made on the server by hand."""
        if kind == KIND_CERT:
            state = self._load()
            state["certs"][name] = password
            self._save(state)
            self._p12(name).parent.mkdir(parents=True, exist_ok=True)
            self._p12(name).write_bytes(b"FAKE-P12 " + name.encode())
        else:
            self.add_user(name, password)

    def configure_server(self, **values):
        state = self._load()
        state["server"].update(values)
        self._save(state)


def get_backend():
    if settings.VPN_BACKEND == "fake":
        return FakeBackend()
    if settings.VPN_BACKEND == "brooog":
        return BrooogBackend()
    raise BackendError("invalid VPN_BACKEND: %s" % settings.VPN_BACKEND)
