#!/usr/bin/env python3
"""Turn on brooog's certificate (Android file) logins WITHOUT reinstalling brooog or restarting strongSwan.

    python3 brooog-cert.py [--swanctl-dir /etc/swanctl] [--conf /etc/brooog-ikev2.conf] [--no-load] [--check]

brooog-ikev2 --auth ...,cert would re-run its whole install and restart strongSwan (every device drops). This does
only what that install adds for certificate logins:

1. /etc/swanctl/conf.d/brooog-cert.conf with the "brooog-cert" connection, built from brooog's own "brooog-eap"
   (or "brooog-psk") connection: the same proposals, pool and children, with brooog's certificate remote side
   (auth = pubkey, cacerts = ca.crt, revocation = strict). If brooog later writes its own "brooog-cert", strongSwan
   merges the two identical sections.
2. AUTH in /etc/brooog-ikev2.conf gets ",cert", so `brooog-ikev2 --add-cert NAME` works.
3. `swanctl --load-conns`: the running strongSwan picks up the new connection; nothing is restarted.

brooog's CA (x509ca/ca.crt) and revocation list (x509crl/) always exist on a brooog server: they are not created here.
Output is English. Exit 0 = cert logins are on (or already were), 1 = could not do it (nothing half-changed).
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

CONN_NAME = "brooog-cert"
SOURCES = ("brooog-eap", "brooog-psk")  # the connection whose settings are copied, in this order
REMOTE = """        remote {
            auth = pubkey
            cacerts = ca.crt
            revocation = strict
        }"""
LOCAL = """        local {
            auth = pubkey
            certs = server.crt
            id = %s
        }"""


class Problem(Exception):
    pass


def find_block(text, name):
    """(start, end) of "name { ... }" in a swanctl file (brace-matched), or None."""
    m = re.search(r"(?m)^([ \t]*)%s[ \t]*\{" % re.escape(name), text)
    if not m:
        return None
    depth, i = 0, m.end() - 1
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return m.start(), i + 1
        i += 1
    raise Problem("unbalanced braces in the %s connection" % name)


def replace_sub(block, name, new):
    """Replace the sub-section "name { ... }" inside a connection block."""
    span = find_block(block, name)
    if span is None:
        raise Problem("the source connection has no %s section" % name)
    start = block.rfind("\n", 0, span[0]) + 1
    return block[:start] + new + block[span[1]:]


def read_auth(conf_text):
    m = re.search(r'(?m)^AUTH="([^"]*)"', conf_text)
    return m.group(1) if m else None


def cert_on(auth):
    return auth is None or auth == "" or "cert" in auth.split(",")  # brooog: empty AUTH = everything


def build_conn(main_text, host):
    for source in SOURCES:
        span = find_block(main_text, source)
        if span:
            block = main_text[span[0]:span[1]]
            block = re.sub(r"^([ \t]*)%s" % re.escape(source), r"\g<1>%s" % CONN_NAME, block, count=1)
            block = replace_sub(block, "local", LOCAL % host)
            block = replace_sub(block, "remote", REMOTE)
            return "# brooog-ikev2: certificate logins (brooog-ikev2 --add-cert), added by ikevpanel without a restart\n" \
                   "connections {\n%s\n}\n" % block
    raise Problem("no brooog-eap or brooog-psk connection found to copy the settings from")


def write_atomic(path, text, mode):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".%s." % path.name)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, str(path))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--swanctl-dir", default="/etc/swanctl")
    p.add_argument("--conf", default="/etc/brooog-ikev2.conf")
    p.add_argument("--no-load", action="store_true", help="do not run swanctl --load-conns (tests)")
    p.add_argument("--check", action="store_true", help="only say whether certificate logins are on")
    args = p.parse_args(argv)
    sw = Path(args.swanctl_dir)
    conf = Path(args.conf)
    try:
        conf_text = conf.read_text("utf-8")
    except OSError:
        print("brooog-cert: %s not found: brooog-ikev2 is not installed" % conf)
        return 1
    auth = read_auth(conf_text)
    main_conf = sw / "conf.d" / "brooog-ikev2.conf"
    try:
        main_text = main_conf.read_text("utf-8")
    except OSError:
        print("brooog-cert: %s not found" % main_conf)
        return 1
    already = cert_on(auth) and (find_block(main_text, CONN_NAME) or (sw / "conf.d" / "brooog-cert.conf").is_file())
    if args.check:
        print("brooog-cert: certificate logins are %s" % ("ON" if already else "OFF"))
        return 0 if already else 1
    if already:
        print("brooog-cert: certificate logins are already on")
        return 0
    devices = re.search(r'(?m)^DEVICES="([^"]*)"', conf_text)
    if devices and devices.group(1) and "android" not in devices.group(1).split(","):
        print("brooog-cert: this server is not set up for Android (DEVICES=%s); certificate logins are for Android only" % devices.group(1))
        return 1
    for needed in (sw / "x509ca" / "ca.crt", sw / "x509" / "server.crt"):
        if not needed.is_file():
            print("brooog-cert: %s is missing" % needed)
            return 1
    host = re.search(r'(?m)^HOST="([^"]*)"', conf_text)
    if not host or not host.group(1):
        print("brooog-cert: HOST is missing in %s" % conf)
        return 1
    try:
        new_conf = build_conn(main_text, host.group(1))
    except Problem as exc:
        print("brooog-cert: %s" % exc)
        return 1
    target = sw / "conf.d" / "brooog-cert.conf"
    write_atomic(target, new_conf, 0o600)
    if not args.no_load:
        r = subprocess.run(["swanctl", "--load-conns"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
        if r.returncode != 0:
            target.unlink()
            subprocess.run(["swanctl", "--load-conns"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            print("brooog-cert: swanctl --load-conns failed, the new file was removed again: %s"
                  % r.stdout.decode("utf-8", "replace").strip()[-300:])
            return 1
    have = [a for a in (auth or "").split(",") if a]
    new_auth = ",".join(have + ([] if "cert" in have else ["cert"]))
    write_atomic(conf, re.sub(r'(?m)^AUTH="[^"]*"', 'AUTH="%s"' % new_auth, conf_text, count=1) if auth is not None
                 else conf_text.rstrip("\n") + '\nAUTH="%s"\n' % new_auth, 0o600)
    print("brooog-cert: certificate logins are ON (connection %s loaded, AUTH=%s; strongSwan was not restarted)"
          % (CONN_NAME, new_auth))
    return 0


if __name__ == "__main__":
    sys.exit(main())
