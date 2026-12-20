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
"$PY" manage.py shell -c "
from django.contrib.auth.models import User
User.objects.filter(username='admin').exists() or User.objects.create_superuser('admin', 'admin@localhost', 'e2e-Admin-pass-1')
"
"$PY" manage.py run_worker --interval 3 >"$DATA/worker.log" 2>&1 &
WORKER=$!
trap 'kill $WORKER 2>/dev/null || true' EXIT INT TERM
"$PY" manage.py runserver "127.0.0.1:$PORT" --noreload
