"""Settings for the IKEv2 panel.

Everything that differs between servers comes from environment variables
(on the server they live in /etc/ikevpanel.env, see deploy/install.sh).
"""
import os
import shlex
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=""):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


SECRET_KEY = env("DJANGO_SECRET_KEY") or "dev-only-insecure-key-change-me"
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = [h.strip() for h in env("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in env("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "vpn",
]

PANEL_VERSION = "2.2.0"

# The JSON API of the admin app (/api/): the same session login and CSRF protection as the pages, nothing else.
# No tokens: the browser never keeps a credential in localStorage.
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "UNAUTHENTICATED_USER": "django.contrib.auth.models.AnonymousUser",
    "EXCEPTION_HANDLER": "vpn.api.views.exception_handler",
    "URL_FORMAT_OVERRIDE": None,  # ?format= belongs to the message endpoint (telegram|plain|html), not to content negotiation
}

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "vpn.prefs.PanelSettingsMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "panel.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "vpn.context.panel_context",
            ],
        },
    },
]

WSGI_APPLICATION = "panel.wsgi.application"

DATA_DIR = Path(env("PANEL_DATA_DIR", str(BASE_DIR / "data")))
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "db.sqlite3",
        # The web app and the worker share this file; wait instead of failing on a lock.
        "OPTIONS": {"timeout": 20},
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

# English is the source language and the default. Persian is a full translation (locale/fa). The language is
# chosen per admin (stored in the database and in a cookie) by vpn.prefs.PanelSettingsMiddleware, never from
# the browser's Accept-Language header.
LANGUAGE_CODE = "en"
LANGUAGES = [("en", "English"), ("fa", "فارسی")]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = env("PANEL_TIME_ZONE", "Asia/Tehran")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


def _immutable_file(path, url):
    """Files whose name carries a content hash may be cached for a year: Django's own (name.abc123def456.css)
    and the admin app's Vite build (vpn/app/assets/name-AbC12_x-.js)."""
    import re

    return bool(re.search(r"\.[0-9a-f]{12}\.\w+$", url) or re.search(r"/vpn/app/assets/.+-[A-Za-z0-9_-]{8}\.\w+$", url))


WHITENOISE_IMMUTABLE_FILE_TEST = _immutable_file

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"

# Shared by the gunicorn workers: the login lockout and the customer-link rate limit must count across all of them.
# Keys are hashed into file names and only counters are stored (no addresses in the database).
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": env("PANEL_CACHE_DIR", str(DATA_DIR / "cache")),
        "OPTIONS": {"MAX_ENTRIES": 5000},
    }
}
# Login lockout per client address: this many failed logins within the window locks that address for LOCK seconds.
LOGIN_FAIL_LIMIT = int(env("PANEL_LOGIN_FAIL_LIMIT", "5"))
LOGIN_FAIL_WINDOW = int(env("PANEL_LOGIN_FAIL_WINDOW", "900"))
LOGIN_LOCK_SECONDS = int(env("PANEL_LOGIN_LOCK_SECONDS", "900"))

SESSION_COOKIE_AGE = 60 * 60 * 12
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = env_bool("PANEL_HTTPS", False)
CSRF_COOKIE_SECURE = env_bool("PANEL_HTTPS", False)
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

# ---------------------------------------------------------------- VPN side
# "brooog" talks to the real server; "fake" keeps everything in a JSON file
# so the panel can be tried on any computer.
VPN_BACKEND = env("VPN_BACKEND", "brooog")
VPN_FAKE_STATE = Path(env("VPN_FAKE_STATE", str(DATA_DIR / "fake_backend.json")))

# Commands the worker runs. {username} and {password} are filled in; no shell is used.
VPN_ADD_USER_CMD = shlex.split(env("VPN_ADD_USER_CMD", "brooog-ikev2 --add-user {username} {password}"))
VPN_DEL_USER_CMD = shlex.split(env("VPN_DEL_USER_CMD", "brooog-ikev2 --del-user {username}"))
VPN_ADD_CERT_CMD = shlex.split(env("VPN_ADD_CERT_CMD", "brooog-ikev2 --add-cert {username}"))
VPN_DEL_CERT_CMD = shlex.split(env("VPN_DEL_CERT_CMD", "brooog-ikev2 --del-cert {username}"))
VPN_PSK_NEW_CMD = shlex.split(env("VPN_PSK_NEW_CMD", "brooog-ikev2 --psk new"))
VPN_COMMAND_TIMEOUT = int(env("VPN_COMMAND_TIMEOUT", "90"))

# Where brooog-ikev2 keeps things (read by the root worker only).
VPN_CLIENT_DIR = Path(env("VPN_CLIENT_DIR", "/root/ikev2-client"))  # NAME.p12, ca.mobileconfig, ca.pem, ca.cer
VPN_CERT_CLIENTS_DIR = Path(env("VPN_CERT_CLIENTS_DIR", "/etc/brooog-ikev2/clients"))  # NAME.crt, NAME.pass (p12 password)
VPN_PSK_FILE = Path(env("VPN_PSK_FILE", "/etc/swanctl/conf.d/brooog-psk.conf"))  # secret = "..."
VPN_CONF_FILE = Path(env("VPN_CONF_FILE", "/etc/brooog-ikev2.conf"))  # AUTH="eap,psk,cert"

VPN_SERVICE_NAME = env("VPN_SERVICE_NAME", "strongswan")
VPN_SERVER_CERT = Path(env("VPN_SERVER_CERT", "/etc/swanctl/x509/server.crt"))
VPN_USERS_FILE = Path(env("VPN_USERS_FILE", "/etc/swanctl/conf.d/brooog-users.conf"))

# Files the worker copies for the web app to serve (group PANEL_GROUP, mode 640).
CERTS_DIR = DATA_DIR / "certs"  # <username>/<username>.p12
CLIENT_FILES_DIR = DATA_DIR / "client"  # ca.mobileconfig, ca.pem, ca.cer, windows-setup.ps1
GUIDE_DIR = DATA_DIR / "guide"  # pictures of the setup page (/i/<token>, /g), written by the web app
APK_DIR = DATA_DIR / "apk"  # strongswan.apk uploaded in Settings, written by the web app

# Panel self-management (the worker, running as root, edits these; the web app never does).
PANEL_ENV_FILE = Path(env(
    "PANEL_ENV_FILE",
    "/etc/ikevpanel.env" if VPN_BACKEND == "brooog" else str(DATA_DIR / "fake_panel.env"),
))
PANEL_FW_CMD = shlex.split(env("PANEL_FW_CMD", "/usr/local/sbin/ikevpanel-fw apply"))
PANEL_RESTART_CMD = shlex.split(env("PANEL_RESTART_CMD", "systemctl --no-block restart ikevpanel-web"))
# Ports the settings page refuses: web, other projects on this server, and the VPN itself.
PANEL_RESERVED_PORTS = {int(p) for p in env("PANEL_RESERVED_PORTS", "22,53,80,443,500,3000,4500").split(",") if p.strip()}

# TLS for the panel's own web server (see deploy/run-web.sh). Empty = plain HTTP (use an SSH tunnel then).
PANEL_TLS_CERT = env("PANEL_TLS_CERT")
PANEL_TLS_KEY = env("PANEL_TLS_KEY")

# Optional secret base path for the admin area, e.g. "manage-x7k2/". Customer links (/s/<token>/) stay at the root.
PANEL_ADMIN_PREFIX = env("PANEL_ADMIN_PREFIX", "").strip("/")

# Live connections (includes users' public IPs): rewritten every cycle, never a history. On the
# real server it lives in /run (memory), not on disk.
PANEL_LIVE_FILE = Path(env(
    "PANEL_LIVE_FILE",
    "/run/ikevpanel/live.json" if VPN_BACKEND == "brooog" else str(DATA_DIR / "live.json"),
))
PANEL_GROUP = env("PANEL_GROUP", "ikevpanel")
VPN_FAKE_CLIENT_DIR = Path(env("VPN_FAKE_CLIENT_DIR", str(DATA_DIR / "fake_client")))

# strongSwan's control socket (the same one swanctl uses).
VPN_VICI_SOCKET = env("VPN_VICI_SOCKET", "/var/run/charon.vici")

# Optional override. Empty = use HOST from /etc/brooog-ikev2.conf (read by the worker).
VPN_SERVER_ADDRESS = env("VPN_SERVER_ADDRESS", "")

# How often the worker runs, in seconds. Also used to decide whether it looks alive.
WORKER_INTERVAL = int(env("WORKER_INTERVAL", "30"))

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "loggers": {"vpn": {"handlers": ["console"], "level": env("PANEL_LOG_LEVEL", "INFO")}},
}
