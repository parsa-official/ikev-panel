#!/usr/bin/env bash
# Installs or updates the IKEv2 panel. Run from the unpacked folder:  sudo bash deploy/install.sh
# Running it again updates the code and keeps your settings, users and data.
set -euo pipefail

APP=/opt/ikevpanel
DATA=/var/lib/ikevpanel
ENVF=/etc/ikevpanel.env
SRC="$(cd "$(dirname "$0")/.." && pwd)"

say()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m! %s\033[0m\n' "$*"; }

[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }

say "Checking the VPN"
command -v brooog-ikev2 >/dev/null || warn "brooog-ikev2 not found - install the VPN first"
if [ -f /etc/brooog-ikev2.conf ]; then
  AUTHS="$(sed -n 's/^AUTH="\(.*\)"$/\1/p' /etc/brooog-ikev2.conf)"
  case ",${AUTHS:-eap,psk,cert}," in *,cert,*) ;; *) warn "certificate logins are OFF on the server. To use them: brooog-ikev2 --auth ${AUTHS:+$AUTHS,}cert (re-runs its install; strongSwan restarts)";; esac
  case ",${AUTHS:-eap,psk,cert}," in *,eap,*) ;; *) warn "username + password logins are OFF on the server. To use them: brooog-ikev2 --auth ${AUTHS:+$AUTHS,}eap";; esac
fi
[ -S /var/run/charon.vici ] || warn "strongSwan control socket /var/run/charon.vici not found - traffic counting won't work until it exists"

say "Packages"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv python3-pip >/dev/null

say "User and folders"
id ikevpanel >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin ikevpanel
mkdir -p "$APP" "$DATA"
chown ikevpanel:ikevpanel "$DATA"
chmod 2770 "$DATA"   # setgid: files the root worker creates here keep group ikevpanel

say "Code -> $APP"
tar -C "$SRC" --exclude=./data --exclude=./staticfiles --exclude=./venv --exclude='__pycache__' --exclude='*.pyc' -cf - . | tar -C "$APP" -xf -
chown -R root:root "$APP"   # the web user can read the code but not change it

say "Python packages"
[ -x "$APP/venv/bin/python" ] || python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q -r "$APP/requirements.txt"

if [ ! -f "$ENVF" ]; then
  say "Settings -> $ENVF"
  PORT=8000
  while ss -tln | grep -q ":$PORT "; do PORT=$((PORT + 1)); done
  ADDR="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}')"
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
EOF
  chown root:ikevpanel "$ENVF"
  chmod 640 "$ENVF"
fi

cat > /usr/local/bin/ikevpanel-manage <<'EOF'
#!/bin/sh
# Django management commands with the panel's settings. Runs as the web user unless you pass --as-root first.
set -a; . /etc/ikevpanel.env; set +a
cd /opt/ikevpanel
if [ "$1" = "--as-root" ]; then shift; exec /opt/ikevpanel/venv/bin/python manage.py "$@"; fi
exec runuser -u ikevpanel -- /opt/ikevpanel/venv/bin/python manage.py "$@"
EOF
chmod 755 /usr/local/bin/ikevpanel-manage

say "Database and static files"
ikevpanel-manage migrate --noinput
ikevpanel-manage --as-root collectstatic --noinput -v0

say "Services"
cp "$APP/deploy/ikevpanel-web.service" "$APP/deploy/ikevpanel-worker.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now ikevpanel-web ikevpanel-worker >/dev/null
systemctl restart ikevpanel-web ikevpanel-worker

if ! ikevpanel-manage shell -c "from django.contrib.auth.models import User; import sys; sys.exit(0 if User.objects.filter(is_superuser=True).exists() else 1)"; then
  say "Panel login (pick a username and a strong password)"
  ikevpanel-manage createsuperuser --email ""
fi

say "Check"
ikevpanel-manage --as-root vpn_check || true

BIND="$(grep '^PANEL_BIND=' "$ENVF" | cut -d= -f2)"
PORT="${BIND##*:}"
ADDR="$(grep '^VPN_SERVER_ADDRESS=' "$ENVF" | cut -d= -f2)"
[ -n "$ADDR" ] || ADDR="$(sed -n 's/^HOST="\(.*\)"$/\1/p' /etc/brooog-ikev2.conf 2>/dev/null)"
cat <<EOF

Done. The panel listens only on this server ($BIND), not on the internet.
On your own computer run:

    ssh -L $PORT:127.0.0.1:$PORT root@${ADDR:-YOUR_SERVER}

and while that stays open, browse to  http://127.0.0.1:$PORT

Logs:  journalctl -u ikevpanel-worker -f      journalctl -u ikevpanel-web -f
EOF
