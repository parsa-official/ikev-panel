"""Editing /etc/ikevpanel.env and checking a new panel port/address. Used by the root worker (settings page requests).

The env file is plain KEY=VALUE lines (systemd EnvironmentFile and `. file` in sh both read it), so lines the
panel does not know are kept exactly as they are.
"""
from __future__ import annotations

import os
import re
import tempfile

from django.conf import settings

_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
_HOST = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
LOCAL_HOSTS = ("127.0.0.1", "localhost")


class AccessError(ValueError):
    """The requested port or address is not acceptable (message is in English, for logs)."""


def _unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def read_env(path):
    """(lines, {KEY: value}) of an env file. Missing file = empty."""
    try:
        text = path.read_text("utf-8")
    except FileNotFoundError:
        return [], {}
    lines = text.splitlines()
    values = {}
    for line in lines:
        m = _LINE.match(line)
        if m and not line.lstrip().startswith("#"):
            values[m.group(1)] = _unquote(m.group(2))
    return lines, values


def set_env(path, updates):
    """Change/add KEY=VALUE lines, keep everything else, keep owner and mode. Writes atomically."""
    lines, _ = read_env(path)
    pending = dict(updates)
    out = []
    for line in lines:
        m = _LINE.match(line)
        if m and m.group(1) in pending and not line.lstrip().startswith("#"):
            out.append("%s=%s" % (m.group(1), pending.pop(m.group(1))))
        else:
            out.append(line)
    for key, value in pending.items():
        out.append("%s=%s" % (key, value))
    text = "\n".join(out) + "\n"

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if path.exists():
            st = path.stat()
            os.chmod(tmp, st.st_mode & 0o7777)
            try:
                os.chown(tmp, st.st_uid, st.st_gid)
            except PermissionError:  # not root (development): keep going
                pass
        else:
            os.chmod(tmp, 0o640)
        os.replace(tmp, str(path))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def split_bind(bind):
    """'0.0.0.0:8090' -> ('0.0.0.0', 8090). Falls back to localhost:8000."""
    host, _, port = (bind or "").rpartition(":")
    try:
        return (host or "127.0.0.1"), int(port)
    except ValueError:
        return "127.0.0.1", 8000


def tls_on(values):
    return bool(values.get("PANEL_TLS_CERT")) or values.get("PANEL_HTTPS", "").lower() in ("1", "true", "yes", "on")


def current_access(values=None):
    """What the env file says now: {'bind_host', 'port', 'scheme', 'hosts'}."""
    if values is None:
        _, values = read_env(settings.PANEL_ENV_FILE)
    host, port = split_bind(values.get("PANEL_BIND", ""))
    hosts = [h.strip() for h in values.get("DJANGO_ALLOWED_HOSTS", "").split(",") if h.strip()]
    return {"bind_host": host, "port": port, "scheme": "https" if tls_on(values) else "http", "hosts": hosts}


def validate_port(port, current_port, listening):
    if isinstance(port, int) and port in settings.PANEL_RESERVED_PORTS:
        raise AccessError("port %d is reserved (web server, another project or the VPN)" % port)
    if not isinstance(port, int) or not (1024 <= port <= 65535):
        raise AccessError("port must be a number from 1024 to 65535")
    if port != current_port and port in listening:
        raise AccessError("port %d is already used by another program on this server" % port)


def validate_address(address):
    if address and not _HOST.match(address):
        raise AccessError("the address must be a domain name or an IP address, without a scheme or port")


def update_access(path, port, address):
    """Write the new port/address into the env file. Returns the new public base URL."""
    _, values = read_env(path)
    cur = current_access(values)
    hosts = [h for h in cur["hosts"] if h]
    if address:
        hosts = [address] + [h for h in hosts if h != address]
    for local in LOCAL_HOSTS:
        if local not in hosts:
            hosts.append(local)
    public = [h for h in hosts if h not in LOCAL_HOSTS]
    scheme = cur["scheme"]
    updates = {
        "PANEL_BIND": "%s:%d" % (cur["bind_host"], port),
        "DJANGO_ALLOWED_HOSTS": ",".join(hosts),
        "DJANGO_CSRF_TRUSTED_ORIGINS": ",".join("%s://%s:%d" % (scheme, h, port) for h in public),
    }
    set_env(path, updates)
    return "%s://%s:%d" % (scheme, (address or (public[0] if public else "127.0.0.1")), port)
