#!/bin/sh
# Starts the panel's web server (gunicorn). Used by ikevpanel-web.service.
#
# Reads the settings the service gets from /etc/ikevpanel.env:
#   PANEL_BIND      address:port to listen on (default 127.0.0.1:8000)
#   PANEL_TLS_CERT  } both set = serve HTTPS with this certificate and key;
#   PANEL_TLS_KEY   } unset = plain HTTP (then keep PANEL_BIND on 127.0.0.1 and use an SSH tunnel)
set -eu

APP="$(cd "$(dirname "$0")/.." && pwd)"
BIND="${PANEL_BIND:-127.0.0.1:8000}"

# gthread: a slow phone downloading the 40 MB strongSwan APK (or an admin uploading it) keeps one thread busy, not a
# whole worker, and the worker keeps answering gunicorn's heartbeat, so --timeout does not kill a long transfer.
set -- panel.wsgi:application --bind "$BIND" --workers 2 --worker-class gthread --threads 8 --timeout 60 --access-logfile -

if [ -n "${PANEL_TLS_CERT:-}" ] || [ -n "${PANEL_TLS_KEY:-}" ]; then
    if [ -z "${PANEL_TLS_CERT:-}" ] || [ -z "${PANEL_TLS_KEY:-}" ]; then
        echo "ikevpanel: set both PANEL_TLS_CERT and PANEL_TLS_KEY, or neither" >&2
        exit 1
    fi
    for f in "$PANEL_TLS_CERT" "$PANEL_TLS_KEY"; do
        if [ ! -r "$f" ]; then
            echo "ikevpanel: cannot read $f (is the certificate synced? run: ikevpanel-cert)" >&2
            exit 1
        fi
    done
    set -- "$@" --certfile "$PANEL_TLS_CERT" --keyfile "$PANEL_TLS_KEY"
fi

cd "$APP"
exec "$APP/venv/bin/gunicorn" "$@"
