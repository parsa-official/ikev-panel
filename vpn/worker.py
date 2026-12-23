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

from . import hostctl, prefs, sysstat
from .backend import KIND_CERT, KIND_EAP, KIND_PSK, BackendError
from .models import (
    USERNAME_PATTERN, DisconnectRequest, PanelRequest, PanelSettings, PSKState, ServerInfo, SessionCounter, UnmanagedLogin,
    UsageDaily, VPNUser, WorkerState, next_reset_after,
)

log = logging.getLogger("vpn.worker")
S = VPNUser.Status
NAME_RE = re.compile(USERNAME_PATTERN)

# Slow server commands (certificates, logins) allowed per cycle. A bulk create of 200 customers is spread over
# several cycles instead of blocking traffic counting for minutes.
MAX_OPS_PER_CYCLE = 40
USAGE_KEEP_DAYS = 180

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
def local_date(now):
    return timezone.localtime(now, prefs.tzinfo()).date()


def add_usage(day, user_id, amount):
    """Add bytes to one day's row (user_id None = the whole VPN)."""
    if amount <= 0:
        return
    rows = UsageDaily.objects.filter(date=day, user_id=user_id)
    if rows.update(bytes=F("bytes") + amount) == 0:
        UsageDaily.objects.create(date=day, user_id=user_id, bytes=amount)


def count_traffic(backend, now):
    """Read connections, add new bytes to each user, update online counts.

    Returns (all sessions, sessions by username, number of connections not managed by the panel, and every
    eap/cert session of a known name whatever its login type, which reconcile needs to cut sessions of a login that
    was switched off). A session belongs to a panel user when it signed in the way that user has a login for: an eap session to a
    user with an eap login, a cert session to a user with a cert login. Both kinds add to the same user, so
    traffic, online count and device limit are shared. A PSK device calling itself "ali" is nobody.
    """
    sessions = backend.list_sessions()
    counters = {c.key: c for c in SessionCounter.objects.all()}
    managed = {
        name: (uid, has_eap, has_cert)
        for uid, name, has_eap, has_cert in VPNUser.objects.values_list("id", "username", "has_eap", "has_cert")
    }

    deltas = defaultdict(int)
    vpn_total = 0
    by_user = defaultdict(list)
    named = defaultdict(list)
    seen = set()
    new_counters = []
    unmanaged = 0

    for ike in sessions:
        owner = managed.get(ike.username)
        mine = bool(owner) and ((ike.kind == KIND_EAP and owner[1]) or (ike.kind == KIND_CERT and owner[2]))
        if owner and ike.kind in (KIND_EAP, KIND_CERT):
            named[ike.username].append(ike)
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
            vpn_total += delta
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

    day = local_date(now)
    add_usage(day, None, vpn_total)
    # F() so an edit made in the panel during this cycle (e.g. "reset usage") is not overwritten.
    for username, (uid, _eap, _cert) in managed.items():
        online = len(by_user.get(username, ()))
        fields = {"online": online}
        if deltas.get(username):
            fields["used_bytes"] = F("used_bytes") + deltas[username]
            add_usage(day, uid, deltas[username])
        if online:
            fields["last_seen"] = now
        VPNUser.objects.filter(pk=uid).update(**fields)

    start_first_use(by_user.keys(), now)
    return sessions, by_user, unmanaged, named


def start_first_use(online_names, now):
    """Start-on-first-use: the clock starts the first time any of the customer's logins is online."""
    waiting = VPNUser.objects.filter(
        username__in=list(online_names), expires_at__isnull=True, first_use_days__isnull=False
    )
    for user in waiting:
        VPNUser.objects.filter(pk=user.pk, expires_at__isnull=True).update(
            expires_at=now + timedelta(days=user.first_use_days), first_use_days=None
        )
        log.info("first connection of %s: the %d days start now", user.username, user.first_use_days)


def apply_resets(now):
    """Periodic traffic reset (daily / weekly / monthly). A customer who ran out of traffic is active again."""
    users = VPNUser.objects.exclude(reset_interval="none").exclude(status=S.DELETING)
    for user in users:
        if user.next_reset_at is None:  # interval set but never scheduled
            VPNUser.objects.filter(pk=user.pk).update(next_reset_at=next_reset_after(now, user.reset_interval))
            continue
        if user.next_reset_at > now:
            continue
        upcoming = user.next_reset_at
        while upcoming <= now:  # skip missed periods (worker was stopped)
            upcoming = next_reset_after(upcoming, user.reset_interval)
        fields = {"used_bytes": 0, "next_reset_at": upcoming}
        if user.status == S.QUOTA:
            fields["status"] = S.ACTIVE
        VPNUser.objects.filter(pk=user.pk).update(**fields)
        log.info("traffic of %s reset (%s)", user.username, user.reset_interval)


def apply_limits(now):
    """Active users whose time or traffic ran out. Conditions are checked in the database, not on stale copies."""
    expired = VPNUser.objects.filter(status=S.ACTIVE, expires_at__isnull=False, expires_at__lte=now).update(status=S.EXPIRED)
    quota = VPNUser.objects.filter(
        status=S.ACTIVE, traffic_limit__isnull=False, used_bytes__gte=F("traffic_limit")
    ).update(status=S.QUOTA)
    if expired or quota:
        log.info("limits: %s expired, %s out of traffic", expired, quota)


def prune_usage(now):
    UsageDaily.objects.filter(date__lt=local_date(now) - timedelta(days=USAGE_KEEP_DAYS)).delete()


def enforce_device_limits(backend, by_user, killed):
    """A customer with more live connections than max_devices loses the newest ones (whatever login they used).
    Nothing is revoked: the customer can connect again as soon as a device is free."""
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
    """Disconnect buttons. A request names one connection by id and start time, so a reused id is never cut by mistake."""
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
        raise BackendError("invalid user name: %r" % username)
    return settings.CERTS_DIR / username


def nopw_name(username):
    return "%s-nopw.p12" % username


def copy_cert_files(backend, username):
    """Put the device file where the web app can serve it. Raises BackendError if the .p12 is missing."""
    files = backend.cert_files(username)
    if ("%s.p12" % username) not in files:
        raise BackendError("%s.p12 not found on the server" % username)
    target = cert_dir(username)
    _make_dir(settings.CERTS_DIR)
    _make_dir(target)
    for name, src in files.items():
        _copy_shared(src, target / name)
    for old in target.iterdir():
        if old.name not in files and old.name != nopw_name(username):
            old.unlink()


def write_passwordless(backend, user, generation):
    """certs/NAME/NAME-nopw.p12 from the current certificate (the strongSwan one-file import never asks a password).
    The old copy goes first, so a copy of a revoked certificate is never served while the new one is made."""
    target = cert_dir(user.username)
    dest = target / nopw_name(user.username)
    dest.unlink(missing_ok=True)
    VPNUser.objects.filter(pk=user.pk).update(nopw_generation=0)
    data = backend.passwordless_p12(user.username, user.p12_password or None)
    _make_dir(settings.CERTS_DIR)
    if not target.exists():
        _make_dir(target)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(data)
    _share(tmp)
    os.replace(str(tmp), str(dest))
    VPNUser.objects.filter(pk=user.pk).update(nopw_generation=generation)
    log.info("passwordless Android file made for %s", user.username)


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
    known = set()
    for name, has_eap, has_cert, eap_prov, cert_prov in VPNUser.objects.values_list(
            "username", "has_eap", "has_cert", "eap_provisioned", "cert_provisioned"):
        if has_eap or eap_prov:
            known.add((KIND_EAP, name))
        if has_cert or cert_prov:
            known.add((KIND_CERT, name))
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
                raise BackendError("the new shared key could not be read from the server file")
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
    return cut


def _sync_eap(backend, user, active, ops):
    """Make the username + password login match. Returns True when its live connections must be cut."""
    if active and user.has_eap:
        if user.eap_provisioned and user.synced_password == user.password:
            return False
        password_changed = user.eap_provisioned
        ops[0] += 1
        backend.add_user(user.username, user.password)  # adds or overwrites; the same password comes back after a renewal
        VPNUser.objects.filter(pk=user.pk).update(eap_provisioned=True, synced_password=user.password)
        log.info("added the password login of %s", user.username)
        return password_changed  # devices must reconnect with the new password
    if user.eap_provisioned:
        ops[0] += 1
        backend.del_user(user.username)
        VPNUser.objects.filter(pk=user.pk).update(eap_provisioned=False, synced_password="")
        log.info("removed the password login of %s (%s)", user.username, user.status)
        return True
    return False


def _sync_cert(backend, user, active, ops):
    """Make the certificate login match. A removed certificate is revoked for good; coming back means a NEW one."""
    if active and user.has_cert:
        fresh = False
        if not user.cert_provisioned:
            reissue = user.cert_generation > 0  # a certificate existed before: the customer must get the new file
            ops[0] += 1
            p12_password = backend.add_cert(user.username)
            VPNUser.objects.filter(pk=user.pk).update(
                cert_provisioned=True, files_ready=False, p12_password=p12_password,
                cert_generation=F("cert_generation") + 1,
                android_file_changed=reissue or user.android_file_changed,
            )
            log.info("certificate %sissued for %s", "re-" if reissue else "", user.username)
            fresh = True
        if fresh or not user.files_ready:
            copy_cert_files(backend, user.username)  # also covers imported certificates
            VPNUser.objects.filter(pk=user.pk).update(files_ready=True)
        if fresh:
            user.refresh_from_db(fields=["cert_generation", "nopw_generation", "p12_password"])
        stale = user.nopw_generation != user.cert_generation or not (cert_dir(user.username) / nopw_name(user.username)).is_file()
        if stale and (fresh or ops[0] < MAX_OPS_PER_CYCLE):  # new certificate, reissue, or made before this existed
            ops[0] += 1
            write_passwordless(backend, user, user.cert_generation)
        return False
    if user.cert_provisioned:
        ops[0] += 1
        backend.del_cert(user.username)  # revokes it: the certificate can never connect again
        remove_cert_dir(user.username)
        VPNUser.objects.filter(pk=user.pk).update(cert_provisioned=False, files_ready=False, p12_password="", nopw_generation=0)
        log.info("revoked the certificate of %s (%s)", user.username, user.status)
        return True
    return False


def reconcile(backend, named, killed):
    """Add, remove or re-add logins on the server so they match the panel."""
    ops = [0]
    for user in VPNUser.objects.all():
        sessions = [s for s in named.get(user.username, []) if s.ike_id not in killed]
        errors = []
        if user.status == S.DELETING:
            try:
                if user.eap_provisioned:
                    backend.del_user(user.username)
                if user.cert_provisioned:
                    backend.del_cert(user.username)
                killed.update(_kick(backend, sessions))
                remove_cert_dir(user.username)
                user.delete()
                log.info("deleted %s", user.username)
            except (BackendError, OSError) as exc:
                log.error("%s: %s", user.username, exc)
                VPNUser.objects.filter(pk=user.pk).update(last_error=str(exc)[:500])
            continue

        if ops[0] >= MAX_OPS_PER_CYCLE and not user.in_sync:
            continue  # the rest waits for the next cycle

        active = user.status == S.ACTIVE
        cut_kinds = set()
        for kind, func in ((KIND_EAP, _sync_eap), (KIND_CERT, _sync_cert)):
            try:
                if func(backend, user, active, ops):
                    cut_kinds.add(kind)
            except (BackendError, OSError) as exc:
                log.error("%s (%s): %s", user.username, kind, exc)
                errors.append(str(exc))
        wanted = set(user.login_kinds) if active else set()  # an inactive customer is on no device
        victims = [s for s in sessions if s.kind in cut_kinds or s.kind not in wanted]
        if victims:
            killed.update(_kick(backend, victims))
        message = "; ".join(errors)[:500]
        if message != user.last_error:
            VPNUser.objects.filter(pk=user.pk).update(last_error=message)


# ---------------------------------------------------------------- the panel itself (settings page requests)
def process_panel_requests(backend):
    """Port / address changes asked for on the settings page. The web unit is restarted last."""
    pending = list(PanelRequest.objects.filter(state=PanelRequest.State.PENDING, kind=PanelRequest.Kind.ACCESS).order_by("id"))
    restart = False
    for req in pending:
        try:
            current = hostctl.current_access()
            hostctl.validate_port(req.port, current["port"], sysstat.listening_ports())
            hostctl.validate_address(req.address)
            url = backend.apply_panel_access(req.port, req.address)
            prefs_obj = PanelSettings.get()
            if prefs_obj.public_url or req.address:
                PanelSettings.objects.filter(pk=prefs_obj.pk).update(public_url=url)
                prefs.invalidate()
            PanelRequest.objects.filter(pk=req.pk).update(state=PanelRequest.State.DONE, message=url, done_at=timezone.now())
            log.info("panel access changed: %s", url)
            restart = True
        except (BackendError, hostctl.AccessError, OSError) as exc:
            log.error("panel access change failed: %s", exc)
            PanelRequest.objects.filter(pk=req.pk).update(state=PanelRequest.State.FAILED, message=str(exc)[:300], done_at=timezone.now())
    if restart:
        backend.restart_panel_web()
    PanelRequest.objects.filter(done_at__lt=timezone.now() - timedelta(days=7)).delete()


def sync_ike_limit(backend):
    """Keep the iptables raw-table rate limit equal to the settings, and report what is true for the settings page."""
    ps = PanelSettings.get()
    try:
        state = backend.ike_limit_sync(ps.ike_limit_enabled, ps.ike_limit_rate, ps.ike_limit_burst)
        ServerInfo.objects.filter(pk=1).update(ike_limit_state=state, ike_limit_error="")
    except BackendError as exc:
        log.error("%s", exc)
        ServerInfo.objects.filter(pk=1).update(ike_limit_state="error", ike_limit_error=str(exc)[:300])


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
        sessions, by_user, unmanaged, named = count_traffic(backend, now)
        state.unmanaged_online = unmanaged
        traffic_error = ""
    except BackendError as exc:
        # Still enforce expiry and edits below; only traffic and disconnects are skipped this time.
        log.error("%s", exc)
        by_user, named, traffic_error = {}, {}, str(exc)

    apply_resets(now)
    apply_limits(now)
    if sessions is not None:
        step("device_limits", enforce_device_limits, backend, by_user, killed)
        step("disconnects", process_disconnects, backend, sessions, killed)
    reconcile(backend, named, killed)

    step("client_files", sync_client_files, backend)
    cut = step("psk", sync_psk, backend, [s for s in (sessions or []) if s.kind == KIND_PSK])
    killed.update(cut or [])
    step("unmanaged", sync_unmanaged, backend)
    if sessions is not None:
        live = step("live", write_live, sessions, killed)
        if live is not None:
            ServerInfo.objects.filter(pk=1).update(devices_online=live)
    step("ike_limit", sync_ike_limit, backend)
    step("usage_prune", prune_usage, now)
    step("panel_requests", process_panel_requests, backend)

    state.last_error = traffic_error
    if not traffic_error:
        state.last_ok = now
    state.cycle_ms = int((time.monotonic() - started) * 1000)
    state.save()
    return state
