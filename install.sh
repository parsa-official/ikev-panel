#!/usr/bin/env bash
# ikev-panel: one-command install and update.
#
#   bash <(curl -Ls https://raw.githubusercontent.com/parsa-official/ikev-panel/main/install.sh)
#
# Options:  --yes            no questions (address = this server's IP, port = a random free one)
#           --address NAME   domain or IP the panel is opened with (first install only)
#           --port N         panel port (first install only)
#           --version TAG    install this release (default: the latest release, else the main branch)
#           --update         only update the code (what the "ikevpanel" menu runs)
#
# Running it again updates the panel and keeps every setting, user and file (also a panel that was set up by hand
# with a systemd drop-in and a certificate sync script: deploy/install.sh moves that over without losing anything).
# Never touched: ports 80, 443 and 3000, Docker, nginx and certbot's own configuration. strongSwan is not restarted.
set -euo pipefail

REPO="parsa-official/ikev-panel"
BROOOG_URL="https://brooog.com/download/ikev2/brooog-ikev2.sh"
ENVF=/etc/ikevpanel.env
BROOOG_CONF=/etc/brooog-ikev2.conf
RESERVED=" 22 53 80 443 500 3000 4500 "

YES=0; ADDRESS=""; PORT=""; PANEL_TAG=""; UPDATE=0
c_b=$'\033[1m'; c_0=$'\033[0m'
say()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m✓ %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m! %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
    case "$1" in
        --yes|-y) YES=1; shift ;;
        --address) ADDRESS="${2:?--address needs a value}"; shift 2 ;;
        --port) PORT="${2:?--port needs a value}"; shift 2 ;;
        --version) PANEL_TAG="${2:?--version needs a value}"; shift 2 ;;
        --update) UPDATE=1; YES=1; shift ;;
        -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) die "unknown option: $1 (see --help)" ;;
    esac
done

# ------------------------------------------------------------------ 1. root and the system
[ "$(id -u)" -eq 0 ] || die "run as root: sudo bash <(curl -Ls https://raw.githubusercontent.com/$REPO/main/install.sh)"
[ -r /etc/os-release ] || die "cannot tell which Linux this is (/etc/os-release missing)"
# read in subshells: sourcing os-release here would overwrite this script's variables (it defines VERSION, ID, NAME...)
# shellcheck source=/dev/null
OS_ID="$(. /etc/os-release; echo "${ID:-}")"
# shellcheck source=/dev/null
OS_VERSION_ID="$(. /etc/os-release; echo "${VERSION_ID:-}")"
# shellcheck source=/dev/null
OS_NAME="$(. /etc/os-release; echo "${PRETTY_NAME:-${ID:-unknown} ${VERSION_ID:-}}")"
major="${OS_VERSION_ID%%.*}"
case "$major" in ''|*[!0-9]*) major=0 ;; esac
case "$OS_ID" in
    ubuntu) [ "$major" -ge 22 ] || die "Ubuntu 22.04 or newer is needed (this is $OS_NAME)" ;;
    debian) [ "$major" -ge 12 ] || die "Debian 12 or newer is needed (this is $OS_NAME)" ;;
    *) die "only Ubuntu 22.04+ and Debian 12+ are supported (this is $OS_NAME)" ;;
esac
ok "$OS_NAME"

FRESH=1
[ -f "$ENVF" ] && FRESH=0
[ "$UPDATE" = 1 ] && [ "$FRESH" = 1 ] && die "the panel is not installed yet: run without --update"

say "Packages"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl ca-certificates tar python3 python3-venv openssl iproute2 >/dev/null
ok "curl, python3, openssl"

ask() {   # ask "Question" DEFAULT -> the answer (DEFAULT with --yes or an empty answer)
    local a=""
    if [ "$YES" = 1 ] || { [ ! -t 0 ] && [ ! -r /dev/tty ]; }; then echo "$2"; return; fi
    read -r -p "$1 [$2]: " a </dev/tty || true
    echo "${a:-$2}"
}

server_ip() {   # this server's public IPv4: brooog's HOST if it is an IP, else ask the internet, else the main route
    local ip=""
    ip="$(curl -4 -fsS -m 5 "https://api.ipify.org" 2>/dev/null || true)"
    [ -n "$ip" ] || ip="$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)"
    echo "$ip"
}

port_in_use() { [ -n "$(ss -Hltn "sport = :$1" 2>/dev/null)" ]; }

random_port() {
    local p i
    for i in $(seq 1 200); do
        p=$(( (RANDOM * 32768 + RANDOM) % 50000 + 10000 ))
        case "$RESERVED" in *" $p "*) continue ;; esac
        port_in_use "$p" || { echo "$p"; return 0; }
        : "$i"
    done
    die "no free port found"
}

valid_port() {
    case "$1" in ''|*[!0-9]*) return 1 ;; esac
    [ "$1" -ge 1024 ] && [ "$1" -le 65535 ] || return 1
    case "$RESERVED" in *" $1 "*) return 1 ;; esac
    ! port_in_use "$1"
}

valid_address() { [[ $1 =~ ^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$ ]]; }

# ------------------------------------------------------------------ 3. the two questions (first install only)
if [ "$FRESH" = 1 ]; then
    say "Panel address and port"
    DEFAULT_ADDR="$(sed -n 's/^HOST="\(.*\)"$/\1/p' "$BROOOG_CONF" 2>/dev/null || true)"
    [ -n "$DEFAULT_ADDR" ] || DEFAULT_ADDR="$(server_ip)"
    [ -n "$ADDRESS" ] || ADDRESS="$(ask "Domain or IP address of this server" "$DEFAULT_ADDR")"
    valid_address "$ADDRESS" || die "not a domain name or IP address: $ADDRESS"
    if [ -z "$PORT" ]; then
        PORT="$(ask "Panel port" "$(random_port)")"
    fi
    valid_port "$PORT" || die "port $PORT cannot be used (1024-65535, free, and not one of:$RESERVED)"
    ok "the panel will be at https://$ADDRESS:$PORT"
else
    say "Updating the installed panel (settings, users and data are kept)"
fi

# ------------------------------------------------------------------ 2. the VPN (brooog-ikev2)
say "VPN (brooog-ikev2)"
if [ ! -f "$BROOOG_CONF" ] && ! command -v brooog-ikev2 >/dev/null 2>&1; then
    [ "$FRESH" = 1 ] || die "brooog-ikev2 is missing on a server that has the panel: install the VPN again first"
    echo "brooog-ikev2 is not installed: installing it (all devices; username + password, shared key and certificate logins)"
    tmp_b="$(mktemp)"
    curl -fsSL "$BROOOG_URL" -o "$tmp_b" || die "could not download $BROOOG_URL"
    bash "$tmp_b" --host "$ADDRESS" --devices all --auth eap,psk,cert --yes || die "the brooog-ikev2 install failed (see above)"
    rm -f "$tmp_b"
    ok "brooog-ikev2 installed"
fi

# ------------------------------------------------------------------ the panel's code: latest release, else main
say "Downloading ikev-panel"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
if [ -z "$PANEL_TAG" ]; then
    # the latest release: GitHub redirects .../releases/latest to .../releases/tag/<tag> (no release: to .../releases)
    LATEST_URL="$(curl -fsSIL -m 15 -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest" 2>/dev/null || true)"
    case "$LATEST_URL" in
        */releases/tag/?*) PANEL_TAG="${LATEST_URL##*/releases/tag/}" ;;
    esac
fi
case "$PANEL_TAG" in
    ''|main)
        URL="https://codeload.github.com/$REPO/tar.gz/refs/heads/main"
        PANEL_TAG=main ;;
    *[!A-Za-z0-9._-]*) die "not a release tag: $PANEL_TAG" ;;
    *) URL="https://codeload.github.com/$REPO/tar.gz/refs/tags/$PANEL_TAG" ;;
esac
curl -fsSL "$URL" -o "$WORK/src.tar.gz" || die "could not download $URL"
mkdir -p "$WORK/src"
tar -C "$WORK/src" --strip-components=1 -xzf "$WORK/src.tar.gz"
[ -f "$WORK/src/deploy/install.sh" ] || die "the download has no deploy/install.sh"
ok "ikev-panel $PANEL_TAG"

# brooog is there but certificate (Android file) logins are off: turn them on without restarting strongSwan
if [ -f "$BROOOG_CONF" ] && ! python3 "$WORK/src/deploy/brooog-cert.py" --check >/dev/null 2>&1; then
    python3 "$WORK/src/deploy/brooog-cert.py" || warn "certificate logins stay off; the panel works with the other logins"
fi

# ------------------------------------------------------------------ 4 + 5. install (HTTPS, firewall, services, admin)
ADMIN_USER="admin"
ADMIN_PASS=""
if [ "$FRESH" = 1 ]; then
    ADMIN_PASS="$(python3 -c 'import secrets, string; a = string.ascii_letters + string.digits; print("".join(secrets.choice(a) for _ in range(16)))')"
    export IKEVPANEL_PUBLIC_ADDRESS="$ADDRESS" IKEVPANEL_PUBLIC_PORT="$PORT"
    export IKEVPANEL_ADMIN_USER="$ADMIN_USER" IKEVPANEL_ADMIN_PASSWORD="$ADMIN_PASS"
fi
bash "$WORK/src/deploy/install.sh"

# ------------------------------------------------------------------ 6. what to open
URL_NOW="$(/usr/local/bin/ikevpanel-manage panel_url 2>/dev/null || true)"
echo
echo "${c_b}ikev-panel is ready.${c_0}"
echo "  URL:       ${URL_NOW:-https://$ADDRESS:$PORT/}"
if [ -n "$ADMIN_PASS" ]; then
    echo "  Username:  $ADMIN_USER"
    echo "  Password:  $ADMIN_PASS"
    echo "  (shown only now: write it down. A new one any time: ikevpanel -> Reset admin password)"
fi
echo
echo "Type ${c_b}ikevpanel${c_0} for the menu."
