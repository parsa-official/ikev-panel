"""One worker cycle: read the server, count traffic, apply expiry/quota/device limits, bring strongSwan in line with the panel.

The web app never touches the server and never reads root files. It only writes what it wants into the
database; this worker (running as root) makes it so and copies whatever the web needs into PANEL_DATA_DIR.
That way a bug or a break-in in the web app cannot run commands on the server.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from collections import defaultdict
from datetime import timedelta

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from .backend import KIND_CERT, KIND_EAP, KIND_PSK, BackendError
from .models import (
    USERNAME_PATTERN, DisconnectRequest, PSKState, ServerInfo, SessionCounter, UnmanagedLogin, VPNUser, WorkerState,
)

log = logging.getLogger("vpn.worker")
S = VPNUser.Status
NAME_RE = re.compile(USERNAME_PATTERN)

# ike_id -> (bytes, monotonic time) from the previous cycle, only to work out the current speed.
_speed_prev = {}


# ---------------------------------------------------------------- server info
def sync_server_info(backend, now):
    """What brooog and strongSwan look like right now. The web app uses it for the status strip and to hide methods that are off."""
    data = backend.server_info()
    ServerInfo.objects.update_or_create(pk=1, defaults={
        "host": data.host,
        "cert_type": data.cert_type,
        "auth": ",".join(data.auth),
        "devices": ",".join(data.devices),
        "pool": data.pool,
        "pool_size": data.pool_size,
        "strongswan_active": data.strongswan_active,
        "cert_expires_at": data.cert_expires_at,
        "updated_at": now,
    })


# ---------------------------------------------------------------- traffic
def count_traffic(backend, now):
    """Read connections, add new bytes to each user, update online counts.

    Returns (all sessions, sessions by username, number of connections not managed by the panel).
    A session belongs to a panel user only when the way it signed in matches the user's type:
    a PSK device calling itself "ali" is not the certificate user "ali".
    """
    sessions = backend.list_sessions()
    counters = {c.key: c for c in SessionCounter.objects.all()}
    managed = dict(VPNUser.objects.values_list("username", "auth_type"))

    deltas = defaultdict(int)
    by_user = defaultdict(list)
    seen = set()
    new_counters = []
    unmanaged = 0

    for ike in sessions:
        mine = ike.kind in (KIND_EAP, KIND_CERT) and managed.get(ike.username) == ike.kind
        if mine:
            by_user[ike.username].append(ike)
        else:
            unmanaged += 1
        for child in ike.children:
            seen.add(child.key)
            old = counters.get(child.key)
            prev = old.bytes_total if old else 0
            # A counter that went down means a new CHILD_SA reused the key: count it from zero.
            delta = child.bytes_total - prev if child.bytes_total >= prev else child.bytes_total
            if mine:
                deltas[ike.username] += delta
            if old:
                if old.bytes_total != child.bytes_total:
                    SessionCounter.objects.filter(pk=old.pk).update(bytes_total=child.bytes_total, seen_at=now)
            else:
                new_counters.append(SessionCounter(key=child.key, username=ike.username, bytes_total=child.bytes_total, seen_at=now))

    if new_counters:
        SessionCounter.objects.bulk_create(new_counters, ignore_conflicts=True)
    SessionCounter.objects.exclude(key__in=seen).delete()

    # F() so an edit made in the panel during this cycle (e.g. "reset usage") is not overwritten.
    for username in managed:
        online = len(by_user.get(username, ()))
        fields = {"online": online}
        if deltas.get(username):
            fields["used_bytes"] = F("used_bytes") + deltas[username]
        if online:
            fields["last_seen"] = now
        VPNUser.objects.filter(username=username).update(**fields)

    return sessions, by_user, unmanaged


def apply_limits(now):
    """Active users whose time or traffic ran out. Conditions are checked in the database, not on stale copies."""
    expired = VPNUser.objects.filter(status=S.ACTIVE, expires_at__isnull=False, expires_at__lte=now).update(status=S.EXPIRED)
    quota = VPNUser.objects.filter(
        status=S.ACTIVE, traffic_limit__isnull=False, used_bytes__gte=F("traffic_limit")
    ).update(status=S.QUOTA)
    if expired or quota:
        log.info("limits: %s expired, %s out of traffic", expired, quota)


def enforce_device_limits(backend, by_user, killed):
    """A login with more live connections than max_devices loses the newest ones."""
    limits = dict(VPNUser.objects.filter(status=S.ACTIVE, max_devices__isnull=False).values_list("username", "max_devices"))
    for username, limit in limits.items():
        live = sorted(by_user.get(username, ()), key=lambda s: s.started)
        if len(live) <= limit:
            continue
        for ike in live[limit:]:
            try:
                backend.terminate(ike.ike_id)
                killed.add(ike.ike_id)
                log.info("device limit: disconnected the newest connection of %s", username)
            except BackendError as exc:
                log.warning("%s", exc)
        VPNUser.objects.filter(username=username).update(online=limit)
        by_user[username] = live[:limit]


def process_disconnects(backend, sessions, killed):
    """«قطع» buttons. A request names one connection by id and start time, so a reused id is never cut by mistake."""
    for req in DisconnectRequest.objects.all():
        match = next((s for s in sessions if s.ike_id == req.ike_id), None)
        if match and (not req.started or abs(int(match.started) - req.started) <= 5):
            try:
                backend.terminate(match.ike_id)
                killed.add(match.ike_id)
                log.info("disconnect request done (ike %s)", match.ike_id)
            except BackendError as exc:
                log.warning("%s", exc)
                continue  # try again next cycle
        req.delete()  # done, or the connection is already gone
    DisconnectRequest.objects.filter(created_at__lt=timezone.now() - timedelta(minutes=5)).delete()


# ---------------------------------------------------------------- live page
def write_live(sessions, killed):
    """The live connections list for the web app. Holds public IPs, so it is a single file that is
    overwritten every cycle (on the server: in /run, memory only) - no history anywhere."""
    mono = time.monotonic()
    rows, current = [], {}
    for ike in sessions:
        if ike.ike_id in killed:
            continue
        total = ike.bytes_total
        prev = _speed_prev.get(ike.ike_id)
        speed = 0.0
        if prev and mono > prev[1] and total >= prev[0]:
            speed = (total - prev[0]) / (mono - prev[1])
        current[ike.ike_id] = (total, mono)
        rows.append({
            "ike_id": ike.ike_id, "kind": ike.kind, "login": ike.username, "remote_host": ike.remote_host,
            "virtual_ip": ike.virtual_ip, "started": int(ike.started), "bytes": total, "speed": round(speed),
        })
    _speed_prev.clear()
    _speed_prev.update(current)

    path = settings.PANEL_LIVE_FILE
    if not path.parent.exists():  # never re-chmod a folder that is already there (e.g. the data dir keeps its setgid bit)
        _make_dir(path.parent)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"updated": int(time.time()), "interval": settings.WORKER_INTERVAL, "sessions": rows}), "utf-8")
    _share(tmp)
    os.replace(str(tmp), str(path))
    return len(rows)


# ---------------------------------------------------------------- files the web app serves
def _share(path, directory=False):
    """Mode 640 (750 for folders) and group ikevpanel, so the web app can read but not change them."""
    os.chmod(str(path), 0o750 if directory else 0o640)
    try:
        shutil.chown(str(path), group=settings.PANEL_GROUP)
    except (LookupError, PermissionError, OSError):
        log.debug("could not set group %s on %s", settings.PANEL_GROUP, path)


def _make_dir(path):
    path.mkdir(parents=True, exist_ok=True)
    _share(path, directory=True)


def _copy_shared(src, dest):
    """Copy src to dest if it differs. Returns True when written."""
    data = src.read_bytes()
    if dest.is_file() and dest.read_bytes() == data:
        return False
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(data)
    _share(tmp)
    os.replace(str(tmp), str(dest))
    return True


def cert_dir(username):
    """PANEL_DATA_DIR/certs/<username>; refuses anything that is not a plain, valid user name."""
    if not NAME_RE.match(username):
        raise BackendError("نام کاربری نامعتبر: %r" % username)
    return settings.CERTS_DIR / username


def copy_cert_files(backend, username):
    """Put the device file where the web app can serve it. Raises BackendError if the .p12 is missing."""
    files = backend.cert_files(username)
    if ("%s.p12" % username) not in files:
        raise BackendError("فایل %s.p12 روی سرور پیدا نشد" % username)
    target = cert_dir(username)
    _make_dir(settings.CERTS_DIR)
    _make_dir(target)
    for name, src in files.items():
        _copy_shared(src, target / name)
    for old in target.iterdir():
        if old.name not in files:
            old.unlink()


def remove_cert_dir(username):
    try:
        target = cert_dir(username)
    except BackendError:
        return
    shutil.rmtree(str(target), ignore_errors=True)


def sync_client_files(backend):
    """Copy the server's CA files and windows-setup.ps1 for the panel to serve; refresh when they change."""
    files = backend.client_files()
    _make_dir(settings.CLIENT_FILES_DIR)
    for name, src in files.items():
        if _copy_shared(src, settings.CLIENT_FILES_DIR / name):
            log.info("copied %s", name)
    for old in settings.CLIENT_FILES_DIR.iterdir():
        if old.name not in files:
            old.unlink()


# ---------------------------------------------------------------- logins that exist only on the server
def sync_unmanaged(backend):
    """Remember brooog logins and certificates the panel doesn't know, so the dashboard can offer to import them."""
    on_server = backend.list_server_logins()
    known = set(VPNUser.objects.values_list("auth_type", "username"))
    wanted = {}
    for kind in (KIND_EAP, KIND_CERT):
        for name, password in on_server.get(kind, {}).items():
            if (kind, name) in known or not NAME_RE.match(name) or len(password) > 128:
                continue
            wanted[(kind, name)] = password
    rows = {(r.kind, r.name): r for r in UnmanagedLogin.objects.all()}
    for key, row in rows.items():
        if key not in wanted:
            row.delete()
    for (kind, name), password in wanted.items():
        row = rows.get((kind, name))
        if row is None:
            UnmanagedLogin.objects.get_or_create(kind=kind, name=name, defaults={"password": password})
        elif row.password != password:
            UnmanagedLogin.objects.filter(pk=row.pk).update(password=password)


# ---------------------------------------------------------------- shared key (PSK)
def sync_psk(backend, psk_sessions):
    """Make a new key when the panel asked for one, and keep the stored key equal to the server's."""
    state = PSKState.get()
    now = timezone.now()
    if state.regenerate_requested:
        try:
            backend.psk_new()
            key = backend.psk_get()
            if not key:
                raise BackendError("کلید جدید از فایل سرور خوانده نشد")
        except BackendError as exc:
            log.error("psk: %s", exc)
            PSKState.objects.filter(pk=state.pk).update(regenerate_requested=False, last_error=str(exc)[:500])
            return []
        PSKState.objects.filter(pk=state.pk).update(key=key, changed_at=now, regenerate_requested=False, last_error="")
        log.info("new shared key made")
        return _kick(backend, psk_sessions)  # they would fail to reconnect with the old key anyway
    key = backend.psk_get()
    if key and key != state.key:
        # first read, or someone changed it by hand on the server
        PSKState.objects.filter(pk=state.pk).update(key=key, changed_at=now if state.key else None, last_error="")
    return []


# ---------------------------------------------------------------- logins
def _kick(backend, sessions):
    """Terminate these connections. Returns the ids that were cut."""
    cut = []
    for ike in sessions:
        try:
            backend.terminate(ike.ike_id)
            cut.append(ike.ike_id)
            log.info("disconnected %s (ike %s)", ike.username or ike.kind, ike.ike_id)
        except BackendError as exc:
            log.warning("%s", exc)
    if cut and sessions[0].kind != KIND_PSK:
        VPNUser.objects.filter(username=sessions[0].username).update(online=0)
    return cut


def _reconcile_eap(backend, user, sessions, killed):
    if user.status == S.DELETING:
        if user.provisioned:
            backend.del_user(user.username)
        killed.update(_kick(backend, sessions))
        user.delete()
        log.info("deleted %s", user.username)
        return

    if user.status == S.ACTIVE:
        if user.provisioned and user.synced_password == user.password:
            if user.last_error:
                VPNUser.objects.filter(pk=user.pk).update(last_error="")
            return
        password_changed = user.provisioned
        backend.add_user(user.username, user.password)  # adds or overwrites
        VPNUser.objects.filter(pk=user.pk).update(provisioned=True, synced_password=user.password, last_error="")
        if password_changed:
            killed.update(_kick(backend, sessions))  # make devices reconnect with the new password
        log.info("added %s", user.username)
    else:
        # expired / out of traffic / disabled: remove the login first, then cut the connection
        if user.provisioned:
            backend.del_user(user.username)
            VPNUser.objects.filter(pk=user.pk).update(provisioned=False, synced_password="", last_error="")
            log.info("removed %s (%s)", user.username, user.status)
        killed.update(_kick(backend, sessions))


def _reconcile_cert(backend, user, sessions, killed):
    if user.status == S.DELETING:
        if user.provisioned:
            backend.del_cert(user.username)  # revokes it: the certificate can never connect again
        killed.update(_kick(backend, sessions))
        remove_cert_dir(user.username)
        user.delete()
        log.info("deleted cert user %s", user.username)
        return

    if user.status == S.ACTIVE:
        if user.provisioned and user.files_ready:
            if user.last_error:
                VPNUser.objects.filter(pk=user.pk).update(last_error="")
            return
        if not user.provisioned:
            p12_password = backend.add_cert(user.username)
            # Save at once: if copying fails below, the next cycle retries only the copy.
            VPNUser.objects.filter(pk=user.pk).update(provisioned=True, files_ready=False, p12_password=p12_password, last_error="")
            log.info("certificate made for %s", user.username)
        copy_cert_files(backend, user.username)  # also covers imported certificates
        VPNUser.objects.filter(pk=user.pk).update(files_ready=True, last_error="")
    else:
        # A certificate cannot be paused, only revoked. When the user is active again a NEW certificate
        # (new .p12 file and password) is made and the device has to import it.
        if user.provisioned:
            backend.del_cert(user.username)
            remove_cert_dir(user.username)
            VPNUser.objects.filter(pk=user.pk).update(provisioned=False, files_ready=False, p12_password="", last_error="")
            log.info("revoked %s (%s)", user.username, user.status)
        killed.update(_kick(backend, sessions))  # revoking does not cut a connection that is already open


def reconcile(backend, by_user, killed):
    """Add, remove or re-add logins on the server so they match the panel."""
    for user in VPNUser.objects.all():
        sessions = [s for s in by_user.get(user.username, []) if s.ike_id not in killed]
        try:
            if user.is_cert:
                _reconcile_cert(backend, user, sessions, killed)
            else:
                _reconcile_eap(backend, user, sessions, killed)
        except (BackendError, OSError) as exc:
            log.error("%s: %s", user.username, exc)
            VPNUser.objects.filter(pk=user.pk).update(last_error=str(exc)[:500])


def run_cycle(backend):
    started = time.monotonic()
    now = timezone.now()
    state = WorkerState.get()
    state.last_run = now
    killed = set()

    def step(name, func, *args):
        try:
            return func(*args)
        except (BackendError, OSError) as exc:
            log.error("%s: %s", name, exc)

    step("server_info", sync_server_info, backend, now)

    sessions = None
    try:
        sessions, by_user, unmanaged = count_traffic(backend, now)
        state.unmanaged_online = unmanaged
        traffic_error = ""
    except BackendError as exc:
        # Still enforce expiry and edits below; only traffic and disconnects are skipped this time.
        log.error("%s", exc)
        by_user, traffic_error = {}, str(exc)

    apply_limits(now)
    if sessions is not None:
        step("device_limits", enforce_device_limits, backend, by_user, killed)
        step("disconnects", process_disconnects, backend, sessions, killed)
    reconcile(backend, by_user, killed)

    step("client_files", sync_client_files, backend)
    cut = step("psk", sync_psk, backend, [s for s in (sessions or []) if s.kind == KIND_PSK])
    killed.update(cut or [])
    step("unmanaged", sync_unmanaged, backend)
    if sessions is not None:
        live = step("live", write_live, sessions, killed)
        if live is not None:
            ServerInfo.objects.filter(pk=1).update(devices_online=live)

    state.last_error = traffic_error
    if not traffic_error:
        state.last_ok = now
    state.cycle_ms = int((time.monotonic() - started) * 1000)
    state.save()
    return state
