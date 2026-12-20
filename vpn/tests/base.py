"""Shared set-up: FakeBackend, temp folders, a logged-in admin."""
import json
import shutil
import tempfile
from pathlib import Path

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from vpn import prefs
from vpn.backend import FakeBackend
from vpn.models import VPNUser
from vpn.worker import run_cycle

S = VPNUser.Status
HTMX = {"HTTP_HX_REQUEST": "true"}


class Base(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        o = override_settings(
            VPN_BACKEND="fake",
            VPN_FAKE_STATE=self.tmp / "fake.json",
            VPN_FAKE_CLIENT_DIR=self.tmp / "fake_client",
            CERTS_DIR=self.tmp / "certs",
            CLIENT_FILES_DIR=self.tmp / "client",
            PANEL_LIVE_FILE=self.tmp / "run" / "live.json",
            PANEL_ENV_FILE=self.tmp / "ikevpanel.env",
            VPN_SERVER_ADDRESS="",
            PANEL_GROUP="no-such-group-here",
            CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "tests"}},
            STORAGES={
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
            },
        )
        o.enable()
        self.addCleanup(o.disable)
        prefs.invalidate()
        cache.clear()
        self.addCleanup(prefs.invalidate)
        self.backend = FakeBackend()
        User.objects.create_user("admin", password="x" * 12)
        self.client.login(username="admin", password="x" * 12)

    # ------------------------------------------------------------ helpers
    def use_language(self, lang):
        """Switch the admin area to a language the way the EN / فا button does (cookie; the admin profile too)."""
        self.client.post(reverse("set_language"), {"language": lang, "next": "/"})

    def cycle(self, n=1):
        for _ in range(n):
            run_cycle(self.backend)

    def create(self, **data):
        base = {"login_type": "eap", "username": "ali", "password": "", "days": "", "traffic_gb": "", "max_devices": "",
                "reset_interval": "none", "note": ""}
        base.update(data)
        return self.client.post(reverse("user_create"), base)

    def make(self, username="ali", login="eap", **fields):
        """Create a customer straight in the database (no form)."""
        eap, cert = login in ("eap", "both"), login in ("cert", "both")
        fields.setdefault("password", "Abcdefgh1234" if eap else "")
        return VPNUser.objects.create(username=username, has_eap=eap, has_cert=cert, **fields)

    def get(self, username):
        return VPNUser.objects.get(username=username)

    def live(self):
        return json.loads((self.tmp / "run" / "live.json").read_text())

    def sessions(self):
        return self.backend._load()["sessions"]

    def server(self):
        return self.backend._load()
