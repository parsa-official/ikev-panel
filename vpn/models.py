import math
import secrets
import string

from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone

GB = 1024 ** 3

# Same rule as brooog-ikev2 (valid_name), except "." and ".." which would be path tricks in file names.
USERNAME_PATTERN = r"\A(?!\.{1,2}\Z)[A-Za-z0-9._@-]{1,64}\Z"
username_validator = RegexValidator(
    USERNAME_PATTERN,
    "فقط حروف انگلیسی، عدد و . _ @ - (تا ۶۴ کاراکتر).",
)
password_chars_validator = RegexValidator(  # brooog's own limit, for logins that already exist on the server
    r'^[^"\\\r\n]{1,128}$',
    "رمز نباید \" یا \\ داشته باشه.",
)
password_validator = RegexValidator(
    r"^[A-Za-z0-9]{8,64}$",
    "رمز فقط حروف انگلیسی و عدد باشد، ۸ تا ۶۴ کاراکتر.",
)


def generate_password(length=16):
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


class VPNUser(models.Model):
    """One login on the IKEv2 server: username + password (EAP-MSCHAPv2) or one certificate (.p12)."""

    class AuthType(models.TextChoices):
        EAP = "eap", "نام کاربری و رمز"
        CERT = "cert", "گواهی"

    class Status(models.TextChoices):
        ACTIVE = "active", "فعال"
        EXPIRED = "expired", "منقضی"
        QUOTA = "quota", "حجم تمام"
        DISABLED = "disabled", "غیرفعال"
        DELETING = "deleting", "در حال حذف"

    username = models.CharField("نام کاربری", max_length=64, unique=True, validators=[username_validator])
    auth_type = models.CharField("روش ورود", max_length=4, choices=AuthType.choices, default=AuthType.EAP, db_index=True)
    password = models.CharField("رمز", max_length=128, blank=True, validators=[password_validator])  # eap only
    note = models.CharField("یادداشت", max_length=200, blank=True)

    max_devices = models.PositiveSmallIntegerField("حداکثر دستگاه", null=True, blank=True)  # empty = unlimited

    expires_at = models.DateTimeField("انقضا", null=True, blank=True)  # empty = never
    traffic_limit = models.BigIntegerField("سقف حجم (بایت)", null=True, blank=True)  # empty = unlimited
    used_bytes = models.BigIntegerField("مصرف (بایت)", default=0)

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True)

    # Kept up to date by the worker.
    provisioned = models.BooleanField(default=False)  # exists in strongSwan right now
    synced_password = models.CharField(max_length=128, blank=True)  # password strongSwan has (eap)
    p12_password = models.CharField(max_length=64, blank=True)  # cert only: password of the .p12 file; never log it
    files_ready = models.BooleanField(default=False)  # cert only: device files copied to PANEL_DATA_DIR/certs
    online = models.PositiveSmallIntegerField(default=0)  # connected devices
    last_seen = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True)

    # Room for resellers later: a nullable owner field can be added without touching this logic.

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.username

    # ------------------------------------------------------------ helpers
    def is_expired(self, now=None):
        return self.expires_at is not None and self.expires_at <= (now or timezone.now())

    def is_over_quota(self):
        return self.traffic_limit is not None and self.used_bytes >= self.traffic_limit

    def status_after_change(self, enabled=True):
        """The status a user should have after you edit it."""
        if not enabled:
            return self.Status.DISABLED
        if self.is_expired():
            return self.Status.EXPIRED
        if self.is_over_quota():
            return self.Status.QUOTA
        return self.Status.ACTIVE

    @property
    def days_left(self):
        if self.expires_at is None:
            return None
        seconds = (self.expires_at - timezone.now()).total_seconds()
        return max(0, math.ceil(seconds / 86400))

    @property
    def remaining_bytes(self):
        if self.traffic_limit is None:
            return None
        return max(0, self.traffic_limit - self.used_bytes)

    @property
    def usage_percent(self):
        if not self.traffic_limit:
            return None
        return min(100, round(self.used_bytes * 100 / self.traffic_limit))

    @property
    def is_cert(self):
        return self.auth_type == self.AuthType.CERT

    @property
    def in_sync(self):
        """True when strongSwan matches what the panel wants."""
        if self.status == self.Status.ACTIVE:
            if self.is_cert:
                return self.provisioned and self.files_ready
            return self.provisioned and self.synced_password == self.password
        return not self.provisioned


class SessionCounter(models.Model):
    """Last byte count seen for one CHILD_SA, so the worker can add only the difference."""

    key = models.CharField(max_length=100, unique=True)
    username = models.CharField(max_length=200)
    bytes_total = models.BigIntegerField(default=0)
    seen_at = models.DateTimeField()


class WorkerState(models.Model):
    """Single row the worker updates each cycle, so the panel can show whether it is alive."""

    last_run = models.DateTimeField(null=True, blank=True)
    last_ok = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    unmanaged_online = models.PositiveIntegerField(default=0)  # e.g. PSK or the install-time vpnuser
    cycle_ms = models.PositiveIntegerField(default=0)

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class PSKState(models.Model):
    """The one pre-shared key everybody shares. The worker keeps `key` up to date; the web app only sets the flag."""

    key = models.CharField(max_length=128, blank=True)
    changed_at = models.DateTimeField(null=True, blank=True)
    regenerate_requested = models.BooleanField(default=False)
    last_error = models.CharField(max_length=500, blank=True)

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


ALL_METHODS = ("eap", "psk", "cert")


class ServerInfo(models.Model):
    """What the worker read from the VPN server this cycle (brooog config, strongSwan, certificate)."""

    host = models.CharField(max_length=253, blank=True)
    cert_type = models.CharField(max_length=20, blank=True)  # own-ca | letsencrypt
    auth = models.CharField(max_length=40, blank=True)  # enabled sign-in methods, e.g. "eap,psk"
    devices = models.CharField(max_length=60, blank=True)
    pool = models.CharField(max_length=60, blank=True)
    pool_size = models.PositiveIntegerField(default=0)
    strongswan_active = models.BooleanField(default=False)
    cert_expires_at = models.DateTimeField(null=True, blank=True)
    devices_online = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def known(self):
        return self.updated_at is not None

    @property
    def methods(self):
        """Enabled sign-in methods. Unknown (worker never ran) or empty means all, like brooog does."""
        found = {m for m in self.auth.split(",") if m in ALL_METHODS}
        return found if (self.known and found) else set(ALL_METHODS)

    def has(self, method):
        return method in self.methods

    # for templates (they cannot pass an argument)
    @property
    def eap_on(self):
        return self.has("eap")

    @property
    def psk_on(self):
        return self.has("psk")

    @property
    def cert_on(self):
        return self.has("cert")

    def enable_command(self, method):
        """brooog-ikev2 re-runs its install with the full list, so it must name every method that should stay on."""
        keep = [m for m in ALL_METHODS if m in self.methods or m == method]
        return "brooog-ikev2 --auth %s" % ",".join(keep)

    @property
    def own_ca(self):
        return self.cert_type == "own-ca"

    @property
    def address(self):
        from django.conf import settings

        return settings.VPN_SERVER_ADDRESS or self.host

    @property
    def cert_days_left(self):
        if not self.cert_expires_at:
            return None
        return (self.cert_expires_at - timezone.now()).days


class UnmanagedLogin(models.Model):
    """A login that exists on the server but not in the panel (made by hand or at install). Offered for import."""

    kind = models.CharField(max_length=4, choices=VPNUser.AuthType.choices)
    name = models.CharField(max_length=64)
    password = models.CharField(max_length=128, blank=True)  # eap: its password; cert: its p12 password
    seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("kind", "name")]
        ordering = ["kind", "name"]


class DisconnectRequest(models.Model):
    """«قطع» button on the live page. The worker cuts the connection on its next cycle."""

    ike_id = models.CharField(max_length=20)
    started = models.BigIntegerField(default=0)  # when that connection began (unix seconds), so a reused id is never cut by mistake
    created_at = models.DateTimeField(auto_now_add=True)
