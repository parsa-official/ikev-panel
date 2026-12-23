#!/usr/bin/env bash
# Runs deploy/install.sh against a SANDBOX that imitates a server where the panel was made public by hand
# (drop-in with --certfile/--keyfile and an iptables line, a hand-made certificate script and timer), plus a fresh
# server. Nothing outside a temporary folder is touched: a tiny fake systemctl/iptables stands in for the real ones,
# but the real gunicorn really starts, so "the panel answers over HTTPS" is checked for real.
#
#   bash deploy/tests/test-install.sh          (needs the project's venv, openssl, curl, python3)
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
PASS=0
FAIL=0
T=""

pass() { PASS=$((PASS + 1)); printf '  \033[32mPASS\033[0m  %s\n' "$*"; }
fail() { FAIL=$((FAIL + 1)); printf '  \033[31mFAIL\033[0m  %s\n' "$*"; }
check() { local name="$1"; shift; if "$@"; then pass "$name"; else fail "$name"; fi; }
section() { printf '\n\033[1m%s\033[0m\n' "$*"; }

cleanup() {
    if [ -n "$T" ] && [ -d "$T" ]; then
        for pf in "$T"/*/state/web.pid; do
            [ -f "$pf" ] && kill "$(cat "$pf")" 2>/dev/null
        done
        sleep 0.5
        rm -rf "$T"
    fi
}
trap cleanup EXIT

[ -x "$REPO/venv/bin/gunicorn" ] || { echo "needs $REPO/venv with the requirements installed"; exit 2; }
T="$(mktemp -d)"

free_port() { python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }

# ---------------------------------------------------------------------------------------------------- sandbox builder
build_sandbox() {   # build_sandbox NAME  -> sets R STATE FAKE
    local name="$1"
    R="$T/$name/root"; STATE="$T/$name/state"; FAKE="$T/$name/fakebin"
    mkdir -p "$R/etc/systemd/system" "$R/usr/local/sbin" "$R/usr/local/bin" "$R/var/lib/ikevpanel" "$R/opt" "$R/root" "$STATE" "$FAKE"
    : > "$STATE/iptables"
    : > "$STATE/systemctl.log"

    # --- fake commands
    cat > "$FAKE/iptables" <<'EOF'
#!/usr/bin/env bash
# fake iptables: rules live in $STATE/iptables as "-A CHAIN args". Supports -C -I -A -D -S.
F="$FAKE_STATE/iptables"
if [ "${1:-}" = "-t" ]; then
  [ "$2" = filter ] || F="$FAKE_STATE/iptables.$2"
  shift 2
fi
touch "$F"
op="${1:-}"; chain="${2:-}"; shift 2 2>/dev/null || true
case "$op" in
  -S) [ -z "$chain" ] || { echo "-P $chain ACCEPT"; grep "^-A $chain " "$F" || true; } ;;
  -C) grep -qxF -- "-A $chain $*" "$F" ;;
  -D) grep -qxF -- "-A $chain $*" "$F" || exit 1
      awk -v want="-A $chain $*" '$0 == want && !done { done = 1; next } { print }' "$F" > "$F.tmp" && mv "$F.tmp" "$F" ;;
  -A) echo "-A $chain $*" >> "$F" ;;
  -I) case "${1:-}" in ''|*[!0-9]*) ;; *) shift ;; esac
      { echo "-A $chain $*"; cat "$F"; } > "$F.tmp" && mv "$F.tmp" "$F" ;;
  *) exit 0 ;;
esac
EOF
    cat > "$FAKE/systemctl" <<'EOF'
#!/usr/bin/env bash
# fake systemctl. Only ikevpanel-web is really run: its unit and drop-ins are read like systemd would
# (a later ExecStart= replaces an earlier one, an empty ExecStart= clears it), so a drop-in really overrides.
S="$FAKE_STATE"
echo "$*" >> "$S/systemctl.log"
args=()
for a in "$@"; do case "$a" in --no-block|--now|--quiet|-q|--no-pager) ;; *) args+=("$a") ;; esac; done
verb="${args[0]:-}"; unit="${args[1]:-}"

alive() { [ -f "$S/web.pid" ] && kill -0 "$(cat "$S/web.pid")" 2>/dev/null; }
stop_web() {
    if alive; then
        pid="$(cat "$S/web.pid")"
        pkill -TERM -P "$pid" 2>/dev/null; kill -TERM "$pid" 2>/dev/null
        for _ in $(seq 1 50); do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
        kill -KILL "$pid" 2>/dev/null
    fi
    rm -f "$S/web.pid"
}
rewrite() { sed -e "s#\(^\|[ =+]\)/opt/ikevpanel#\1$FAKE_APP#g" -e "s#\(^\|[ =+]\)/usr/local/sbin#\1$FAKE_SBIN#g" -e "s#\(^\|[ =+]\)/var/lib/ikevpanel#\1$FAKE_DATA#g" -e "s#\(^\|[ =+]\)/usr/sbin/iptables#\1iptables#g"; }
start_web() {
    stop_web
    local main="$FAKE_SYSD/ikevpanel-web.service" files=() f line exec_start="" pres=()
    files+=("$main"); for f in "$FAKE_SYSD"/ikevpanel-web.service.d/*.conf; do [ -f "$f" ] && files+=("$f"); done
    for f in "${files[@]}"; do
        while IFS= read -r line; do
            case "$line" in
                ExecStart=) exec_start="" ;;
                ExecStart=*) exec_start="${line#ExecStart=}" ;;
                ExecStartPre=*) pres+=("${line#ExecStartPre=}") ;;
            esac
        done < "$f"
    done
    if [ -f "$S/break_new" ] && [ ! -d "$FAKE_SYSD/ikevpanel-web.service.d" ]; then
        echo "fake systemd: simulated failure of the new mechanism" >> "$S/web.log"; exit 0
    fi
    exec_start="$(printf '%s' "$exec_start" | rewrite)"
    for p in "${pres[@]}"; do
        p="${p#[-+@:!]}"; p="${p#[-+@:!]}"
        ( set -a; . "$FAKE_ENV"; set +a; export IKEVPANEL_ENV="$FAKE_ENV"; eval "$(printf '%s' "$p" | rewrite)" ) >> "$S/web.log" 2>&1 || true
    done
    # the pid file gets the pid of the process that ends up running the server (bash -c ... exec)
    ( cd "$FAKE_APP" && exec setsid bash -c 'echo $$ > "$FAKE_STATE/web.pid"; set -a; . "$FAKE_ENV"; set +a; export IKEVPANEL_ENV="$FAKE_ENV"; eval exec '"$exec_start" >> "$S/web.log" 2>&1 ) &
    for _ in $(seq 1 50); do [ -s "$S/web.pid" ] && break; sleep 0.1; done
}

case "$verb" in
    daemon-reload|enable|disable|start-timer) exit 0 ;;
    is-active) alive && { echo active; exit 0; } || { echo inactive; exit 3; } ;;
    restart|start) [ "$unit" = ikevpanel-web ] && start_web; exit 0 ;;
    try-restart) if [ "$unit" = ikevpanel-web ] && alive; then start_web; fi; exit 0 ;;
    stop) [ "$unit" = ikevpanel-web ] && stop_web; exit 0 ;;
    *) exit 0 ;;
esac
EOF
    cat > "$FAKE/runuser" <<'EOF'
#!/usr/bin/env bash
# fake runuser: runs the command as the current user. FAKE_RUNUSER_DENY=<file>: "the web user cannot read that file".
[ "${1:-}" = "-u" ] && shift 2
[ "${1:-}" = "--" ] && shift
if [ -n "${FAKE_RUNUSER_DENY:-}" ] && [ "${1:-}" = test ] && [ "${2:-}" = -r ] && [ "${3:-}" = "$FAKE_RUNUSER_DENY" ]; then exit 1; fi
exec "$@"
EOF
    printf '#!/bin/sh\nexit 0\n' > "$FAKE/useradd"
    printf '#!/bin/sh\nexit 0\n' > "$FAKE/chown"
    printf '#!/bin/sh\nexit 0\n' > "$FAKE/chgrp"
    cat > "$FAKE/id" <<'EOF'
#!/bin/sh
[ "${1:-}" = ikevpanel ] && exit 0
exec /usr/bin/id "$@"
EOF
    # a server has no Node.js: the admin app is committed prebuilt. Any call to node/npm is recorded (and fails).
    for tool in node npm npx; do
        printf '#!/bin/sh\necho "%s $*" >> "%s/node-calls"\nexit 127\n' "$tool" "$STATE" > "$FAKE/$tool"
    done
    chmod +x "$FAKE"/*

    # env the fake commands need
    export FAKE_STATE="$STATE" FAKE_APP="$R/opt/ikevpanel" FAKE_SBIN="$R/usr/local/sbin" FAKE_DATA="$R/var/lib/ikevpanel"
    export FAKE_SYSD="$R/etc/systemd/system" FAKE_ENV="$R/etc/ikevpanel.env"
    unset FAKE_RUNUSER_DENY
}

make_cert() {   # make_cert DIR CN : a self-signed fullchain.pem + privkey.pem
    mkdir -p "$1"
    openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=$2" -keyout "$1/privkey.pem" -out "$1/fullchain.pem" >/dev/null 2>&1
}

served_fingerprint() {   # the certificate the panel serves on a port right now
    echo | openssl s_client -connect "127.0.0.1:$1" 2>/dev/null | openssl x509 -noout -fingerprint -sha256 2>/dev/null
}
file_fingerprint() { openssl x509 -in "$1" -noout -fingerprint -sha256 2>/dev/null; }

http_code() { curl -ks -o /dev/null -m 5 -w '%{http_code}' "$1" 2>/dev/null; }
waitfor() {   # waitfor URL
    for _ in $(seq 1 30); do [ "$(http_code "$1")" = 200 ] && return 0; sleep 1; done
    return 1
}

legacy_sandbox() {   # a server like production: public HTTPS made by hand
    build_sandbox "$1"
    PORT="$(free_port)"
    LE="$R/etc/letsencrypt/live/vpn.example.com"
    make_cert "$LE" vpn.example.com
    mkdir -p "$R/etc/letsencrypt/renewal-hooks/deploy" "$R/etc/letsencrypt/renewal" "$R/etc/docker" "$R/etc/nginx"
    echo "renew_before_expiry = 30 days" > "$R/etc/letsencrypt/renewal/vpn.example.com.conf"
    printf '#!/bin/sh\n%s/usr/local/sbin/ikevpanel-cert\n' "$R" > "$R/etc/letsencrypt/renewal-hooks/deploy/ikevpanel-cert"
    echo '{"iptables": true}' > "$R/etc/docker/daemon.json"
    echo "server { listen 80; listen 443 ssl; }" > "$R/etc/nginx/nginx.conf"
    # the other projects' firewall rules (ports 80, 443, 3000) and Docker's own chain: must survive everything
    cat > "$STATE/iptables" <<EOF
-A INPUT -p tcp --dport 80 -j ACCEPT
-A INPUT -p tcp --dport 443 -j ACCEPT
-A INPUT -p tcp --dport 3000 -j ACCEPT
-A DOCKER-USER -j RETURN
EOF
    # raw table: Docker's and brooog's own rules (the IKE rate limit must sit next to them and never touch them)
    cat > "$STATE/iptables.raw" <<EOF
-A PREROUTING -d 172.17.0.2/32 ! -i docker0 -j DROP
-A PREROUTING -p udp --dport 4500 -m comment --comment brooog-ikev2 -j ACCEPT
EOF
    # the panel's code (an older copy), the settings file, the certificate the panel serves
    mkdir -p "$R/opt/ikevpanel"
    tar -C "$REPO" --exclude=./data --exclude=./staticfiles --exclude=./venv --exclude=./.git --exclude='__pycache__' --exclude=./frontend/node_modules --exclude=./frontend/screenshots --exclude=./frontend/test-results -cf - . | tar -C "$R/opt/ikevpanel" -xf -
    ln -s "$REPO/venv" "$R/opt/ikevpanel/venv"
    cp "$LE/fullchain.pem" "$R/var/lib/ikevpanel/panel.crt"; cp "$LE/privkey.pem" "$R/var/lib/ikevpanel/panel.key"
    chmod 640 "$R/var/lib/ikevpanel/panel.crt" "$R/var/lib/ikevpanel/panel.key"
    cat > "$R/etc/ikevpanel.env" <<EOF
DJANGO_SECRET_KEY=prod-secret-key-with-=-signs
DJANGO_ALLOWED_HOSTS=203.0.113.10,vpn.example.com,127.0.0.1,localhost
DJANGO_CSRF_TRUSTED_ORIGINS=https://203.0.113.10:$PORT,https://vpn.example.com:$PORT
PANEL_DATA_DIR=$R/var/lib/ikevpanel
PANEL_BIND=0.0.0.0:$PORT
PANEL_HTTPS=1
VPN_BACKEND=brooog
VPN_SERVER_ADDRESS=203.0.113.10
WORKER_INTERVAL=30
VPN_ADD_USER_CMD="brooog-ikev2 --add-user {username} {password}"
EOF
    chmod 640 "$R/etc/ikevpanel.env"
    # the OLD main unit (what a previous install.sh wrote) and the hand-made drop-in
    cat > "$R/etc/systemd/system/ikevpanel-web.service" <<'EOF'
[Service]
ExecStart=/opt/ikevpanel/venv/bin/gunicorn panel.wsgi:application --bind ${PANEL_BIND} --workers 2 --timeout 60 --access-logfile -
EOF
    mkdir -p "$R/etc/systemd/system/ikevpanel-web.service.d"
    cat > "$R/etc/systemd/system/ikevpanel-web.service.d/public.conf" <<EOF
[Service]
ExecStart=
ExecStart=/opt/ikevpanel/venv/bin/gunicorn panel.wsgi:application --bind \${PANEL_BIND} --workers 2 --timeout 60 --access-logfile - --certfile $R/var/lib/ikevpanel/panel.crt --keyfile $R/var/lib/ikevpanel/panel.key
ExecStartPre=+/usr/sbin/iptables -I INPUT -p tcp --dport $PORT -j ACCEPT
EOF
    # the hand-made certificate script, service and timer
    cat > "$R/usr/local/sbin/ikevpanel-cert" <<EOF
#!/bin/sh
# hand-made: copy the Let's Encrypt files for vpn.example.com and restart the panel when they changed
SRC=$LE
cmp -s \$SRC/fullchain.pem $R/var/lib/ikevpanel/panel.crt && exit 0
cp \$SRC/fullchain.pem $R/var/lib/ikevpanel/panel.crt; cp \$SRC/privkey.pem $R/var/lib/ikevpanel/panel.key
systemctl restart ikevpanel-web
EOF
    chmod 755 "$R/usr/local/sbin/ikevpanel-cert"
    printf '[Service]\nType=oneshot\nExecStart=/usr/local/sbin/ikevpanel-cert\n' > "$R/etc/systemd/system/ikevpanel-cert.service"
    printf '[Timer]\nOnCalendar=daily\n[Install]\nWantedBy=timers.target\n' > "$R/etc/systemd/system/ikevpanel-cert.timer"
    # the static files an earlier install already collected, and a database with real data in it
    ( set -a
      # shellcheck source=/dev/null
      . "$R/etc/ikevpanel.env"
      set +a
      cd "$R/opt/ikevpanel" || exit 1
      "$REPO/venv/bin/python" manage.py collectstatic --noinput -v0 >/dev/null 2>&1 )
    ( set -a
      # shellcheck source=/dev/null
      . "$R/etc/ikevpanel.env"
      set +a
      cd "$REPO" || exit 1
      "$REPO/venv/bin/python" manage.py migrate -v0 >/dev/null 2>&1
      "$REPO/venv/bin/python" manage.py shell -c "
from django.contrib.auth.models import User
from vpn.models import VPNUser
User.objects.create_superuser('admin', 'a@example.org', 'pass-pass-12345')
VPNUser.objects.create(username='keepme', password='Abcdefgh1234')" >/dev/null 2>&1 )
}

run_install() {   # run_install -> sets INSTALL_OUT, INSTALL_RC
    INSTALL_OUT="$T/install-$1.log"
    IKEVPANEL_ROOT="$R" IKEVPANEL_TEST=1 PATH="$FAKE:$PATH" bash "$REPO/deploy/install.sh" > "$INSTALL_OUT" 2>&1
    INSTALL_RC=$?
    if [ "$INSTALL_RC" != 0 ]; then
        printf '  \033[33m(installer "%s" exited with %s; last lines:)\033[0m\n' "$1" "$INSTALL_RC"
        tail -n 12 "$INSTALL_OUT" | sed 's/^/      | /'
    fi
}

sum_of() { [ -e "$1" ] && sha256sum "$1" | cut -d' ' -f1 || echo missing; }
env_value() { sed -n "s/^$1=//p" "$R/etc/ikevpanel.env" | tail -n 1; }
tagged_rules() { grep -c -- '--comment ikevpanel-web' "$STATE/iptables" || true; }
ike_rules() { grep -c -- '--comment ikevpanel -j DROP' "$STATE/iptables.raw" 2>/dev/null || true; }
foreign_raw() { grep -v -- '--comment ikevpanel -j DROP' "$STATE/iptables.raw" 2>/dev/null | sort; }
web_cmdline() { tr '\0' ' ' < "/proc/$(cat "$STATE/web.pid")/cmdline" 2>/dev/null; }

# ================================================================================================================
section "1. A server made public by hand: update with the new installer"
legacy_sandbox prod
OLD_ENV_SUM="$(sum_of "$R/etc/ikevpanel.env")"
OLD_HOSTS="$(env_value DJANGO_ALLOWED_HOSTS)"; OLD_CSRF="$(env_value DJANGO_CSRF_TRUSTED_ORIGINS)"; OLD_BIND="$(env_value PANEL_BIND)"
HOOK_SUM="$(sum_of "$R/etc/letsencrypt/renewal-hooks/deploy/ikevpanel-cert")"
LE_CONF_SUM="$(sum_of "$R/etc/letsencrypt/renewal/vpn.example.com.conf")"
DOCKER_SUM="$(sum_of "$R/etc/docker/daemon.json")"; NGINX_SUM="$(sum_of "$R/etc/nginx/nginx.conf")"
LE_PEM_SUM="$(sum_of "$LE/fullchain.pem")$(sum_of "$LE/privkey.pem")"
OLD_FOREIGN_RAW="$(foreign_raw)"
OLD_DOCKER_RULES="$(grep -c -e 'dport 80 ' -e 'dport 443 ' -e 'dport 3000 ' -e DOCKER-USER "$STATE/iptables")"

# start the panel the old way (drop-in) and make sure it really serves HTTPS
PATH="$FAKE:$PATH" systemctl restart ikevpanel-web
check "before: the hand-made setup serves HTTPS" waitfor "https://127.0.0.1:$PORT/login/"
OLD_PID="$(cat "$STATE/web.pid")"
check "before: it is the drop-in's command (has --certfile)" bash -c "tr '\0' ' ' < /proc/$OLD_PID/cmdline | grep -q -- --certfile"
check "before: the legacy firewall line is in place" grep -qxF -- "-A INPUT -p tcp --dport $PORT -j ACCEPT" "$STATE/iptables"

run_install prod
check "installer finished without error" test "$INSTALL_RC" = 0
check "installer saw the hand-made setup" grep -q "hand-made public HTTPS setup" "$INSTALL_OUT"
check "installer tried the new launcher first" grep -q "the new launcher serves the panel" "$INSTALL_OUT"
check "the drop-in is gone" test ! -e "$R/etc/systemd/system/ikevpanel-web.service.d/public.conf"
check "a backup of the old env, drop-in and cert script exists" bash -c "ls '$R'/root/ikevpanel-backup-*/public.conf '$R'/root/ikevpanel-backup-*/ikevpanel.env '$R'/root/ikevpanel-backup-*/ikevpanel-cert >/dev/null 2>&1"
check "PANEL_BIND unchanged" test "$(env_value PANEL_BIND)" = "$OLD_BIND"
check "allowed hosts unchanged" test "$(env_value DJANGO_ALLOWED_HOSTS)" = "$OLD_HOSTS"
check "CSRF origins unchanged" test "$(env_value DJANGO_CSRF_TRUSTED_ORIGINS)" = "$OLD_CSRF"
check "PANEL_HTTPS still 1" test "$(env_value PANEL_HTTPS)" = 1
check "secret key with '=' signs survived" grep -q '^DJANGO_SECRET_KEY=prod-secret-key-with-=-signs$' "$R/etc/ikevpanel.env"
check "PANEL_TLS_CERT taken from the drop-in" test "$(env_value PANEL_TLS_CERT)" = "$R/var/lib/ikevpanel/panel.crt"
check "PANEL_TLS_KEY taken from the drop-in" test "$(env_value PANEL_TLS_KEY)" = "$R/var/lib/ikevpanel/panel.key"
check "PANEL_TLS_SOURCE_DIR found in the old cert script" test "$(env_value PANEL_TLS_SOURCE_DIR)" = "$LE"
check "env file mode kept (640)" test "$(stat -c %a "$R/etc/ikevpanel.env")" = 640
check "the panel answers over HTTPS on the same port" waitfor "https://127.0.0.1:$PORT/login/"
check "the installer never ran Node.js or npm (the admin app is prebuilt)" test ! -e "$STATE/node-calls"
check "the new admin app's page is served on the same port" bash -c "curl -ks -m 5 https://127.0.0.1:$PORT/users | grep -q 'window.__PANEL__'"
check "…with its built script from the committed build" bash -c "$(declare -f http_code); js=\$(curl -ks -m 5 https://127.0.0.1:$PORT/ | grep -o '/static/vpn/app/assets/main-[A-Za-z0-9_-]*\\.js' | head -n 1); [ -n \"\$js\" ] && [ \"\$(http_code https://127.0.0.1:$PORT\$js)\" = 200 ]"
check "the app's API answers" bash -c "curl -ks -m 5 https://127.0.0.1:$PORT/api/session/ | grep -q '\"authenticated\": *false'"
check "the API refuses data without a login" test "$(http_code "https://127.0.0.1:$PORT/api/users/")" = 401
check "the previous pages still work at /legacy/" test "$(http_code "https://127.0.0.1:$PORT/legacy/login/")" = 200
check "the public setup guide is served at /g" bash -c "curl -ks -m 5 https://127.0.0.1:$PORT/g | grep -q 'gtabs'"
check "the guide picture folder belongs to the web user" test "$(stat -c %U "$R/var/lib/ikevpanel/guide" 2>/dev/null)" = "$(stat -c %U "$R/var/lib/ikevpanel")"
check "the APK folder belongs to the web user" test "$(stat -c %U "$R/var/lib/ikevpanel/apk" 2>/dev/null)" = "$(stat -c %U "$R/var/lib/ikevpanel")"
check "no APK uploaded yet: /apk/strongswan.apk is 404" test "$(http_code "https://127.0.0.1:$PORT/apk/strongswan.apk")" = 404
check "an unknown setup link is 404" test "$(http_code "https://127.0.0.1:$PORT/i/AAAAAAAAAA")" = 404
check "the web server uses threaded workers (long APK downloads)" bash -c "tr '\0' ' ' < /proc/$(cat "$STATE/web.pid")/cmdline | grep -q -- 'gthread'"
check "the service worker is served from the admin root" test "$(http_code "https://127.0.0.1:$PORT/sw.js")" = 200
check "it now runs through run-web.sh (still has --certfile)" bash -c "tr '\0' ' ' < /proc/$(cat "$STATE/web.pid")/cmdline | grep -q -- --certfile"
check "it is a fresh process" test "$(cat "$STATE/web.pid")" != "$OLD_PID"
check "it serves the same certificate as before" test "$(served_fingerprint "$PORT")" = "$(file_fingerprint "$LE/fullchain.pem")"
check "exactly one managed firewall rule for the port" test "$(tagged_rules)" = 1
check "…and it is for the panel's port" grep -qF -- "--dport $PORT -m comment --comment ikevpanel-web" "$STATE/iptables"
check "the old untagged duplicate rule was removed" bash -c "! grep -qxF -- '-A INPUT -p tcp --dport $PORT -j ACCEPT' '$STATE/iptables'"
check "other projects' rules (80, 443, 3000, DOCKER-USER) untouched" test "$(grep -c -e 'dport 80 ' -e 'dport 443 ' -e 'dport 3000 ' -e DOCKER-USER "$STATE/iptables")" = "$OLD_DOCKER_RULES"
check "the IKE rate limit is in the raw table exactly once" test "$(ike_rules)" = 1
check "…with the default numbers (12/minute, burst 24)" grep -q -- '--hashlimit-above 12/minute --hashlimit-burst 24' "$STATE/iptables.raw"
check "…on UDP 500 only" grep -q -- 'udp --dport 500 .*--comment ikevpanel -j DROP' "$STATE/iptables.raw"
check "Docker's and brooog's raw rules untouched" test "$(foreign_raw)" = "$OLD_FOREIGN_RAW"
check "the boot unit ikevpanel-fw.service is installed" test -f "$R/etc/systemd/system/ikevpanel-fw.service"
check "…and enabled" grep -q 'enable.*ikevpanel-fw' "$STATE/systemctl.log"
check "…and it re-applies the rule from the panel's settings" grep -q 'ExecStart=/usr/local/bin/ikevpanel-manage --as-root ike_limit apply' "$R/etc/systemd/system/ikevpanel-fw.service"
check "certbot's deploy hook untouched" test "$(sum_of "$R/etc/letsencrypt/renewal-hooks/deploy/ikevpanel-cert")" = "$HOOK_SUM"
check "certbot's renewal config untouched" test "$(sum_of "$R/etc/letsencrypt/renewal/vpn.example.com.conf")" = "$LE_CONF_SUM"
check "Let's Encrypt files untouched" test "$(sum_of "$LE/fullchain.pem")$(sum_of "$LE/privkey.pem")" = "$LE_PEM_SUM"
check "docker and nginx config untouched" test "$(sum_of "$R/etc/docker/daemon.json")$(sum_of "$R/etc/nginx/nginx.conf")" = "$DOCKER_SUM$NGINX_SUM"
check "the new web unit uses run-web.sh" grep -q 'ExecStart=/opt/ikevpanel/deploy/run-web.sh' "$R/etc/systemd/system/ikevpanel-web.service"
check "the new web unit runs the firewall helper before start" grep -q 'ExecStartPre=+/usr/local/sbin/ikevpanel-fw apply' "$R/etc/systemd/system/ikevpanel-web.service"
check "the generalized ikevpanel-cert replaced the hand-made one" grep -q PANEL_TLS_SOURCE_DIR "$R/usr/local/sbin/ikevpanel-cert"
check "the cert timer was enabled (a source dir is set)" grep -q 'enable.*ikevpanel-cert.timer' "$STATE/systemctl.log"
check "users and data survived (DB row still there)" bash -c "( set -a; . '$R/etc/ikevpanel.env'; set +a; cd '$REPO'; '$REPO/venv/bin/python' manage.py shell -c \"from vpn.models import VPNUser; from django.contrib.auth.models import User; import sys; sys.exit(0 if VPNUser.objects.filter(username='keepme').exists() and User.objects.filter(username='admin').exists() else 1)\" ) >/dev/null 2>&1"
check "no new admin was asked for" bash -c "! grep -q 'Panel login' '$INSTALL_OUT'"

section "2. Running the installer a second time changes nothing"
ENV_AFTER="$(sum_of "$R/etc/ikevpanel.env")"
run_install prod2
check "second run finished without error" test "$INSTALL_RC" = 0
check "second run found no hand-made setup" bash -c "! grep -q 'hand-made public HTTPS setup' '$INSTALL_OUT'"
check "env file byte-identical" test "$(sum_of "$R/etc/ikevpanel.env")" = "$ENV_AFTER"
check "panel still answers over HTTPS" waitfor "https://127.0.0.1:$PORT/login/"
check "still exactly one managed firewall rule" test "$(tagged_rules)" = 1
check "still exactly one IKE rate-limit rule" test "$(ike_rules)" = 1

section "3. Certificate sync (ikevpanel-cert)"
RESTARTS_BEFORE="$(grep -c 'try-restart ikevpanel-web' "$STATE/systemctl.log")"
IKEVPANEL_ENV="$R/etc/ikevpanel.env" PATH="$FAKE:$PATH" "$R/usr/local/sbin/ikevpanel-cert" > "$T/cert-same.log" 2>&1
check "unchanged certificate: says so" grep -q "certificate unchanged" "$T/cert-same.log"
check "unchanged certificate: no restart" test "$(grep -c 'try-restart ikevpanel-web' "$STATE/systemctl.log")" = "$RESTARTS_BEFORE"
make_cert "$LE" vpn.example.com   # "certbot renewed it"
NEW_FP="$(file_fingerprint "$LE/fullchain.pem")"
IKEVPANEL_ENV="$R/etc/ikevpanel.env" PATH="$FAKE:$PATH" "$R/usr/local/sbin/ikevpanel-cert" > "$T/cert-new.log" 2>&1
check "renewed certificate: copied and the panel restarted" grep -q "restarting ikevpanel-web" "$T/cert-new.log"
check "renewed certificate: one more restart" test "$(grep -c 'try-restart ikevpanel-web' "$STATE/systemctl.log")" = "$((RESTARTS_BEFORE + 1))"
check "renewed certificate: the panel serves the new one" bash -c "sleep 1; $(declare -f waitfor http_code served_fingerprint); waitfor https://127.0.0.1:$PORT/login/ && [ \"\$(served_fingerprint $PORT)\" = '$NEW_FP' ]"
check "key file is group-readable only (640)" test "$(stat -c %a "$R/var/lib/ikevpanel/panel.key")" = 640
cp "$LE/privkey.pem" "$T/good-key.pem"; make_cert "$T/other" other.example   # a key that does not belong to the certificate
cp "$T/other/privkey.pem" "$LE/privkey.pem"
BEFORE_CRT="$(sum_of "$R/var/lib/ikevpanel/panel.crt")"
IKEVPANEL_ENV="$R/etc/ikevpanel.env" PATH="$FAKE:$PATH" "$R/usr/local/sbin/ikevpanel-cert" > "$T/cert-bad.log" 2>&1
check "mismatched cert/key pair: refused" bash -c "! IKEVPANEL_ENV='$R/etc/ikevpanel.env' PATH='$FAKE:$PATH' '$R/usr/local/sbin/ikevpanel-cert' >/dev/null 2>&1"
check "mismatched pair: the panel's files untouched" test "$(sum_of "$R/var/lib/ikevpanel/panel.crt")" = "$BEFORE_CRT"
cp "$T/good-key.pem" "$LE/privkey.pem"

section "4. Firewall helper (ikevpanel-fw)"
FW="$R/usr/local/sbin/ikevpanel-fw"
export IKEVPANEL_ENV="$R/etc/ikevpanel.env"
PORT2="$(free_port)"
sed -i "s/^PANEL_BIND=.*/PANEL_BIND=0.0.0.0:$PORT2/" "$R/etc/ikevpanel.env"
PATH="$FAKE:$PATH" "$FW" apply > /dev/null 2>&1
check "new port gets one managed rule" bash -c "grep -cF -- '--dport $PORT2 -m comment --comment ikevpanel-web' '$STATE/iptables' | grep -qx 1"
check "the old port's managed rule was closed" bash -c "! grep -qF -- '--dport $PORT -m comment --comment ikevpanel-web' '$STATE/iptables'"
check "applying again adds nothing" bash -c "PATH='$FAKE:$PATH' '$FW' apply >/dev/null 2>&1; [ \"\$(grep -c -- '--comment ikevpanel-web' '$STATE/iptables')\" = 1 ]"
for reserved in 80 443 3000; do
    sed -i "s/^PANEL_BIND=.*/PANEL_BIND=0.0.0.0:$reserved/" "$R/etc/ikevpanel.env"
    check "port $reserved (another project's): refused by check" bash -c "! PATH='$FAKE:$PATH' '$FW' check >/dev/null 2>&1"
    check "port $reserved: apply opens nothing new" bash -c "before=\$(wc -l < '$STATE/iptables'); PATH='$FAKE:$PATH' '$FW' apply >/dev/null 2>&1; [ \"\$(wc -l < '$STATE/iptables')\" = \"\$before\" ]"
done
check "the other projects' rules are still exactly as they were" test "$(grep -c -e 'dport 80 ' -e 'dport 443 ' -e 'dport 3000 ' -e DOCKER-USER "$STATE/iptables")" = "$OLD_DOCKER_RULES"
sed -i "s/^PANEL_BIND=.*/PANEL_BIND=127.0.0.1:$PORT2/" "$R/etc/ikevpanel.env"
PATH="$FAKE:$PATH" "$FW" apply >/dev/null 2>&1
check "a local-only panel needs no rule: managed rules removed" test "$(tagged_rules)" = 0
sed -i "s/^PANEL_BIND=.*/PANEL_BIND=0.0.0.0:$PORT/" "$R/etc/ikevpanel.env"
check "ikevpanel-fw remove: closes the web rule" bash -c "PATH='$FAKE:$PATH' IKEVPANEL_ENV='$R/etc/ikevpanel.env' '$FW' remove >/dev/null 2>&1; [ \"\$(grep -c -- '--comment ikevpanel-web' '$STATE/iptables')\" = 0 ]"
check "ikevpanel-fw remove: and takes the IKE rate-limit rule away" test "$(ike_rules)" = 0
check "ikevpanel-fw remove: other rules in the raw table stay" test "$(foreign_raw)" = "$OLD_FOREIGN_RAW"
check "ikevpanel-fw remove: and the other projects' filter rules" test "$(grep -c -e 'dport 80 ' -e 'dport 443 ' -e 'dport 3000 ' -e DOCKER-USER "$STATE/iptables")" = "$OLD_DOCKER_RULES"
unset IKEVPANEL_ENV

# ================================================================================================================
section "5. The new launcher cannot start: the hand-made setup must stay"
legacy_sandbox blocked
export FAKE_RUNUSER_DENY="$R/var/lib/ikevpanel/panel.key"   # "the web user cannot read the key"
PATH="$FAKE:$PATH" systemctl restart ikevpanel-web
waitfor "https://127.0.0.1:$PORT/login/" >/dev/null
run_install blocked
check "installer still finishes" test "$INSTALL_RC" = 0
check "it warns that the new launcher failed" grep -q "did NOT come up" "$INSTALL_OUT"
check "the drop-in is left in place" test -e "$R/etc/systemd/system/ikevpanel-web.service.d/public.conf"
check "the panel keeps answering (old mechanism)" waitfor "https://127.0.0.1:$PORT/login/"
check "the env still got the new values (harmless, ready for next time)" test -n "$(env_value PANEL_TLS_CERT)"
unset FAKE_RUNUSER_DENY

section "6. The switch fails after the drop-in was removed: roll back"
legacy_sandbox rollback
PATH="$FAKE:$PATH" systemctl restart ikevpanel-web
waitfor "https://127.0.0.1:$PORT/login/" >/dev/null
touch "$STATE/break_new"   # the new mechanism "does not start" once the drop-in is gone
run_install rollback
check "installer says it rolled back" grep -q "putting the hand-made drop-in back" "$INSTALL_OUT"
check "the drop-in is back" test -e "$R/etc/systemd/system/ikevpanel-web.service.d/public.conf"
check "the drop-in is identical to the original" bash -c "diff -q '$R/etc/systemd/system/ikevpanel-web.service.d/public.conf' \"\$(ls -d '$R'/root/ikevpanel-backup-*/public.conf | head -1)\" >/dev/null"
check "the panel answers again over HTTPS" waitfor "https://127.0.0.1:$PORT/login/"

# ================================================================================================================
section "7. A fresh server (nothing there yet)"
build_sandbox fresh
mkdir -p "$R/opt/ikevpanel"; ln -s "$REPO/venv" "$R/opt/ikevpanel/venv"
mkdir -p "$R/etc"; echo 'HOST="203.0.113.5"' > "$R/etc/brooog-ikev2.conf"
export IKEVPANEL_ADMIN_USER=boss IKEVPANEL_ADMIN_PASSWORD='fresh-pass-12345-x'
run_install fresh
unset IKEVPANEL_ADMIN_USER IKEVPANEL_ADMIN_PASSWORD
check "installer finished without error" test "$INSTALL_RC" = 0
check "the first admin was created non-interactively" grep -q "creating the admin boss" "$INSTALL_OUT"
check "env file created" test -f "$R/etc/ikevpanel.env"
check "it listens on loopback only by default" bash -c "grep -q '^PANEL_BIND=127.0.0.1:' '$R/etc/ikevpanel.env'"
check "TLS options are present but commented out" grep -q '^#PANEL_TLS_CERT=' "$R/etc/ikevpanel.env"
check "env file is root:ikevpanel 640" test "$(stat -c %a "$R/etc/ikevpanel.env")" = 640
check "VPN_SERVER_ADDRESS left empty (HOST is read automatically)" grep -q '^VPN_SERVER_ADDRESS=$' "$R/etc/ikevpanel.env"
check "helper scripts installed and executable" bash -c "[ -x '$R/usr/local/sbin/ikevpanel-fw' ] && [ -x '$R/usr/local/sbin/ikevpanel-cert' ] && [ -x '$R/opt/ikevpanel/deploy/run-web.sh' ]"
check "no cert sync was enabled (no source dir)" bash -c "! grep -q 'enable.*ikevpanel-cert.timer' '$STATE/systemctl.log'"
check "no firewall rule for a local-only panel" test "$(tagged_rules)" = 0
check "…but the IKE rate limit is on from the start" test "$(ike_rules)" = 1
FRESH_PORT="$(env_value PANEL_BIND | sed 's/.*://')"
check "the panel answers over plain HTTP on that port" waitfor "http://127.0.0.1:$FRESH_PORT/login/"

# ================================================================================================================
section "8. A fresh server opened to the internet (the one-command installer: self-signed certificate)"
build_sandbox public
mkdir -p "$R/opt/ikevpanel"; ln -s "$REPO/venv" "$R/opt/ikevpanel/venv"
mkdir -p "$R/etc" "$R/var/lib/ikevpanel/apk"; echo 'HOST="203.0.113.10"' > "$R/etc/brooog-ikev2.conf"
echo "old" > "$R/var/lib/ikevpanel/apk/ikev2.apk"   # an APK of the IKEv2 app left by an older version
PUB_PORT="$(free_port)"
export IKEVPANEL_PUBLIC_ADDRESS=vpn.example.com IKEVPANEL_PUBLIC_PORT="$PUB_PORT"
export IKEVPANEL_ADMIN_USER=admin IKEVPANEL_ADMIN_PASSWORD='rand0m-Admin-pass-1'
run_install public
unset IKEVPANEL_PUBLIC_ADDRESS IKEVPANEL_PUBLIC_PORT IKEVPANEL_ADMIN_USER IKEVPANEL_ADMIN_PASSWORD
check "installer finished without error" test "$INSTALL_RC" = 0
check "it listens on every address on the chosen port" test "$(env_value PANEL_BIND)" = "0.0.0.0:$PUB_PORT"
check "the address is the allowed host" test "$(env_value DJANGO_ALLOWED_HOSTS)" = "vpn.example.com,127.0.0.1,localhost"
check "CSRF origin for https://address:port" test "$(env_value DJANGO_CSRF_TRUSTED_ORIGINS)" = "https://vpn.example.com:$PUB_PORT"
check "HTTPS on" test "$(env_value PANEL_HTTPS)" = 1
check "a self-signed certificate for the address" bash -c "openssl x509 -in '$R/var/lib/ikevpanel/panel.crt' -noout -ext subjectAltName | grep -q 'DNS:vpn.example.com'"
check "its key is readable by the web group only (640)" test "$(stat -c %a "$R/var/lib/ikevpanel/panel.key")" = 640
check "no Let's Encrypt sync without a Let's Encrypt folder" test -z "$(env_value PANEL_TLS_SOURCE_DIR)"
check "the firewall rule for the port is in place" test "$(tagged_rules)" = 1
check "the panel answers over HTTPS on that port" waitfor "https://127.0.0.1:$PUB_PORT/login/"
check "the ikevpanel menu is installed" test -x "$R/usr/local/bin/ikevpanel"
check "the old IKEv2-app APK was removed" test ! -e "$R/var/lib/ikevpanel/apk/ikev2.apk"
check "it says so (in English)" grep -q "removed .*ikev2.apk" "$INSTALL_OUT"
check "only what the server needs was copied (no frontend, tests, docs, tools)" bash -c "for d in frontend docs .github vpn/tests deploy/tests deploy/tools guide-assets; do [ ! -e '$R/opt/ikevpanel/'\$d ] || exit 1; done"
check "…but the built admin app and the guide pictures are there" bash -c "ls '$R'/opt/ikevpanel/vpn/static/vpn/app/assets/main-*.js >/dev/null && [ -f '$R/opt/ikevpanel/vpn/static/vpn/guide/ios-ikev2/overview-fa.webp' ]"
check "it reports what it copied" grep -q "code copied: .* files" "$INSTALL_OUT"
check "the end tells about the menu" grep -q "Type  ikevpanel  for the menu" "$INSTALL_OUT"

section "9. A fresh public server that has a Let's Encrypt certificate for its domain"
build_sandbox public_le
mkdir -p "$R/opt/ikevpanel"; ln -s "$REPO/venv" "$R/opt/ikevpanel/venv"
mkdir -p "$R/etc"; echo 'HOST="vpn.example.com"' > "$R/etc/brooog-ikev2.conf"
make_cert "$R/etc/letsencrypt/live/vpn.example.com" vpn.example.com
LE_PORT="$(free_port)"
export IKEVPANEL_PUBLIC_ADDRESS=vpn.example.com IKEVPANEL_PUBLIC_PORT="$LE_PORT"
export IKEVPANEL_ADMIN_USER=admin IKEVPANEL_ADMIN_PASSWORD='rand0m-Admin-pass-2'
run_install public_le
unset IKEVPANEL_PUBLIC_ADDRESS IKEVPANEL_PUBLIC_PORT IKEVPANEL_ADMIN_USER IKEVPANEL_ADMIN_PASSWORD
check "installer finished without error" test "$INSTALL_RC" = 0
check "the Let's Encrypt folder is the sync source" test "$(env_value PANEL_TLS_SOURCE_DIR)" = "$R/etc/letsencrypt/live/vpn.example.com"
check "the panel's certificate is the Let's Encrypt one" test "$(sum_of "$R/var/lib/ikevpanel/panel.crt")" = "$(sum_of "$R/etc/letsencrypt/live/vpn.example.com/fullchain.pem")"
check "the daily sync timer is on" grep -q "enable.*ikevpanel-cert.timer" "$STATE/systemctl.log"
check "the panel answers over HTTPS" waitfor "https://127.0.0.1:$LE_PORT/login/"

# ================================================================================================================
printf '\n\033[1m%d passed, %d failed\033[0m\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
