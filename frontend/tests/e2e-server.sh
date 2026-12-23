#!/bin/sh
# Starts a throw-away panel for the smoke test: fake VPN backend, a temporary data folder, an admin, Django + the worker.
# Used by playwright.config.js (webServer). Needs the Python venv of the project (../venv).
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DATA="${E2E_DATA_DIR:-$(mktemp -d)}"
PORT="${E2E_PORT:-8799}"
export VPN_BACKEND=fake PANEL_DATA_DIR="$DATA" DJANGO_DEBUG=1 DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost VPN_SERVER_ADDRESS=vpn.example.test WORKER_INTERVAL=3
PY="$ROOT/venv/bin/python"
cd "$ROOT"
"$PY" manage.py migrate -v0
# small FAKE APKs (a real binary manifest, nothing else), imported the way the admin does it on the server
"$PY" -c "
import sys; from pathlib import Path; sys.path.insert(0, '.')
from vpn.tests.apkfixture import apk_bytes
d = Path('$DATA/assets/APK s'); d.mkdir(parents=True, exist_ok=True)
(d / 'strongSwan-2.7.0.apk').write_bytes(apk_bytes('org.strongswan.android', '2.7.0', 101, extra=b'x' * 900000))
(d / 'IKEv2-2.7.8.apk').write_bytes(apk_bytes('app.brooog.strongikev2', '2.7.8', 558, extra=b'x' * 2000000))
"
"$PY" manage.py import_assets "$DATA/assets" >/dev/null
"$PY" manage.py shell -c "
from django.contrib.auth.models import User
User.objects.filter(username='admin').exists() or User.objects.create_superuser('admin', 'admin@localhost', 'e2e-Admin-pass-1')
"
# users in every state for the users-list screenshot (the worker applies the limits and counts the fake session)
"$PY" manage.py shell -c "
from datetime import timedelta
from django.utils import timezone
from vpn.backend import FakeBackend
from vpn.models import VPNUser
S = VPNUser.Status
past = timezone.now() - timedelta(days=1)
rows = [('ul-online', dict(max_devices=2)), ('ul-offline', dict(max_devices=1)), ('ul-nolimit', dict()),
        ('ul-expired', dict(max_devices=1, expires_at=past)), ('ul-quota', dict(max_devices=3, traffic_limit=10**9, used_bytes=2 * 10**9)),
        ('ul-disabled', dict(max_devices=1, status=S.DISABLED))]
for name, extra in rows:
    VPNUser.objects.get_or_create(username=name, defaults=dict(has_eap=True, password='123456', **extra))
FakeBackend().connect('ul-online', 5 * 10**6)
FakeBackend().connect('ul-nolimit', 10**6)
"
"$PY" manage.py run_worker --interval 3 >"$DATA/worker.log" 2>&1 &
WORKER=$!
trap 'kill $WORKER 2>/dev/null || true' EXIT INT TERM
"$PY" manage.py runserver "127.0.0.1:$PORT" --noreload
