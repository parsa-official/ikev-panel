#!/usr/bin/env bash
# Installs or updates the IKEv2 panel. Run from the unpacked / cloned folder:  sudo bash deploy/install.sh
# Running it again updates the code and keeps your settings, users and data.
#
# It also upgrades a panel that was set up by hand for public HTTPS access (a systemd drop-in with
# --certfile/--keyfile, a hand-made firewall line and certificate script): the values are moved into
# /etc/ikevpanel.env (PANEL_TLS_CERT, PANEL_TLS_KEY, PANEL_TLS_SOURCE_DIR), the new mechanism is tried
# out first, and only then the hand-made drop-in is removed. A backup is kept in /root/ikevpanel-backup-*.
#
# Never touched: ports 80, 443 and 3000, Docker, nginx and certbot's own configuration.
set -euo pipefail

# --- where things live. IKEVPANEL_ROOT / IKEVPANEL_TEST exist only so deploy/tests/test-install.sh can run
# --- this script against a sandbox; on a real server both are empty.
ROOT="${IKEVPANEL_ROOT:-}"
TEST="${IKEVPANEL_TEST:-0}"
APP="$ROOT/opt/ikevpanel"
DATA="$ROOT/var/lib/ikevpanel"
ENVF="$ROOT/etc/ikevpanel.env"
SBIN="$ROOT/usr/local/sbin"
BIN="$ROOT/usr/local/bin"
SYSD="$ROOT/etc/systemd/system"
DROPIN_DIR="$SYSD/ikevpanel-web.service.d"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="$ROOT/root/ikevpanel-backup-$STAMP"
MIGRATION_NOTE=""

say()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m! %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m✓ %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

[ "$TEST" = 1 ] || [ "$(id -u)" -eq 0 ] || die "Run with sudo."

# ------------------------------------------------------------------ small helpers
env_get() { sed -n "s/^$1=//p" "$ENVF" 2>/dev/null | tail -n 1 | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/"; }

env_set() {   # env_set KEY VALUE: replace the line, or add it. Keeps the file's owner and mode.
    local key="$1" val="$2" tmp
    tmp="$(mktemp)"
    if grep -q "^$key=" "$ENVF" 2>/dev/null; then
        awk -v k="$key" -v v="$val" 'index($0, k "=") == 1 { print k "=" v; next } { print }' "$ENVF" > "$tmp"
    else
        { cat "$ENVF" 2>/dev/null || true; echo "$key=$val"; } > "$tmp"
    fi
    cat "$tmp" > "$ENVF"
    rm -f "$tmp"
}

backup() {   # backup FILE...: copy into the backup folder (created on first use)
    local f
    for f in "$@"; do
        [ -e "$f" ] || continue
        mkdir -p "$BACKUP"
        cp -a "$f" "$BACKUP/$(basename "$f")"
    done
}

free_port() { python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }

free_port_from() {   # the first TCP port >= $1 that nothing listens on
    python3 - "$1" <<'PY'
import socket
import sys

port = int(sys.argv[1])
while True:
    s = socket.socket()
    try:
        s.bind(("0.0.0.0", port))
        s.close()
        print(port)
        break
    except OSError:
        s.close()
        port += 1
PY
}

# HTTP status of the panel's login page
probe() {   # probe HOST PORT SCHEME
    curl -ks -o /dev/null -m 5 -w '%{http_code}' "$3://$1:$2/login/" 2>/dev/null || true
}

wait_for_panel() {   # wait_for_panel HOST PORT SCHEME SECONDS
    local i code
    for ((i = 0; i < $4; i++)); do
        code="$(probe "$1" "$2" "$3")"
        [ "$code" = 200 ] && return 0
        sleep 1
    done
    return 1
}

local_host() {   # the address to knock on for a PANEL_BIND host: 0.0.0.0 / :: mean "every address", so use loopback
    case "$1" in ''|0.0.0.0|::|'[::]') echo 127.0.0.1 ;; *) echo "$1" ;; esac
}

# ------------------------------------------------------------------ the VPN
say "Checking the VPN"
command -v brooog-ikev2 >/dev/null || warn "brooog-ikev2 not found - install the VPN first"
if [ -f "$ROOT/etc/brooog-ikev2.conf" ]; then
    AUTHS="$(sed -n 's/^AUTH="\(.*\)"$/\1/p' "$ROOT/etc/brooog-ikev2.conf")"
    case ",${AUTHS:-eap,psk,cert}," in *,cert,*) ;; *) warn "certificate (Android file) logins are OFF on the server. To use them: brooog-ikev2 --auth ${AUTHS:+$AUTHS,}cert (re-runs its install; strongSwan restarts)";; esac
    case ",${AUTHS:-eap,psk,cert}," in *,eap,*) ;; *) warn "username + password logins are OFF on the server. To use them: brooog-ikev2 --auth ${AUTHS:+$AUTHS,}eap";; esac
fi
[ "$TEST" = 1 ] || [ -S /var/run/charon.vici ] || warn "strongSwan control socket /var/run/charon.vici not found - traffic counting won't work until it exists"

# ------------------------------------------------------------------ packages, user, folders, code
if [ "$TEST" != 1 ]; then
    say "Packages"
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv python3-pip curl openssl >/dev/null
fi

say "User and folders"
id ikevpanel >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin ikevpanel
mkdir -p "$APP" "$DATA" "$SBIN" "$BIN" "$SYSD"
chown ikevpanel:ikevpanel "$DATA"
chmod 2770 "$DATA"   # setgid: files the root worker creates here keep group ikevpanel
# shared counters of the web workers (login lockout, customer-link rate limit); only the web user writes here
# pictures of the setup page (/i/<token>, /g) and the strongSwan APK, uploaded in Settings: also written by the web user only
for dir in "$DATA/cache" "$DATA/guide" "$DATA/apk"; do
    mkdir -p "$dir"
    chown ikevpanel:ikevpanel "$dir"
    chmod 2770 "$dir"
done
# the IKEv2 app is no longer hosted by the panel (Google Play only): drop an APK uploaded by an older version
if [ -f "$DATA/apk/ikev2.apk" ]; then
    rm -f "$DATA/apk/ikev2.apk"
    ok "removed $DATA/apk/ikev2.apk (the IKEv2 app is Google Play only now; its stored details go with the migration)"
fi

# --- an existing public setup made by hand? Read it BEFORE anything is replaced.
LEGACY_DROPIN=""
LEGACY_CERT=""
LEGACY_KEY=""
LEGACY_RULE=""
LEGACY_SRC=""
if [ -d "$DROPIN_DIR" ]; then
    LEGACY_DROPIN="$(grep -l -e '--certfile' -e '--keyfile' -e 'iptables' "$DROPIN_DIR"/*.conf 2>/dev/null | head -n 1 || true)"
fi
if [ -n "$LEGACY_DROPIN" ]; then
    say "Found a hand-made public HTTPS setup ($LEGACY_DROPIN)"
    LEGACY_CERT="$(sed -n 's/.*--certfile[ =]\([^ ]*\).*/\1/p' "$LEGACY_DROPIN" | head -n 1)"
    LEGACY_KEY="$(sed -n 's/.*--keyfile[ =]\([^ ]*\).*/\1/p' "$LEGACY_DROPIN" | head -n 1)"
    # the iptables rule its ExecStartPre adds, e.g. "-I INPUT -p tcp --dport 8090 -j ACCEPT" (kept to remove the duplicate later)
    LEGACY_RULE="$(sed -n 's/.*iptables[^ ]* *-[IA] INPUT *\(.*-j ACCEPT\).*/\1/p' "$LEGACY_DROPIN" | tail -n 1 | sed 's/^[0-9][0-9]* *//')"
    case "$LEGACY_RULE" in *--dport*) case "$LEGACY_RULE" in *--comment*) LEGACY_RULE="" ;; esac ;; *) LEGACY_RULE="" ;; esac
    if [ -f "$SBIN/ikevpanel-cert" ]; then
        # the first /path/.../letsencrypt/live/NAME in the old script (not the "SRC=" or "cp " in front of it)
        LEGACY_SRC="$(grep -oE "/[^ \"'=]*/letsencrypt/live/[^/ \"']+" "$SBIN/ikevpanel-cert" | head -n 1 || true)"
    fi
    backup "$ENVF" "$LEGACY_DROPIN" "$SBIN/ikevpanel-cert" "$SYSD/ikevpanel-cert.service" "$SYSD/ikevpanel-cert.timer" "$SYSD/ikevpanel-web.service"
    echo "    certificate: ${LEGACY_CERT:-?}"
    echo "    key:         ${LEGACY_KEY:-?}"
    echo "    sync source: ${LEGACY_SRC:-(none found)}"
    echo "    backup:      $BACKUP"
fi

say "Code -> $APP"
# Only what the server runs (an allowlist): the Django project and app (the built admin app lives in vpn/static),
# translations, deploy's units and scripts. Never the admin app's sources (frontend/), tests, dev tools, docs, CI,
# local data, guide-assets, APKs or zips.
CODE_PATHS=(manage.py requirements.txt panel vpn locale deploy)
[ -f "$SRC/LICENSE" ] && CODE_PATHS+=(LICENSE)
[ -f "$SRC/README.md" ] && CODE_PATHS+=(README.md)
CODE_EXCLUDES=(--exclude=vpn/tests --exclude=deploy/tests --exclude=deploy/tools --exclude='__pycache__' --exclude='*.pyc'
    --exclude='*.zip' --exclude='*.apk' --exclude='*.apks' --exclude='*.xapk' --exclude='.DS_Store')
tar -C "$SRC" "${CODE_EXCLUDES[@]}" -cf - "${CODE_PATHS[@]}" | tar -C "$APP" -xf -
# older installs copied everything: drop what is not needed any more (venv and the data folder are elsewhere / kept)
for old in frontend docs .github vpn/tests deploy/tests deploy/tools requirements-dev.txt; do
    [ -e "$APP/$old" ] && rm -rf "${APP:?}/$old"
done
ok "code copied: $(find "$APP" -path "$APP/venv" -prune -o -type f -print | wc -l) files, $(du -sh --exclude=venv "$APP" | cut -f1)"
chown -R root:root "$APP"   # the web user can read the code but not change it
chmod 755 "$APP/deploy/run-web.sh"

if [ "$TEST" != 1 ]; then
    say "Python packages"
    [ -x "$APP/venv/bin/python" ] || python3 -m venv "$APP/venv"
    "$APP/venv/bin/pip" install -q --upgrade pip
    "$APP/venv/bin/pip" install -q -r "$APP/requirements.txt"
fi

# ------------------------------------------------------------------ settings file
if [ ! -f "$ENVF" ]; then
    say "Settings -> $ENVF"
    PORT="$(free_port_from 8000)"
    SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')"
    cat > "$ENVF" <<EOF
DJANGO_SECRET_KEY=$SECRET
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost
PANEL_DATA_DIR=$DATA
PANEL_BIND=127.0.0.1:$PORT
VPN_BACKEND=brooog
# Empty = use HOST from /etc/brooog-ikev2.conf automatically. Only set this to override it.
VPN_SERVER_ADDRESS=
WORKER_INTERVAL=30
# brooog-ikev2 commands (checked against brooog-ikev2.sh 2.0). {password} is optional for --add-user.
VPN_ADD_USER_CMD="brooog-ikev2 --add-user {username} {password}"
VPN_DEL_USER_CMD="brooog-ikev2 --del-user {username}"
VPN_ADD_CERT_CMD="brooog-ikev2 --add-cert {username}"
VPN_DEL_CERT_CMD="brooog-ikev2 --del-cert {username}"
VPN_PSK_NEW_CMD="brooog-ikev2 --psk new"
# Where brooog-ikev2 keeps its files (the worker, running as root, reads them):
VPN_CLIENT_DIR=/root/ikev2-client
VPN_CERT_CLIENTS_DIR=/etc/brooog-ikev2/clients
VPN_PSK_FILE=/etc/swanctl/conf.d/brooog-psk.conf
VPN_USERS_FILE=/etc/swanctl/conf.d/brooog-users.conf
VPN_CONF_FILE=/etc/brooog-ikev2.conf
VPN_SERVICE_NAME=strongswan
# Live connections (they contain public IPs): kept in memory (/run), rewritten each cycle, never a history.
PANEL_LIVE_FILE=/run/ikevpanel/live.json

# --- Opening the panel to the internet with HTTPS (optional; by default it listens on this server only) ---
# 1. PANEL_BIND=0.0.0.0:8090   (the installer opens that TCP port in the firewall; 80, 443 and 3000 are refused)
# 2. PANEL_HTTPS=1 and the two TLS files below. They can be synced from a Let's Encrypt folder by ikevpanel-cert.
# 3. DJANGO_ALLOWED_HOSTS and DJANGO_CSRF_TRUSTED_ORIGINS must name the address you browse to.
# Or change port and address later on the panel's Settings page.
#PANEL_HTTPS=1
#PANEL_TLS_CERT=/var/lib/ikevpanel/panel.crt
#PANEL_TLS_KEY=/var/lib/ikevpanel/panel.key
#PANEL_TLS_SOURCE_DIR=/etc/letsencrypt/live/example.com
#DJANGO_CSRF_TRUSTED_ORIGINS=https://example.com:8090
EOF
    chown root:ikevpanel "$ENVF"
    chmod 640 "$ENVF"
    # The one-command installer (install.sh in the repository root) opens the panel to the internet right away:
    # IKEVPANEL_PUBLIC_ADDRESS (domain or IP) and IKEVPANEL_PUBLIC_PORT. Only used for a NEW settings file.
    if [ -n "${IKEVPANEL_PUBLIC_PORT:-}" ] && [ -n "${IKEVPANEL_PUBLIC_ADDRESS:-}" ]; then
        PUB_ADDR="$IKEVPANEL_PUBLIC_ADDRESS"
        PUB_PORT="$IKEVPANEL_PUBLIC_PORT"
        say "Public HTTPS access on https://$PUB_ADDR:$PUB_PORT"
        env_set PANEL_BIND "0.0.0.0:$PUB_PORT"
        env_set DJANGO_ALLOWED_HOSTS "$PUB_ADDR,127.0.0.1,localhost"
        env_set DJANGO_CSRF_TRUSTED_ORIGINS "https://$PUB_ADDR:$PUB_PORT"
        env_set PANEL_HTTPS 1
        env_set PANEL_TLS_CERT "$DATA/panel.crt"
        env_set PANEL_TLS_KEY "$DATA/panel.key"
        LE_DIR="$ROOT/etc/letsencrypt/live/$PUB_ADDR"
        if [ -f "$LE_DIR/fullchain.pem" ] && [ -f "$LE_DIR/privkey.pem" ]; then
            # synced now and every day by ikevpanel-cert (below); certbot's own files are only read
            env_set PANEL_TLS_SOURCE_DIR "$LE_DIR"
            ok "Let's Encrypt certificate found: $LE_DIR (kept in sync every day)"
        else
            case "$PUB_ADDR" in
                *[!0-9.]*) SAN="DNS:$PUB_ADDR" ;;
                *) SAN="IP:$PUB_ADDR" ;;
            esac
            openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 -subj "/CN=$PUB_ADDR" \
                -addext "subjectAltName=$SAN" -keyout "$DATA/panel.key" -out "$DATA/panel.crt" >/dev/null 2>&1 \
                || die "could not make a self-signed certificate (is openssl installed?)"
            chown root:ikevpanel "$DATA/panel.crt" "$DATA/panel.key"
            chmod 640 "$DATA/panel.crt" "$DATA/panel.key"
            ok "self-signed certificate for $PUB_ADDR (the browser warns once; a Let's Encrypt folder for it is used instead when it exists)"
        fi
    fi
else
    # an existing install: keep every value, only add what the new mechanism needs
    if [ -n "$LEGACY_DROPIN" ]; then
        say "Moving the hand-made values into $ENVF"
        [ -z "$(env_get PANEL_TLS_CERT)" ] && [ -n "$LEGACY_CERT" ] && env_set PANEL_TLS_CERT "$LEGACY_CERT"
        [ -z "$(env_get PANEL_TLS_KEY)" ] && [ -n "$LEGACY_KEY" ] && env_set PANEL_TLS_KEY "$LEGACY_KEY"
        [ -z "$(env_get PANEL_TLS_SOURCE_DIR)" ] && [ -n "$LEGACY_SRC" ] && env_set PANEL_TLS_SOURCE_DIR "$LEGACY_SRC"
        if [ -z "$(env_get PANEL_BIND)" ]; then
            LEGACY_BIND="$(sed -n 's/.*--bind[ =]\([^ ]*\).*/\1/p' "$LEGACY_DROPIN" | head -n 1)"
            # shellcheck disable=SC2016  # the drop-in may contain the literal text ${PANEL_BIND}, which is not an address
            [ -n "$LEGACY_BIND" ] && [ "$LEGACY_BIND" != '${PANEL_BIND}' ] && env_set PANEL_BIND "$LEGACY_BIND"
        fi
        [ -n "$(env_get PANEL_TLS_CERT)" ] && [ -z "$(env_get PANEL_HTTPS)" ] && env_set PANEL_HTTPS 1
        ok "kept PANEL_BIND=$(env_get PANEL_BIND), the allowed hosts and the certificate paths"
    fi
    [ -n "$(env_get PANEL_LIVE_FILE)" ] || true   # the built-in default (/run/ikevpanel/live.json) applies
fi
chown root:ikevpanel "$ENVF" 2>/dev/null || true

# ------------------------------------------------------------------ helper scripts and units
say "Helper scripts and services"
install -m 755 "$APP/deploy/ikevpanel-fw" "$SBIN/ikevpanel-fw"
install -m 755 "$APP/deploy/ikevpanel-cert" "$SBIN/ikevpanel-cert"
cp "$APP/deploy/ikevpanel-web.service" "$APP/deploy/ikevpanel-worker.service" "$APP/deploy/ikevpanel-fw.service" \
   "$APP/deploy/ikevpanel-cert.service" "$APP/deploy/ikevpanel-cert.timer" "$SYSD/"

install -m 755 "$APP/deploy/ikevpanel-menu" "$BIN/ikevpanel"   # the "ikevpanel" menu (status, restart, update, ...)
cat > "$BIN/ikevpanel-manage" <<EOF
#!/bin/sh
# Django management commands with the panel's settings. Runs as the web user unless you pass --as-root first.
set -a; . "$ENVF"; set +a
cd "$APP"
if [ "\$1" = "--as-root" ]; then shift; exec "$APP/venv/bin/python" manage.py "\$@"; fi
exec runuser -u ikevpanel -- "$APP/venv/bin/python" manage.py "\$@"
EOF
chmod 755 "$BIN/ikevpanel-manage"

# the helpers read the env file from IKEVPANEL_ENV (a real server uses the default /etc/ikevpanel.env)
export IKEVPANEL_ENV="$ENVF"

say "Database and static files"
"$BIN/ikevpanel-manage" migrate --noinput
"$BIN/ikevpanel-manage" --as-root collectstatic --noinput -v0

systemctl daemon-reload
systemctl enable ikevpanel-web ikevpanel-worker ikevpanel-fw >/dev/null 2>&1 || true

say "Brute-force protection (rate limit on new IKE connections)"
# Short numeric passwords are easy to guess, so each source address gets a limit on NEW IKE connections. The rule is in the
# iptables raw table (tagged "ikevpanel"); ikevpanel-fw.service puts it back at every boot and the worker keeps it equal to
# the Settings page. brooog's own rules are never touched.
if "$BIN/ikevpanel-manage" --as-root ike_limit apply; then
    ok "rate limit in place (change or turn it off on the Settings page)"
else
    warn "could not apply the rate limit now (is iptables available, as root?). The worker retries every cycle and shows the reason on the Settings page."
fi

# ------------------------------------------------------------------ certificate sync (Let's Encrypt -> the panel's files)
if [ -n "$(env_get PANEL_TLS_SOURCE_DIR)" ]; then
    say "Certificate sync from $(env_get PANEL_TLS_SOURCE_DIR)"
    if "$SBIN/ikevpanel-cert"; then
        systemctl enable --now ikevpanel-cert.timer >/dev/null 2>&1 || true
        ok "ikevpanel-cert.timer syncs it every day (restarting the panel only when it changes)"
    else
        warn "the first certificate sync failed; the panel keeps using the files it has now"
    fi
fi

# ------------------------------------------------------------------ moving off the hand-made drop-in
check_new_mechanism() {
    # Starts the panel with the NEW launcher (run-web.sh + the env file) on a spare local port and asks for the
    # login page. The running panel is not touched.
    local port scheme pid code=""
    port="$(free_port)"
    scheme=http
    [ -n "$(env_get PANEL_TLS_CERT)" ] && scheme=https
    if [ -n "$(env_get PANEL_TLS_CERT)" ]; then
        local f
        for f in "$(env_get PANEL_TLS_CERT)" "$(env_get PANEL_TLS_KEY)"; do
            if ! runuser -u ikevpanel -- test -r "$f"; then
                warn "the web user cannot read $f"
                return 1
            fi
        done
    fi
    "$SBIN/ikevpanel-fw" check >/dev/null || { warn "ikevpanel-fw cannot use PANEL_BIND=$(env_get PANEL_BIND)"; return 1; }
    ( set -a
      # shellcheck source=/dev/null
      . "$ENVF"
      set +a
      export PANEL_BIND="127.0.0.1:$port"
      exec runuser -u ikevpanel -- "$APP/deploy/run-web.sh" >/dev/null 2>&1 ) &
    pid=$!
    if wait_for_panel 127.0.0.1 "$port" "$scheme" 25; then code=200; fi
    pkill -TERM -P "$pid" 2>/dev/null || true
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    [ "$code" = 200 ]
}

remove_old_iptables_rule() {
    [ -n "$LEGACY_RULE" ] || return 0
    command -v iptables >/dev/null 2>&1 || return 0
    local n=0
    # shellcheck disable=SC2086  # the rule is a list of plain words taken from the old drop-in
    while iptables -D INPUT $LEGACY_RULE 2>/dev/null && [ "$n" -lt 5 ]; do n=$((n + 1)); done
    [ "$n" -gt 0 ] && ok "removed the old untagged firewall rule ($LEGACY_RULE); the managed one stays"
    return 0
}

migrate_legacy() {
    say "Trying the new web launcher before removing the hand-made drop-in"
    if ! check_new_mechanism; then
        warn "the new launcher did NOT come up on a test port: the hand-made drop-in is left in place, nothing was removed"
        MIGRATION_NOTE="The hand-made drop-in $LEGACY_DROPIN is still active. See above why the new launcher failed, fix it, and run this installer again."
        return 0
    fi
    ok "the new launcher serves the panel (certificate, key and settings work)"

    local port scheme bind host
    bind="$(env_get PANEL_BIND)"
    port="${bind##*:}"
    host="$(local_host "${bind%:*}")"
    scheme=http
    [ -n "$(env_get PANEL_TLS_CERT)" ] && scheme=https

    backup "$LEGACY_DROPIN"
    rm -f "$LEGACY_DROPIN"
    rmdir "$DROPIN_DIR" 2>/dev/null || true
    systemctl daemon-reload
    systemctl restart ikevpanel-web

    if wait_for_panel "$host" "$port" "$scheme" 30; then
        ok "ikevpanel-web is running on the new mechanism (port $port, $scheme)"
        remove_old_iptables_rule
        MIGRATION_NOTE="Moved to PANEL_TLS_* in $ENVF. The old drop-in is saved in $BACKUP."
    else
        warn "ikevpanel-web did not answer on port $port after the switch: putting the hand-made drop-in back"
        mkdir -p "$DROPIN_DIR"
        cp -a "$BACKUP/$(basename "$LEGACY_DROPIN")" "$LEGACY_DROPIN"
        systemctl daemon-reload
        systemctl restart ikevpanel-web
        MIGRATION_NOTE="The switch failed and was rolled back; the hand-made drop-in is active again. Check: journalctl -u ikevpanel-web -n 50"
    fi
}

# ------------------------------------------------------------------ start
say "Services"
systemctl restart ikevpanel-worker
if [ -n "$LEGACY_DROPIN" ]; then
    # The old drop-in overrides ExecStart, so the new launcher is only tried on a spare port and the live
    # service keeps running untouched until the new mechanism is proven.
    systemctl restart ikevpanel-web
    migrate_legacy
else
    systemctl restart ikevpanel-web
fi

if ! "$BIN/ikevpanel-manage" shell -c "from django.contrib.auth.models import User; import sys; sys.exit(0 if User.objects.filter(is_superuser=True).exists() else 1)"; then
    if [ -n "${IKEVPANEL_ADMIN_USER:-}" ] && [ -n "${IKEVPANEL_ADMIN_PASSWORD:-}" ]; then
        say "Panel login: creating the admin $IKEVPANEL_ADMIN_USER (from IKEVPANEL_ADMIN_USER / IKEVPANEL_ADMIN_PASSWORD)"
        DJANGO_SUPERUSER_PASSWORD="$IKEVPANEL_ADMIN_PASSWORD" "$BIN/ikevpanel-manage" createsuperuser --noinput --username "$IKEVPANEL_ADMIN_USER" --email "${IKEVPANEL_ADMIN_EMAIL:-admin@localhost}"
    else
        say "Panel login (pick a username and a strong password)"
        "$BIN/ikevpanel-manage" createsuperuser --email ""
    fi
fi

say "Check"
"$BIN/ikevpanel-manage" --as-root vpn_check || true

BIND="$(env_get PANEL_BIND)"
PORT="${BIND##*:}"
HOST_PART="${BIND%:*}"
SCHEME=http
[ -n "$(env_get PANEL_TLS_CERT)" ] && SCHEME=https
ADDR="$(env_get VPN_SERVER_ADDRESS)"
[ -n "$ADDR" ] || ADDR="$(sed -n 's/^HOST="\(.*\)"$/\1/p' "$ROOT/etc/brooog-ikev2.conf" 2>/dev/null || true)"
FIRST_HOST="$(env_get DJANGO_ALLOWED_HOSTS | tr ',' '\n' | grep -v -e '^127\.' -e '^localhost$' | head -n 1 || true)"

echo
echo "Done."
[ -z "$MIGRATION_NOTE" ] || echo "Note: $MIGRATION_NOTE"
case "$HOST_PART" in
    127.*|localhost)
        echo "The panel listens only on this server ($BIND), not on the internet."
        echo "On your own computer run:"
        echo
        echo "    ssh -L $PORT:127.0.0.1:$PORT root@${ADDR:-YOUR_SERVER}"
        echo
        echo "and while that stays open, browse to  $SCHEME://127.0.0.1:$PORT"
        ;;
    *)
        echo "The panel is public: $SCHEME://${FIRST_HOST:-${ADDR:-YOUR_SERVER}}:$PORT/"
        echo "(The firewall rule for TCP $PORT is managed by ikevpanel-fw; the Settings page can change port and address.)"
        ;;
esac
echo
echo "Logs:  journalctl -u ikevpanel-worker -f      journalctl -u ikevpanel-web -f"
echo "Type  ikevpanel  for the menu (status, restart, login info, port, update, backup, ...)."
