"""A passwordless copy of a customer's certificate, for the strongSwan app's one-file import (.sswan).

brooog makes NAME.p12 with a password (NAME.pass). Inside a .sswan the strongSwan app hands the .p12 to Android's
certificate installer, which asks for that password when it is not empty. So the worker (root) re-exports the
client certificate + key only (no CA chain: the .sswan carries the CA itself) with an EMPTY password, using the
algorithms every Android version reads (PBE-SHA1-3DES, SHA-1 MAC).

Root only: it reads brooog's password file and, for a moment, the unencrypted key. Everything happens in a private
temp folder (mode 700) and the key file is deleted as soon as the new file is written.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

OPENSSL = "openssl"
TIMEOUT = 30
_PASS_ENV = "IKEVPANEL_P12_PASS"
_legacy_cache = {}


class ConvertError(Exception):
    """The passwordless copy could not be made (message never contains a password)."""


def _run(args, env=None):
    try:
        proc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=TIMEOUT, check=False, env=env)
    except FileNotFoundError:
        raise ConvertError("openssl not found")
    except subprocess.TimeoutExpired:
        raise ConvertError("openssl timed out")
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ConvertError("openssl %s failed: %s" % (args[1], (err[0] if err else "exit %s" % proc.returncode)[:200]))
    return proc


def has_legacy(openssl=OPENSSL):
    """OpenSSL 3 needs -legacy to read and write the old PKCS#12 algorithms; 1.1 has no such option (and needs none)."""
    if openssl not in _legacy_cache:
        try:
            proc = subprocess.run([openssl, "pkcs12", "-help"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=TIMEOUT, check=False)
            _legacy_cache[openssl] = b"-legacy" in proc.stdout
        except (OSError, subprocess.TimeoutExpired):
            _legacy_cache[openssl] = False
    return _legacy_cache[openssl]


def _convert(p12, passin, env, name, tmp, legacy, openssl):
    flag = ["-legacy"] if legacy else []
    key, cert, out = tmp / "key.pem", tmp / "cert.pem", tmp / "out.p12"
    try:
        _run([openssl, "pkcs12", *flag, "-in", str(p12), *passin, "-nocerts", "-nodes", "-out", str(key)], env)
        _run([openssl, "pkcs12", *flag, "-in", str(p12), *passin, "-clcerts", "-nokeys", "-out", str(cert)], env)
        _run([openssl, "pkcs12", "-export", *flag, "-inkey", str(key), "-in", str(cert), "-name", name,
              "-keypbe", "PBE-SHA1-3DES", "-certpbe", "PBE-SHA1-3DES", "-macalg", "sha1", "-passout", "pass:",
              "-out", str(out)])
    finally:
        key.unlink(missing_ok=True)  # the unencrypted key never outlives this function
        cert.unlink(missing_ok=True)
    _run([openssl, "pkcs12", *flag, "-in", str(out), "-passin", "pass:", "-noout"])  # opens with an empty password
    return out.read_bytes()


def passwordless_p12(p12, pass_file, name, password=None, openssl=OPENSSL):
    """Bytes of a passwordless .p12 with only the client certificate and key of `p12`.

    The password is read by openssl itself from `pass_file` (brooog's NAME.pass), or, when that file is missing,
    from `password` through the environment: it is never on a command line or in an error message.
    """
    p12 = Path(p12)
    if not p12.is_file():
        raise ConvertError("%s not found" % p12.name)
    env = None
    if pass_file and Path(pass_file).is_file():
        passin = ["-passin", "file:%s" % pass_file]
    elif password:
        passin = ["-passin", "env:%s" % _PASS_ENV]
        env = dict(os.environ, **{_PASS_ENV: password})
    else:
        raise ConvertError("the password file of %s is missing" % p12.name)
    old_umask = os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix="ikevpanel-p12-") as tmp:
            tmp = Path(tmp)
            os.chmod(str(tmp), 0o700)
            attempts = [True, False] if has_legacy(openssl) else [False]
            error = None
            for legacy in attempts:  # -legacy first; a build without the legacy provider gets a second try without it
                try:
                    return _convert(p12, passin, env, name, tmp, legacy, openssl)
                except ConvertError as exc:
                    error = exc
            raise error
    finally:
        os.umask(old_umask)
