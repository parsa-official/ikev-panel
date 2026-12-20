#!/usr/bin/env bash
# brooog-ikev2.sh - your own IKEv2 VPN server (strongSwan) for the IKEv2 VPN app on iPhone, iPad,
# Mac, Android and Windows. Guide: https://brooog.com/ikev2
#
# Ubuntu 22.04+ or Debian 12+, as root, on a fresh server:
#   bash brooog-ikev2.sh            asks 3 questions: domain name, which devices, how they sign in
#   bash brooog-ikev2.sh --host vpn.example.com --devices all --auth eap,psk --yes   no questions
#
# You choose the devices (iPhone/iPad/Mac, Android, Windows, or all) and how they sign in:
#   username + password (EAP-MSCHAPv2)  iPhone, iPad, Mac, Android, Windows
#   pre-shared key (PSK)                iPhone, iPad, Mac, Android   (Windows can't do IKEv2 + PSK)
#   certificate (.p12)                  Android (imported in the app)
# Windows always uses username + password with the Let's Encrypt certificate.
#
# The server gets a free Let's Encrypt certificate - for its domain name, or for its IP address if
# it has none - so devices trust it with nothing to install. Only if Let's Encrypt can't be used
# (TCP port 80 closed, or --own-ca) does it make its own certificate authority; then each device
# installs it once (ca.mobileconfig on iPhone/Mac, ca.pem on Android, ca.cer on Windows).
# Windows wants a domain name for "nothing to install"; with only an IP it installs ca.cer once.
#
# After installing (the script installs itself as "brooog-ikev2"):
#   brooog-ikev2 --show                  server, logins, shared key, files for the apps
#   brooog-ikev2 --share                 one link / QR code for 10 minutes to get the files on a
#                                        phone or PC (profiles, certificates, Windows script)
#   brooog-ikev2 --add-user NAME [PW]    another username + password (random password if none)
#   brooog-ikev2 --del-user NAME         remove it
#   brooog-ikev2 --add-cert NAME         another certificate login for Android (NAME.p12)
#   brooog-ikev2 --del-cert NAME         revoke it
#   brooog-ikev2 --psk [new]             show the shared key (or make a new one)
#   brooog-ikev2 --status                running? connected devices, certificate expiry
#   brooog-ikev2 --uninstall [--all]     remove everything this script added
#
# Install options:
#   --host NAME|IP   what the apps connect to (default: asks; Enter = this server's IP)
#   --devices LIST   apple,android,windows or all (default: asks; all with --yes)
#   --auth LIST      eap,psk,cert (default: asks; eap with --yes). Windows adds eap by itself;
#                    cert is for Android only.
#   --email ADDR     for Let's Encrypt notices (optional)
#   --user NAME      first login (default vpnuser), --password PW (default random)
#   --dns A,B        DNS for connected devices (default 1.1.1.1,8.8.8.8)
#   --pool CIDR      addresses for connected devices (default 10.10.10.0/24)
#   --own-ca         skip Let's Encrypt, use its own certificate authority
#   --yes            no questions
#
# Privacy: strongSwan is set to log no connection details (who, from where, when).
set -euo pipefail

SELF=/usr/local/sbin/brooog-ikev2
CONF=/etc/brooog-ikev2.conf
SW=/etc/swanctl
USERS=$SW/conf.d/brooog-users.conf
PSKF=$SW/conf.d/brooog-psk.conf
CLIENTS=/etc/brooog-ikev2/clients          # issued client certificates (NAME.crt)
CRL=$SW/x509crl/brooog-ikev2.crl
CLIENT=/root/ikev2-client                  # files for the apps
CERTBOT_VENV=/opt/brooog-certbot
LIVE=/etc/letsencrypt/live/brooog-ikev2
FWNAME=brooog-ikev2
VERSION=2.0

c_ok=$'\e[32m'; c_warn=$'\e[33m'; c_err=$'\e[31m'; c_b=$'\e[1m'; c_0=$'\e[0m'
say()  { echo "${c_b}==>${c_0} $*"; }
ok()   { echo "${c_ok}✓${c_0} $*"; }
warn() { echo "${c_warn}!${c_0} $*" >&2; }
die()  { echo "${c_err}✗ $*${c_0}" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "run as root: sudo bash $0 $*"

# ------------------------------------------------------------------ settings
HOST=""; EMAIL=""; FIRST_USER="vpnuser"; FIRST_PW=""; DNS="1.1.1.1,8.8.8.8"
POOL="10.10.10.0/24"; OWN_CA=0; YES=0; CERT=""; IFACE=""; CERTBOT=""; DEVICES=""; AUTH=""
load_conf() { [[ -f $CONF ]] && . "$CONF" || true; }
save_conf() {
    umask 077
    cat > "$CONF" <<EOF
# brooog-ikev2 $VERSION
HOST="$HOST"
CERT="$CERT"
CERTBOT="$CERTBOT"
POOL="$POOL"
DNS="$DNS"
IFACE="$IFACE"
DEVICES="$DEVICES"
AUTH="$AUTH"
EOF
}
# DEVICES: apple,android,windows   AUTH: eap,psk,cert   (servers from before 2.0: everything)
has_dev()  { [[ -z $DEVICES || ,$DEVICES, == *,$1,* ]]; }
has_auth() { [[ -z $AUTH || ,$AUTH, == *,$1,* ]]; }
need_auth() { has_auth "$1" || die "$2 isn't turned on for this server. Turn it on: bash $SELF --auth $AUTH,$1"; }
devices_text() {
    local d=()
    has_dev apple && d+=("iPhone, iPad, Mac"); has_dev android && d+=("Android"); has_dev windows && d+=("Windows")
    local IFS=/; echo "${d[*]}"
}

# The questions: which devices, then how they sign in (only what those devices can use)
ask_devices() {
    echo
    echo "${c_b}Which devices will connect?${c_0}"
    echo "  1) iPhone, iPad, Mac"
    echo "  2) Android"
    echo "  3) Windows"
    echo "  4) All of them"
    local a d=() x
    while :; do
        read -r -p "Choose 1-4, or several like 1,2 [4]: " a; a=${a:-4}; a=${a// /}
        [[ $a =~ ^[1-4](,[1-4])*$ ]] && break
        echo "  type numbers from the list, for example 4 or 1,2"
    done
    for x in ${a//,/ }; do
        case $x in 1) d+=(apple) ;; 2) d+=(android) ;; 3) d+=(windows) ;; 4) d=(apple android windows); break ;; esac
    done
    DEVICES=$(printf '%s\n' "${d[@]}" | awk '!s[$0]++' | paste -sd,)
}
ask_auth() {
    # Windows can only use username + password
    if [[ $DEVICES == windows ]]; then AUTH=eap; return; fi
    local who="iPhone, iPad, Mac, Android" max=2
    has_dev apple || who="Android"; has_dev android || who="iPhone, iPad, Mac"
    has_dev android && max=3
    echo
    echo "${c_b}How should they sign in?${c_0}"
    echo "  1) Username + password (EAP-MSCHAPv2)   easiest, one login per person$(has_dev windows && echo " - Windows uses this")"
    echo "  2) Pre-shared key (PSK)                 one key for all devices ($who)"
    has_dev android && echo "  3) Certificate (.p12)                   a file per device, nothing to type (Android)"
    has_dev windows && echo "  Windows always gets 1), even if you don't pick it."
    local a x m=()
    while :; do
        read -r -p "Choose 1-$max, or several like 1,2 [1]: " a; a=${a:-1}; a=${a// /}
        [[ $a =~ ^[1-$max](,[1-$max])*$ ]] && break
        echo "  type numbers from the list, for example 1 or 1,2"
    done
    for x in ${a//,/ }; do case $x in 1) m+=(eap) ;; 2) m+=(psk) ;; 3) m+=(cert) ;; esac; done
    AUTH=$(printf '%s\n' "${m[@]}" | awk '!s[$0]++' | paste -sd,)
}
check_choices() {
    [[ ,$DEVICES, =~ ^,((apple|android|windows),)+$ ]] || die "--devices: apple, android, windows or all (e.g. apple,android)"
    [[ ,$AUTH, =~ ^,((eap|psk|cert),)+$ ]] || die "--auth: eap, psk, cert (e.g. eap,psk)"
    # Windows needs username + password; PSK and certificates are for the others only
    if has_dev windows && ! has_auth eap; then AUTH="eap,$AUTH"; warn "Windows uses username + password: turned that on too"; fi
    if [[ $DEVICES == windows && $AUTH != eap ]]; then AUTH=eap; warn "Windows only: username + password"; fi
    # certificate logins are for Android only (iPhone, iPad and Mac use username + password or PSK)
    if has_auth cert && ! has_dev android; then
        AUTH=$(tr , '\n' <<<"$AUTH" | grep -vx cert | paste -sd,)
        [[ -n $AUTH ]] || AUTH=eap
        warn "certificate logins are for Android only: left out (sign-in: $AUTH)"
    fi
}

is_ip() { [[ $1 =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; }
public_ip() {
    curl -4 -fsS --max-time 8 https://api.ipify.org 2>/dev/null \
      || curl -4 -fsS --max-time 8 https://ifconfig.co 2>/dev/null \
      || ip -4 route get 1.1.1.1 | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}'
}
default_iface() { ip -4 route show default | awk '{for(i=1;i<=NF;i++) if($i=="dev"){print $(i+1); exit}}'; }
random_pw() { local s; s=$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9'); echo "${s:0:${1:-20}}"; }
valid_name() { [[ $1 =~ ^[A-Za-z0-9._@-]{1,64}$ ]]; }
uuid() { cat /proc/sys/kernel/random/uuid | tr a-z A-Z; }
fingerprint() { openssl x509 -in "$1" -noout -fingerprint -sha256 | cut -d= -f2; }
reload_creds() { swanctl --load-creds --clear >/dev/null 2>&1 || swanctl --load-creds >/dev/null; }

# ------------------------------------------------------------------ username + password logins
# One file, rewritten whole: secrets { eap-<n> { id = "<name>"  secret = "<pw>" } }
users_list() { [[ -f $USERS ]] && sed -n 's/^ *id = "\(.*\)"$/\1/p' "$USERS" || true; }
users_pairs() {   # name<TAB>password of every login
    [[ -f $USERS ]] || return 0
    awk '/id = "/ {gsub(/.*id = "|"$/, ""); id=$0} /secret = "/ {gsub(/.*secret = "|"$/, ""); print id "\t" $0}' "$USERS"
}
users_write() {   # stdin: "name<TAB>password" lines
    local tmp; tmp=$(mktemp)
    { echo "# brooog-ikev2: username + password logins (brooog-ikev2 --add-user / --del-user)"
      echo "secrets {"
      local n=0 name pw
      while IFS=$'\t' read -r name pw; do
          [[ -n $name ]] || continue
          n=$((n + 1))
          printf '    eap-%d {\n        id = "%s"\n        secret = "%s"\n    }\n' "$n" "$name" "$pw"
      done
      echo "}"; } > "$tmp"
    install -m 600 "$tmp" "$USERS"; rm -f "$tmp"
}
add_user() {
    local name=$1 pw=${2:-}
    valid_name "$name" || die "login names: letters, digits, . _ @ - (up to 64)"
    [[ -n $pw ]] || pw=$(random_pw)
    [[ $pw != *'"'* && $pw != *'\'* ]] || die "the password can't contain \" or \\"
    { users_pairs | awk -F'\t' -v n="$name" '$1 != n'; printf '%s\t%s\n' "$name" "$pw"; } | users_write
    reload_creds
    ok "login ${c_b}$name${c_0} / password ${c_b}$pw${c_0}"
}
del_user() {
    users_list | grep -qxF -- "$1" || die "no login called $1"
    users_pairs | awk -F'\t' -v n="$1" '$1 != n' | users_write
    reload_creds
    ok "removed $1 (a device using it stays connected until it reconnects)"
}

# ------------------------------------------------------------------ pre-shared key
psk_get() { [[ -f $PSKF ]] && sed -n 's/^ *secret = "\(.*\)"$/\1/p' "$PSKF" | head -1 || true; }
psk_set() {
    local tmp; tmp=$(mktemp)
    printf '# brooog-ikev2: the pre-shared key (brooog-ikev2 --psk new)\nsecrets {\n    ike-brooog {\n        secret = "%s"\n    }\n}\n' "$1" > "$tmp"
    install -m 600 "$tmp" "$PSKF"; rm -f "$tmp"
}

# ------------------------------------------------------------------ firewall
# Own rules, tagged with a comment; a small service puts them back at every boot (after ufw /
# netfilter-persistent), so they work next to whatever firewall the server already has.
write_firewall() {
    cat > /usr/local/sbin/$FWNAME-fw <<'EOF'
#!/usr/bin/env bash
# brooog-ikev2 firewall: IKEv2 in, NAT out for the VPN devices. --off removes the rules.
. /etc/brooog-ikev2.conf
TAG=brooog-ikev2
rule() {   # rule <table> <chain> <args...>: add once, at the top
    local t=$1 c=$2; shift 2
    iptables -t "$t" -C "$c" "$@" -m comment --comment $TAG 2>/dev/null \
      || iptables -t "$t" -I "$c" 1 "$@" -m comment --comment $TAG
}
off() {
    for t in filter nat mangle; do
        iptables -t $t -S 2>/dev/null | grep -- "--comment $TAG\b" | grep -v -- "$TAG-" | sed 's/^-A/-D/' | while read -r r; do
            eval iptables -t $t $r 2>/dev/null || true
        done
    done
}
if [[ ${1:-} == --off ]]; then off; exit 0; fi
IF=${IFACE:-$(ip -4 route show default | awk '{for(i=1;i<=NF;i++) if($i=="dev"){print $(i+1); exit}}')}
rule filter INPUT -p udp --dport 500 -j ACCEPT
rule filter INPUT -p udp --dport 4500 -j ACCEPT
rule filter INPUT -p esp -j ACCEPT
rule filter FORWARD -d "$POOL" -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
rule filter FORWARD -s "$POOL" -m policy --dir in --pol ipsec -j ACCEPT
rule mangle FORWARD -s "$POOL" -o "$IF" -p tcp --tcp-flags SYN,RST SYN -m tcpmss --mss 1361:1536 -j TCPMSS --set-mss 1360
rule nat POSTROUTING -s "$POOL" -o "$IF" -m policy --dir out --pol none -j MASQUERADE
EOF
    chmod 700 /usr/local/sbin/$FWNAME-fw
    cat > /etc/systemd/system/$FWNAME-fw.service <<EOF
[Unit]
Description=brooog-ikev2 firewall rules (IKEv2 in, NAT for VPN devices)
After=network-online.target ufw.service netfilter-persistent.service firewalld.service
Wants=network-online.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/$FWNAME-fw
ExecStop=/usr/local/sbin/$FWNAME-fw --off
[Install]
WantedBy=multi-user.target
EOF
    cat > /etc/sysctl.d/90-brooog-ikev2.conf <<'EOF'
# brooog-ikev2: forward the VPN devices' traffic
net.ipv4.ip_forward = 1
net.ipv4.conf.all.accept_redirects = 0
net.ipv4.conf.all.send_redirects = 0
net.ipv4.ip_no_pmtu_disc = 1
EOF
    sysctl -q -p /etc/sysctl.d/90-brooog-ikev2.conf
    systemctl daemon-reload
    systemctl enable $FWNAME-fw.service >/dev/null 2>&1
    systemctl restart $FWNAME-fw.service
}

# ------------------------------------------------------------------ certificate authority
# Always made: it signs the certificate logins. It also signs the server certificate when
# Let's Encrypt can't be used.
ensure_ca() {
    [[ -f $SW/private/ca.key && -f $SW/x509ca/ca.crt ]] && return 0
    pki --gen --type rsa --size 3072 --outform pem > $SW/private/ca.key 2>/dev/null
    chmod 600 $SW/private/ca.key
    pki --self --ca --lifetime 3650 --in $SW/private/ca.key --type rsa \
        --dn "CN=IKEv2 VPN CA ($HOST)" --outform pem > $SW/x509ca/ca.crt 2>/dev/null
    openssl x509 -in $SW/x509ca/ca.crt -noout 2>/dev/null || die "couldn't make the certificate authority"
}

cert_own_ca() {
    say "Server certificate from its own certificate authority"
    local san=(--san "$HOST")
    is_ip "$HOST" && san=(--san "$HOST" --san "@$HOST")
    pki --gen --type rsa --size 3072 --outform pem > $SW/private/server.key 2>/dev/null
    chmod 600 $SW/private/server.key
    # serverAuth + "IP security IKE intermediate": what Windows and macOS look for
    pki --pub --in $SW/private/server.key --type rsa 2>/dev/null \
      | pki --issue --lifetime 3650 --cacert $SW/x509ca/ca.crt --cakey $SW/private/ca.key \
            --dn "CN=$HOST" "${san[@]}" --flag serverAuth --flag ikeIntermediate --outform pem 2>/dev/null \
      > $SW/x509/server.crt
    openssl x509 -in $SW/x509/server.crt -noout 2>/dev/null || die "couldn't make the server certificate"
    rm -f $SW/x509ca/letsencrypt-chain.crt
    CERT=own-ca
    ok "certificate made (valid 10 years) - each device installs it once (ca.mobileconfig / ca.pem / ca.cer)"
}

# Windows wants the server's address as a DNS name in the certificate, never as an IP entry - and a
# Let's Encrypt certificate for an IP only has the IP entry. So a server without a domain name also
# gets a second certificate from its own CA just for Windows (which never sends the server name it
# expects, so strongSwan hands it this one; iPhone, Mac and Android get the Let's Encrypt one).
needs_win_cert() { [[ $CERT == letsencrypt ]] && is_ip "$HOST" && has_dev windows && has_auth eap; }
cert_windows_ip() {
    pki --gen --type rsa --size 3072 --outform pem > $SW/private/server-win.key 2>/dev/null
    chmod 600 $SW/private/server-win.key
    pki --pub --in $SW/private/server-win.key --type rsa 2>/dev/null \
      | pki --issue --lifetime 3650 --cacert $SW/x509ca/ca.crt --cakey $SW/private/ca.key \
            --dn "CN=$HOST" --san "@$HOST" --san "$HOST" --flag serverAuth --flag ikeIntermediate --outform pem 2>/dev/null \
      > $SW/x509/server-win.crt
    openssl x509 -in $SW/x509/server-win.crt -noout 2>/dev/null || die "couldn't make the Windows certificate"
}

# Certbot 5.3+ can get certificates for IP addresses (Let's Encrypt's 6-day "shortlived" profile);
# distribution packages are older, so it goes into its own Python environment.
certbot_ok() {   # certbot_ok PATH: is it certbot 5.3 or newer?
    local v; v=$("$1" --version 2>/dev/null | awk '{print $2}') || return 1
    [[ -n $v && $(printf '5.3\n%s\n' "$v" | sort -V | head -1) == 5.3 ]]
}
get_certbot() {
    CERTBOT=$CERTBOT_VENV/bin/certbot
    certbot_ok "$CERTBOT" && return 0
    say "Installing certbot (Let's Encrypt)"
    apt-get install -y -qq python3-venv >/dev/null 2>&1 || true
    rm -rf "$CERTBOT_VENV"
    if python3 -m venv "$CERTBOT_VENV" >/dev/null 2>&1 \
       && "$CERTBOT_VENV/bin/pip" install -q --upgrade pip >/dev/null 2>&1 \
       && "$CERTBOT_VENV/bin/pip" install -q 'certbot>=5.3' >/dev/null 2>&1 && certbot_ok "$CERTBOT"; then
        return 0
    fi
    rm -rf "$CERTBOT_VENV"
    if command -v snap >/dev/null && snap install --classic certbot >/dev/null 2>&1 && certbot_ok /snap/bin/certbot; then
        CERTBOT=/snap/bin/certbot; return 0
    fi
    CERTBOT=""
    return 1
}

write_acme_hooks() {
    cat > /usr/local/sbin/$FWNAME-acme <<EOF
#!/bin/sh
# brooog-ikev2: certbot hooks. open/close TCP 80 for the Let's Encrypt check; deploy = the new
# certificate into strongSwan.
case "\$1" in
open)  iptables -C INPUT -p tcp --dport 80 -m comment --comment $FWNAME-acme -j ACCEPT 2>/dev/null \\
         || iptables -I INPUT 1 -p tcp --dport 80 -m comment --comment $FWNAME-acme -j ACCEPT ;;
close) iptables -D INPUT -p tcp --dport 80 -m comment --comment $FWNAME-acme -j ACCEPT 2>/dev/null || true ;;
deploy)
    L=$LIVE
    [ -f "\$L/cert.pem" ] || exit 0
    install -m 644 "\$L/cert.pem"    $SW/x509/server.crt
    install -m 644 "\$L/chain.pem"   $SW/x509ca/letsencrypt-chain.crt
    install -m 600 "\$L/privkey.pem" $SW/private/server.key
    swanctl --load-creds >/dev/null 2>&1 || true ;;
esac
EOF
    chmod 700 /usr/local/sbin/$FWNAME-acme
}

cert_letsencrypt() {
    if is_ip "$HOST"; then say "Let's Encrypt certificate for the IP address $HOST"
    else say "Let's Encrypt certificate for $HOST"; fi
    if ss -Hltn 'sport = :80' 2>/dev/null | grep -q .; then
        warn "something already uses TCP port 80 on this server, so Let's Encrypt can't check it"
        return 1
    fi
    get_certbot || { warn "couldn't install certbot 5.3+ (needed for Let's Encrypt here)"; return 1; }
    write_acme_hooks
    local mail=(--register-unsafely-without-email) what=(-d "$HOST")
    [[ -n $EMAIL ]] && mail=(-m "$EMAIL")
    is_ip "$HOST" && what=(--preferred-profile shortlived --ip-address "$HOST")
    if "$CERTBOT" certonly --standalone --non-interactive --agree-tos "${mail[@]}" \
            --cert-name brooog-ikev2 "${what[@]}" --key-type rsa --rsa-key-size 2048 \
            --pre-hook "$SELF_HOOK open" --post-hook "$SELF_HOOK close" --deploy-hook "$SELF_HOOK deploy" \
            >/tmp/$FWNAME-certbot.log 2>&1 && [[ -f $LIVE/cert.pem ]]; then
        /usr/local/sbin/$FWNAME-acme deploy
        # renew on its own (IP certificates last 6 days, so it checks twice a day)
        cat > /etc/systemd/system/$FWNAME-renew.service <<EOF
[Unit]
Description=brooog-ikev2: renew the Let's Encrypt certificate
[Service]
Type=oneshot
ExecStart=$CERTBOT renew --cert-name brooog-ikev2 --quiet
EOF
        cat > /etc/systemd/system/$FWNAME-renew.timer <<EOF
[Unit]
Description=brooog-ikev2: renew the Let's Encrypt certificate twice a day
[Timer]
OnCalendar=*-*-* 03,15:00:00
RandomizedDelaySec=3h
Persistent=true
[Install]
WantedBy=timers.target
EOF
        systemctl daemon-reload
        systemctl enable --now $FWNAME-renew.timer >/dev/null 2>&1
        CERT=letsencrypt
        ok "Let's Encrypt certificate (renews by itself) - devices need nothing installed"
        return 0
    fi
    /usr/local/sbin/$FWNAME-acme close
    warn "Let's Encrypt didn't work (details: /tmp/$FWNAME-certbot.log)."
    is_ip "$HOST" || warn "Is $HOST pointing at this server?"
    warn "Is TCP port 80 open in your provider's firewall (security group / cloud firewall)?"
    return 1
}

# ------------------------------------------------------------------ certificate logins
cert_list() { [[ -d $CLIENTS ]] && find "$CLIENTS" -maxdepth 1 -name '*.crt' -printf '%f\n' | sed 's/\.crt$//' | sort || true; }

make_crl() {   # make_crl [cert-to-revoke]
    local args=(--signcrl --cacert $SW/x509ca/ca.crt --cakey $SW/private/ca.key --lifetime 3650 --outform pem)
    [[ -f $CRL ]] && args+=(--lastcrl "$CRL")
    [[ -n ${1:-} ]] && args+=(--reason key-compromise --cert "$1")
    local tmp; tmp=$(mktemp)
    pki "${args[@]}" > "$tmp" 2>/dev/null && [[ -s $tmp ]] || { rm -f "$tmp"; die "couldn't update the revocation list"; }
    install -m 644 "$tmp" "$CRL"; rm -f "$tmp"
}

# iPhone / iPad / Mac: just the server's certificate authority (own-CA servers, for the
# username + password and pre-shared key logins in the IKEv2 VPN app)
write_ca_mobileconfig() {
    cat > "$1" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>PayloadContent</key>
    <array>
        <dict>
            <key>PayloadType</key><string>com.apple.security.root</string>
            <key>PayloadIdentifier</key><string>com.brooog.ikev2.$HOST.ca</string>
            <key>PayloadUUID</key><string>$(uuid)</string>
            <key>PayloadVersion</key><integer>1</integer>
            <key>PayloadDisplayName</key><string>IKEv2 VPN CA ($HOST)</string>
            <key>PayloadContent</key><data>$(openssl x509 -in $SW/x509ca/ca.crt -outform der | base64 -w0)</data>
        </dict>
    </array>
    <key>PayloadType</key><string>Configuration</string>
    <key>PayloadIdentifier</key><string>com.brooog.ikev2.$HOST.ca-profile</string>
    <key>PayloadUUID</key><string>$(uuid)</string>
    <key>PayloadVersion</key><integer>1</integer>
    <key>PayloadDisplayName</key><string>IKEv2 VPN certificate ($HOST)</string>
    <key>PayloadDescription</key><string>Lets this device trust your IKEv2 VPN server. https://brooog.com/ikev2</string>
</dict>
</plist>
EOF
}

add_cert() {
    local name=$1
    valid_name "$name" || die "certificate names: letters, digits, . _ @ - (up to 64)"
    [[ ${name,,} != ca ]] || die "pick another name (ca is used for the server's certificate files)"
    [[ -f $CLIENTS/$name.crt ]] && die "a certificate called $name exists: --del-cert $name first"
    mkdir -p "$CLIENTS" "$CLIENT"; chmod 700 "$CLIENTS" "$CLIENT"
    local key pw tmp; tmp=$(mktemp -d); key=$tmp/key.pem; pw=$(random_pw 12)
    pki --gen --type rsa --size 2048 --outform pem > "$key" 2>/dev/null
    pki --pub --in "$key" --type rsa 2>/dev/null \
      | pki --issue --lifetime 3650 --cacert $SW/x509ca/ca.crt --cakey $SW/private/ca.key \
            --dn "CN=$name" --san "$name" --flag clientAuth --outform pem 2>/dev/null > "$CLIENTS/$name.crt"
    openssl x509 -in "$CLIENTS/$name.crt" -noout 2>/dev/null || { rm -rf "$tmp"; die "couldn't make the certificate"; }
    # 3DES/SHA-1 protection: what every Android version can open
    openssl pkcs12 -export -inkey "$key" -in "$CLIENTS/$name.crt" -certfile $SW/x509ca/ca.crt -name "$name" \
        -keypbe PBE-SHA1-3DES -certpbe PBE-SHA1-3DES -macalg sha1 -passout "pass:$pw" -out "$CLIENT/$name.p12"
    rm -rf "$tmp"
    printf '%s\n' "$pw" > "$CLIENTS/$name.pass"; chmod 600 "$CLIENTS/$name.pass" "$CLIENT/$name.p12"
    ok "certificate login ${c_b}$name${c_0}: $CLIENT/$name.p12 (Android) - password ${c_b}$pw${c_0}"
}

del_cert() {
    local name=$1
    [[ -f $CLIENTS/$name.crt ]] || die "no certificate called $name"
    make_crl "$CLIENTS/$name.crt"
    rm -f "$CLIENTS/$name.crt" "$CLIENTS/$name.pass" "$CLIENT/$name.p12" "$CLIENT/$name.mobileconfig"
    reload_creds
    ok "revoked $name (a device using it stays connected until it reconnects)"
}

# ------------------------------------------------------------------ strongSwan
# Three connections with the same settings, one per way of signing in. strongSwan picks the one
# that matches what the device sends (and switches to the next if it doesn't fit).
write_swanctl() {
    local common="        version = 2
        # newest first. ...-modp2048 for Android and the IKEv2 VPN app on Windows; the -modp1024
        # ones only so Windows' own VPN client works without changes (windows-setup.ps1 sets better)
        proposals = aes256gcm16-prfsha384-ecp384,aes256gcm16-prfsha256-ecp256,aes256gcm16-prfsha256-curve25519,aes256gcm16-prfsha256-modp2048,aes128gcm16-prfsha256-ecp256,aes256-sha256-ecp256,aes256-sha256-modp2048,aes128-sha256-modp2048,aes256-sha384-modp2048,aes256-sha256-modp1024,aes256-sha1-modp1024
        pools = brooog-pool
        send_cert = always
        fragmentation = yes
        unique = never
        dpd_delay = 30s
        rekey_time = 0s
        mobike = yes"
    local child="        children {
            brooog-ikev2 {
                local_ts = 0.0.0.0/0
                # with and without a new key exchange (PFS) when devices renew the keys
                esp_proposals = aes256gcm16-ecp256,aes256gcm16-modp2048,aes256gcm16-curve25519,aes128gcm16-ecp256,aes256gcm16,aes128gcm16,aes256-sha256-modp2048,aes256-sha256,aes128-sha256,aes256-sha1
                rekey_time = 0s
                dpd_action = clear
            }
        }"
    local win_conn=""
    if needs_win_cert && [[ -f $SW/x509/server-win.crt ]]; then
        win_conn="    # Windows, username + password: Windows doesn't say which server name it expects, needs the
    # IP as a DNS name in the certificate, and signs in as its own IP address - so it gets this
    # connection and server-win.crt (from our own CA). Phones and Macs name the server (as an IP
    # address, which doesn't match @$HOST) and sign in as a name, so they get brooog-eap.
    brooog-eap-win {
$common
        local {
            auth = pubkey
            certs = server-win.crt
            id = @$HOST
        }
        remote {
            auth = eap-mschapv2
            id = 0.0.0.0/0
            eap_id = %any
        }
$child
    }"
    fi
    local eap_conn="" cert_conn="" psk_conn=""
    has_auth eap && eap_conn="    # username + password (EAP-MSCHAPv2); the server proves itself with its certificate
    brooog-eap {
$common
        local {
            auth = pubkey
            certs = server.crt
            id = $HOST
        }
        remote {
            auth = eap-mschapv2
            eap_id = %any
        }
$child
    }"
    has_auth cert && cert_conn="    # a certificate made by brooog-ikev2 --add-cert (revoked ones are refused)
    brooog-cert {
$common
        local {
            auth = pubkey
            certs = server.crt
            id = $HOST
        }
        remote {
            auth = pubkey
            cacerts = ca.crt
            revocation = strict
        }
$child
    }"
    has_auth psk && psk_conn="    # the pre-shared key (brooog-ikev2 --psk); any Local ID
    brooog-psk {
$common
        local {
            auth = psk
            id = $HOST
        }
        remote {
            auth = psk
            id = %any
        }
$child
    }"
    cat > $SW/conf.d/brooog-ikev2.conf <<EOF
# brooog-ikev2 $VERSION - IKEv2 for: $(devices_text). Sign-in: ${AUTH:-eap,psk,cert}. https://brooog.com/ikev2
connections {
$win_conn
$eap_conn
$cert_conn
$psk_conn
}
pools {
    brooog-pool {
        addrs = $POOL
        dns = $DNS
    }
}
EOF
    # no connection logs (who, from where, when): errors only, nothing kept
    cat > /etc/strongswan.d/zz-brooog-nolog.conf <<'EOF'
charon {
    filelog { }
    syslog {
        daemon {
            default = -1
            ike = 0
        }
        auth {
            default = -1
        }
    }
}
charon-systemd {
    journal {
        default = -1
        ike = 0
    }
}
EOF
}

sw_service() {
    for u in strongswan strongswan-swanctl; do
        systemctl cat "$u.service" >/dev/null 2>&1 && { echo "$u"; return; }
    done
    echo strongswan
}

# ------------------------------------------------------------------ files for the apps
write_client_files() {
    mkdir -p "$CLIENT"; chmod 700 "$CLIENT"
    rm -f "$CLIENT"/ca.crt "$CLIENT"/ca.pem "$CLIENT"/ca.cer "$CLIENT"/ca.mobileconfig
    rm -f "$CLIENT/windows-setup.ps1"
    if [[ $CERT == own-ca ]]; then
        has_dev android && cp $SW/x509ca/ca.crt "$CLIENT/ca.pem"                              # Android (PEM)
        has_dev windows && openssl x509 -in $SW/x509ca/ca.crt -outform der -out "$CLIENT/ca.cer"   # Windows
        has_dev apple && write_ca_mobileconfig "$CLIENT/ca.mobileconfig"                      # iPhone, iPad, Mac
    elif needs_win_cert; then
        openssl x509 -in $SW/x509ca/ca.crt -outform der -out "$CLIENT/ca.cer"   # Windows only
    fi
    if has_dev windows && has_auth eap; then write_windows_ps1; fi
    summary > "$CLIENT/README.txt"
    chmod 600 "$CLIENT"/* 2>/dev/null || true
}

write_windows_ps1() {
    local import=""
    [[ -f $CLIENT/ca.cer ]] && import='
# the server uses its own certificate authority: trust it on this PC (once)
$ca = Join-Path $PSScriptRoot "ca.cer"
if (Test-Path $ca) { Import-Certificate -FilePath $ca -CertStoreLocation Cert:\LocalMachine\Root | Out-Null; Write-Host "Certificate installed." }
else { Write-Warning "ca.cer not found next to this script: download it too." }'
    cat > "$CLIENT/windows-setup.ps1" <<EOF
# IKEv2 VPN in Windows' own VPN settings (not needed with the IKEv2 VPN app). Username + password.
# Right-click PowerShell > Run as administrator, then:  powershell -ExecutionPolicy Bypass -File .\\windows-setup.ps1
\$Server = "$HOST"
\$Name = "IKEv2 VPN ($HOST)"
$import
Remove-VpnConnection -Name \$Name -Force -AllUserConnection -ErrorAction SilentlyContinue
Add-VpnConnection -Name \$Name -ServerAddress \$Server -TunnelType Ikev2 -AuthenticationMethod Eap -EncryptionLevel Required -AllUserConnection -RememberCredential
# stronger than Windows' defaults
Set-VpnConnectionIPsecConfiguration -ConnectionName \$Name -AuthenticationTransformConstants GCMAES256 -CipherTransformConstants GCMAES256 -EncryptionMethod AES256 -IntegrityCheckMethod SHA256 -DHGroup Group14 -PfsGroup None -AllUserConnection -Force
Write-Host "Done: Settings > Network & internet > VPN > \$Name > Connect, and sign in with your VPN username and password."
EOF
}

summary() {   # plain text: what each device needs
    local psk; psk=$(psk_get)
    echo "IKEv2 VPN - $HOST                       guide: https://brooog.com/ikev2"
    echo
    echo "Server address : $HOST"
    echo "Devices        : $(devices_text | sed 's#/# · #g')"
    if [[ $CERT == own-ca ]]; then
        local f=(); has_dev apple && f+=("iPhone/iPad/Mac: ca.mobileconfig"); has_dev android && f+=("Android: ca.pem"); has_dev windows && f+=("Windows: ca.cer")
        echo "Certificate    : own certificate authority - install it once on each device"
        echo "                 ($(IFS=,; echo "${f[*]}" | sed 's/,/, /g'))"
        echo "                 SHA-256 $(fingerprint $SW/x509ca/ca.crt)"
    elif needs_win_cert; then
        if [[ $DEVICES == windows ]]; then
            echo "Certificate    : Let's Encrypt for the IP address - Windows needs ca.cer installed once"
            echo "                 (or use a domain name: then Windows needs nothing)"
        else
            echo "Certificate    : Let's Encrypt for the IP address - nothing to install on $(devices_text | sed 's#/Windows##; s#/# and #g')"
            echo "                 Windows: install ca.cer once (or use a domain name: then Windows needs nothing)"
        fi
        echo "                 SHA-256 $(fingerprint $SW/x509ca/ca.crt)"
    else
        echo "Certificate    : Let's Encrypt - nothing to install on any device"
    fi
    local other; other=$(devices_text | sed 's#/Windows##; s#^Windows$##; s#/# and #g')
    if has_auth eap; then
        echo
        echo "Username + password (EAP-MSCHAPv2) - $(devices_text | sed 's#/#, #g')"
        users_pairs | awk -F'\t' '{printf "     %-20s password: %s\n", $1, $2}'
    fi
    if has_auth psk && [[ -n $other ]]; then
        echo
        echo "Pre-shared key (PSK) - $other"
        echo "     Shared secret: $psk"
        echo "     Remote ID: $HOST   Local ID: anything (e.g. your name)"
    fi
    if has_auth cert && has_dev android; then
        echo
        echo "Certificate (.p12) - Android: import NAME.p12 in the app"
        local n any=0
        for n in $(cert_list); do
            any=1; printf '     %-20s password: %s\n' "$n" "$(cat "$CLIENTS/$n.pass" 2>/dev/null)"
        done
        [[ $any -eq 1 ]] || echo "     (none: brooog-ikev2 --add-cert NAME)"
    fi
    echo
    echo "Get the files on a phone or PC: brooog-ikev2 --share"
}

show() {
    load_conf
    [[ -n $HOST ]] || die "not installed yet: bash $0"
    echo
    summary
    echo
}

# --share: one link (and QR code) for 10 minutes with every file, over HTTPS when the server has
# a Let's Encrypt certificate. Random port and path; nothing is left running.
share() {
    load_conf
    [[ -d $CLIENT ]] || die "not installed yet"
    command -v python3 >/dev/null || apt-get install -y -qq python3 >/dev/null
    command -v qrencode >/dev/null || apt-get install -y -qq qrencode >/dev/null 2>&1 || true
    local port token dir scheme=http url
    port=$(( 20000 + RANDOM % 20000 )); token=$(random_pw 16)
    dir=$(mktemp -d); mkdir -p "$dir/$token"; chmod 755 "$dir"
    cp "$CLIENT"/*.mobileconfig "$CLIENT"/*.p12 "$CLIENT"/ca.pem "$CLIENT"/ca.cer "$CLIENT"/windows-setup.ps1 "$dir/$token/" 2>/dev/null || true
    {
        echo '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        echo "<title>IKEv2 VPN files</title><style>body{font:16px -apple-system,Segoe UI,Roboto,sans-serif;max-width:560px;margin:24px auto;padding:0 16px;line-height:1.5}a{display:block;padding:12px 14px;margin:8px 0;border:1px solid #ccd;border-radius:10px;text-decoration:none;color:#0b5cd5}small{color:#667}</style>"
        echo "<h2>IKEv2 VPN · $HOST</h2><p><small>This page closes in 10 minutes.</small></p>"
        local f
        [[ -f $dir/$token/ca.mobileconfig ]] && echo "<a href=\"ca.mobileconfig\">📱 ca.mobileconfig<br><small>iPhone, iPad, Mac: the server's certificate - install it first</small></a>"
        for f in "$dir/$token"/*.p12; do [[ -f $f ]] && echo "<a href=\"$(basename "$f")\">🤖 $(basename "$f")<br><small>Android: certificate login - import in the IKEv2 VPN app</small></a>"; done
        [[ -f $dir/$token/ca.pem ]] && echo "<a href=\"ca.pem\">🤖 ca.pem<br><small>Android: the server's certificate (PEM) - import in the IKEv2 VPN app</small></a>"
        [[ -f $dir/$token/ca.cer ]] && echo "<a href=\"ca.cer\">🪟 ca.cer<br><small>Windows: the server's certificate - install it once (Local Computer, Trusted Root)</small></a>"
        echo "<a href=\"windows-setup.ps1\">🪟 windows-setup.ps1<br><small>Windows' own VPN settings (not needed with the IKEv2 VPN app)</small></a>"
        echo "<p><small>Username/password and pre-shared key logins need no file. Guide: <a style=\"display:inline;border:0;padding:0\" href=\"https://brooog.com/ikev2\">brooog.com/ikev2</a></small></p>"
    } > "$dir/$token/index.html"
    chmod -R a+rX "$dir"
    cat > "$dir/serve.py" <<'EOF'
import http.server, ssl, sys, os
port, root, cert, key = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
H = http.server.SimpleHTTPRequestHandler
H.extensions_map.update({".mobileconfig": "application/x-apple-aspen-config", ".p12": "application/x-pkcs12",
                         ".pem": "application/x-pem-file", ".cer": "application/pkix-cert", ".ps1": "text/plain"})
class Quiet(H):
    def log_message(self, *a): pass
    def list_directory(self, path): self.send_error(404); return None
os.chdir(root)
srv = http.server.ThreadingHTTPServer(("0.0.0.0", port), Quiet)
if cert != "-":
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(cert, key)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
srv.serve_forever()
EOF
    local cert=- key=-
    if [[ $CERT == letsencrypt && -f $LIVE/fullchain.pem ]]; then scheme=https; cert=$LIVE/fullchain.pem; key=$LIVE/privkey.pem; fi
    url="$scheme://$HOST:$port/$token/"
    iptables -I INPUT 1 -p tcp --dport "$port" -m comment --comment $FWNAME-share -j ACCEPT
    trap 'iptables -D INPUT -p tcp --dport '"$port"' -m comment --comment '"$FWNAME"'-share -j ACCEPT 2>/dev/null; rm -rf '"$dir"'' EXIT
    echo
    echo "Open this on the phone or PC (10 minutes; Ctrl+C stops it sooner):"
    echo "  ${c_b}$url${c_0}"
    command -v qrencode >/dev/null && qrencode -t ansiutf8 -m 1 "$url" || true
    [[ $scheme == http ]] && echo "  Check the certificate's fingerprint on the device: $(fingerprint $SW/x509ca/ca.crt)"
    echo "  If it doesn't open: allow TCP $port in your provider's firewall for a moment."
    echo
    timeout 600 python3 -I "$dir/serve.py" "$port" "$dir" "$cert" "$key" >/dev/null 2>&1 || true
    ok "sharing stopped"
}

status() {
    load_conf
    local svc; svc=$(sw_service)
    echo "strongSwan : $(systemctl is-active "$svc" 2>/dev/null || echo inactive)"
    echo "firewall   : $(systemctl is-active $FWNAME-fw 2>/dev/null || echo inactive)"
    echo "server     : ${HOST:-?} (${CERT:-?})"
    if [[ -f $SW/x509/server.crt ]]; then
        local note=""; [[ $CERT == letsencrypt ]] && note=" (renews by itself: systemctl status $FWNAME-renew.timer)"
        echo "certificate: until $(openssl x509 -in $SW/x509/server.crt -noout -enddate | cut -d= -f2)$note"
    fi
    echo "devices    : $(devices_text | sed 's#/# · #g')"
    echo "sign-in    : ${AUTH:-eap,psk,cert} ($(users_list | wc -l) username(s), $(cert_list | wc -l) certificate(s))"
    echo "connected  : $(swanctl --list-sas 2>/dev/null | grep -c 'ESTABLISHED' || true) device(s)"
}

uninstall() {
    load_conf
    say "Removing the IKEv2 VPN set up by this script"
    local svc; svc=$(sw_service)
    systemctl disable --now $FWNAME-fw.service $FWNAME-renew.timer >/dev/null 2>&1 || true
    /usr/local/sbin/$FWNAME-fw --off 2>/dev/null || true
    [[ -n ${CERTBOT:-} && -x $CERTBOT ]] && "$CERTBOT" delete --cert-name brooog-ikev2 --non-interactive >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/$FWNAME-fw.service /etc/systemd/system/$FWNAME-renew.{service,timer} \
          /usr/local/sbin/$FWNAME-fw /usr/local/sbin/$FWNAME-acme /etc/sysctl.d/90-brooog-ikev2.conf
    rm -f $SW/conf.d/brooog-ikev2.conf "$USERS" "$PSKF" "$CRL" /etc/strongswan.d/zz-brooog-nolog.conf
    rm -f $SW/x509/server.crt $SW/private/server.key $SW/x509ca/letsencrypt-chain.crt $SW/x509/server-win.crt $SW/private/server-win.key
    rm -f /etc/letsencrypt/renewal-hooks/{pre,post,deploy}/$FWNAME.sh   # left by version 1
    if [[ ${1:-} == --all ]]; then
        rm -f $SW/x509ca/ca.crt $SW/private/ca.key; rm -rf /etc/brooog-ikev2 "$CERTBOT_VENV"
        apt-get purge -y -qq 'strongswan*' charon-systemd libcharon-extra-plugins libstrongswan-extra-plugins >/dev/null 2>&1 || true
    else
        systemctl restart "$svc" >/dev/null 2>&1 || true
    fi
    rm -rf "$CLIENT"; rm -f "$CONF" "$SELF"
    systemctl daemon-reload
    ok "removed (the certificate authority and issued certificates are kept unless you use --uninstall --all)"
}

# ------------------------------------------------------------------ install
install_vpn() {
    load_conf
    while [[ $# -gt 0 ]]; do
        case $1 in
            --host) HOST=$2; shift 2 ;;
            --email) EMAIL=$2; shift 2 ;;
            --user) FIRST_USER=$2; shift 2 ;;
            --password) FIRST_PW=$2; shift 2 ;;
            --dns) DNS=$2; shift 2 ;;
            --pool) POOL=$2; shift 2 ;;
            --own-ca) OWN_CA=1; shift ;;
            --devices) DEVICES=${2,,}; [[ $DEVICES == all ]] && DEVICES=apple,android,windows; shift 2 ;;
            --auth) AUTH=${2,,}; [[ $AUTH == all ]] && AUTH=eap,psk,cert; shift 2 ;;
            --yes|-y) YES=1; shift ;;
            *) die "unknown option $1 (see the top of this script)" ;;
        esac
    done

    . /etc/os-release 2>/dev/null || true
    [[ ${ID:-} == ubuntu || ${ID:-} == debian || ${ID_LIKE:-} == *debian* ]] \
        || die "this script is for Ubuntu 22.04+ or Debian 12+ (found: ${PRETTY_NAME:-unknown})"
    command -v systemctl >/dev/null || die "systemd is needed"

    IFACE=$(default_iface); [[ -n $IFACE ]] || die "no default network route found"
    local myip; myip=$(public_ip)
    if [[ -z $HOST ]]; then
        if [[ $YES -eq 1 ]]; then HOST=$myip
        else
            echo
            echo "Do you have a domain name pointing at this server (e.g. vpn.example.com)?"
            echo "If not, just press Enter: the server's IP address gets a free certificate too."
            read -r -p "Domain name [$myip]: " HOST
            HOST=${HOST:-$myip}
        fi
    fi
    HOST=${HOST,,}
    [[ $HOST =~ ^[a-z0-9.-]+$ ]] || die "not a valid domain name or IP: $HOST"
    if [[ -z $DEVICES ]]; then
        if [[ $YES -eq 1 ]]; then DEVICES=apple,android,windows; else ask_devices; fi
    fi
    if [[ -z $AUTH ]]; then
        if [[ $YES -eq 1 ]]; then AUTH=eap; else ask_auth; fi
    fi
    check_choices
    if has_dev windows && is_ip "$HOST" && [[ $YES -ne 1 ]]; then
        echo "${c_warn}Tip:${c_0} with a domain name Windows trusts the server with nothing to install; with only"
        echo "     an IP address, each Windows PC installs one certificate file (ca.cer) once."
    fi
    valid_name "$FIRST_USER" || die "login names: letters, digits, . _ @ -"
    [[ $POOL =~ ^[0-9.]+/[0-9]+$ ]] || die "--pool must look like 10.10.10.0/24"
    if ip -4 route | awk '{print $1}' | grep -qx "$POOL"; then die "$POOL is already used on this server: pick another with --pool"; fi
    if ! is_ip "$HOST"; then
        local resolved; resolved=$(getent ahostsv4 "$HOST" | awk 'NR==1{print $1}')
        [[ -n $resolved ]] || die "$HOST doesn't resolve yet: point it at $myip (an A record) and run again"
        [[ $resolved == "$myip" ]] || warn "$HOST points at $resolved, but this server is $myip"
    fi

    say "Installing strongSwan"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq strongswan-swanctl charon-systemd strongswan-pki libcharon-extra-plugins \
        libstrongswan-standard-plugins libstrongswan-extra-plugins iptables openssl curl python3 >/dev/null
    systemctl disable --now strongswan-starter >/dev/null 2>&1 || true
    mkdir -p $SW/{conf.d,x509,x509ca,x509crl,private} "$CLIENTS"; chmod 700 "$CLIENTS"
    # the script installs itself first: certbot's renewal hooks call it
    [[ "$(readlink -f "$0")" == "$SELF" ]] || install -m 700 "$0" "$SELF"

    rm -f /etc/letsencrypt/renewal-hooks/{pre,post,deploy}/$FWNAME.sh   # version 1's hooks
    ensure_ca
    [[ -f $CRL ]] || make_crl
    if [[ $OWN_CA -eq 1 ]] || ! cert_letsencrypt; then
        cert_own_ca
    fi
    if needs_win_cert; then cert_windows_ip; else rm -f $SW/x509/server-win.crt $SW/private/server-win.key; fi

    write_swanctl
    if has_auth eap && ! users_list | grep -q .; then
        [[ -n $FIRST_PW ]] || FIRST_PW=$(random_pw)
        printf '%s\t%s\n' "$FIRST_USER" "$FIRST_PW" | users_write
    fi
    if has_auth psk; then [[ -n $(psk_get) ]] || psk_set "$(random_pw 24)"; else rm -f "$PSKF"; fi
    save_conf

    say "Firewall and forwarding"
    write_firewall
    ok "UDP 500 and 4500 open, devices' traffic goes out through $IFACE"

    local svc; svc=$(sw_service)
    systemctl enable "$svc" >/dev/null 2>&1 || true
    systemctl restart "$svc"
    sleep 2
    swanctl --load-all >/dev/null
    swanctl --list-conns 2>/dev/null | grep -q '^brooog-' || die "strongSwan didn't load the VPN - see: journalctl -u $svc"
    ok "strongSwan running"

    if has_auth cert; then cert_list | grep -q . || add_cert "$FIRST_USER" >/dev/null; fi
    rm -f "$CLIENT"/*.mobileconfig 2>/dev/null || true   # per-login profiles from earlier versions
    write_client_files
    show
    echo "${c_warn}If your provider has its own firewall (security group, cloud firewall):${c_0}"
    echo "  open ${c_b}UDP 500${c_0} and ${c_b}UDP 4500${c_0} there too$( [[ $CERT == letsencrypt ]] && echo ", and keep ${c_b}TCP 80${c_0} open for the certificate renewals")."
    echo "Next: ${c_b}brooog-ikev2 --share${c_0} to get the files on your devices. More: brooog-ikev2 --help"
}

SELF_HOOK=/usr/local/sbin/$FWNAME-acme
case ${1:-} in
    --add-user)  [[ -n ${2:-} ]] || die "usage: brooog-ikev2 --add-user NAME [PASSWORD]"; load_conf; need_auth eap "Username + password"; add_user "$2" "${3:-}"; write_client_files ;;
    --del-user)  [[ -n ${2:-} ]] || die "usage: brooog-ikev2 --del-user NAME"; load_conf; del_user "$2"; write_client_files ;;
    --users)     users_list ;;
    --add-cert)  [[ -n ${2:-} ]] || die "usage: brooog-ikev2 --add-cert NAME"; load_conf; need_auth cert "Certificate login"; add_cert "$2"; write_client_files ;;
    --del-cert)  [[ -n ${2:-} ]] || die "usage: brooog-ikev2 --del-cert NAME"; load_conf; del_cert "$2"; write_client_files ;;
    --certs)     cert_list ;;
    --psk)       load_conf; need_auth psk "The pre-shared key"
                 if [[ ${2:-} == new ]]; then psk_set "$(random_pw 24)"; reload_creds; write_client_files
                     warn "new pre-shared key: update it on every device that uses one"; fi
                 echo "Pre-shared key: ${c_b}$(psk_get)${c_0}   (Remote ID: $HOST)" ;;
    --show)      show ;;
    --share)     share ;;
    --status)    status ;;
    --uninstall) uninstall "${2:-}" ;;
    --version)   echo "brooog-ikev2 $VERSION" ;;
    -h|--help)   sed -n '2,/^set -euo/p' "$0" | sed '$d' ;;
    *)           install_vpn "$@" ;;
esac
