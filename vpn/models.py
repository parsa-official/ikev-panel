import calendar
import math
import secrets
import string
from datetime import timedelta

from django.conf import settings as dj_settings
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

GB = 1024 ** 3

# Same rule as brooog-ikev2 (valid_name), except "." and ".." which would be path tricks in file names.
USERNAME_PATTERN = r"\A(?!\.{1,2}\Z)[A-Za-z0-9._@-]{1,64}\Z"
username_validator = RegexValidator(
    USERNAME_PATTERN,
    _("Only English letters, digits and . _ @ - (up to 64 characters)."),
)
password_chars_validator = RegexValidator(  # brooog's own limit, for logins that already exist on the server
    r'^[^"\\\r\n]{1,128}$',
    _("The password must not contain \" or \\."),
)
password_validator = RegexValidator(
    r"^[A-Za-z0-9]{6,64}$",
    _("Use only English letters and digits, 6 to 64 characters."),
)


def generate_password(length=16, numeric=False):
    """A random password from the operating system's secure generator: digits only when numeric, else letters and digits."""
    alphabet = string.digits if numeric else string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _unused in range(length))


TOKEN_ALPHABET = string.ascii_letters + string.digits  # base62
SHORT_TOKEN_LENGTH = 10  # 62**10 ≈ 8.4e17 ≈ 59.5 bits; guessing is also rate limited per address


def generate_token():
    """Unguessable id for the customer's status link: 10 base62 characters from the OS's secure generator.
    Links made before v2.1 have 43-character tokens; they keep working."""
    return "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(SHORT_TOKEN_LENGTH))


class LoginKind(models.TextChoices):
    EAP = "eap", _("Username and password")
    CERT = "cert", _("Certificate")


class ResetInterval(models.TextChoices):
    NONE = "none", _("Never")
    DAILY = "daily", _("Daily")
    WEEKLY = "weekly", _("Weekly")
    MONTHLY = "monthly", _("Monthly")


def add_months(dt, months):
    """dt plus whole calendar months, clamping the day (31 Jan + 1 month = 28/29 Feb)."""
    month_index = dt.month - 1 + months
    year = dt.year + month_index // 12
    month = month_index % 12 + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def next_reset_after(dt, interval):
    """The next scheduled reset after dt (None when there is no schedule)."""
    if interval == ResetInterval.DAILY:
        return dt + timedelta(days=1)
    if interval == ResetInterval.WEEKLY:
        return dt + timedelta(days=7)
    if interval == ResetInterval.MONTHLY:
        return add_months(dt, 1)
    return None


class VPNUser(models.Model):
    """One customer. Up to two logins with the SAME name: username + password (eap: iPhone, iPad, Mac,
    Windows, Android) and a certificate file NAME.p12 (cert: Android). Traffic, expiry and the device limit
    are shared by both."""

    class Status(models.TextChoices):
        ACTIVE = "active", _("Active")
        EXPIRED = "expired", _("Expired")
        QUOTA = "quota", _("Out of traffic")
        DISABLED = "disabled", _("Disabled")
        DELETING = "deleting", _("Deleting")

    username = models.CharField(_("Username"), max_length=64, unique=True, validators=[username_validator])
    note = models.CharField(_("Note"), max_length=200, blank=True)

    # --- which logins this customer has
    has_eap = models.BooleanField(_("Username and password"), default=True)
    has_cert = models.BooleanField(_("Android file"), default=False)

    # --- eap login
    password = models.CharField(_("Password"), max_length=128, blank=True, validators=[password_validator])
    eap_provisioned = models.BooleanField(default=False)  # the login exists on the server right now
    synced_password = models.CharField(max_length=128, blank=True)  # password strongSwan has

    # --- cert login
    p12_password = models.CharField(max_length=64, blank=True)  # password of the .p12 file; never log it
    cert_provisioned = models.BooleanField(default=False)  # the certificate exists (is not revoked) right now
    files_ready = models.BooleanField(default=False)  # the .p12 was copied to PANEL_DATA_DIR/certs
    cert_generation = models.PositiveIntegerField(default=0)  # +1 every time a certificate is issued
    # the cert_generation the passwordless copy (certs/NAME/NAME-nopw.p12, for the .sswan) was made from; 0 = none
    nopw_generation = models.PositiveIntegerField(default=0)
    android_file_changed = models.BooleanField(default=False)  # a NEW .p12 was issued and not yet delivered again

    # --- limits (shared by both logins)
    expires_at = models.DateTimeField(_("Expires"), null=True, blank=True)  # empty = never
    first_use_days = models.PositiveSmallIntegerField(null=True, blank=True)  # start the clock at the first connection
    traffic_limit = models.BigIntegerField(_("Traffic limit (bytes)"), null=True, blank=True)  # empty = unlimited
    used_bytes = models.BigIntegerField(_("Used (bytes)"), default=0)
    max_devices = models.PositiveSmallIntegerField(_("Max devices"), null=True, blank=True)  # empty = unlimited
    reset_interval = models.CharField(max_length=8, choices=ResetInterval.choices, default=ResetInterval.NONE)
    next_reset_at = models.DateTimeField(null=True, blank=True)

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True)

    # --- the customer's public status link /s/<token>/
    token = models.CharField(max_length=64, unique=True, default=generate_token)
    batch = models.CharField(max_length=16, blank=True, db_index=True)  # users made together by "bulk create"

    # Kept up to date by the worker.
    online = models.PositiveSmallIntegerField(default=0)  # connected devices
    last_seen = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True)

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
    def nopw_ready(self):
        """The passwordless copy for the strongSwan .sswan was made from the CURRENT certificate."""
        return (self.has_cert and self.cert_provisioned and self.files_ready and self.cert_generation > 0
                and self.nopw_generation == self.cert_generation)

    @property
    def waiting_first_use(self):
        return self.expires_at is None and self.first_use_days is not None

    @property
    def days_left(self):
        if self.expires_at is None:
            return None
        seconds = (self.expires_at - timezone.now()).total_seconds()
        return max(0, math.ceil(seconds / 86400))

    @property
    def time_percent(self):
        """How much of the customer's period has passed (for the thin bar next to the expiry); None without an expiry."""
        if self.expires_at is None or self.created_at is None:
            return None
        total = (self.expires_at - self.created_at).total_seconds()
        if total <= 0:
            return 100
        return max(0, min(100, round((timezone.now() - self.created_at).total_seconds() * 100 / total)))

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
    def never_connected(self):
        return self.last_seen is None

    @property
    def provisioned(self):
        return self.eap_provisioned or self.cert_provisioned

    @property
    def login_kinds(self):
        return [k for k, on in (("eap", self.has_eap), ("cert", self.has_cert)) if on]

    @property
    def in_sync(self):
        """True when strongSwan matches what the panel wants."""
        if self.status == self.Status.ACTIVE:
            ok = True
            if self.has_eap:
                ok = ok and self.eap_provisioned and self.synced_password == self.password
            if self.has_cert:
                ok = ok and self.cert_provisioned and self.files_ready
            # a login type that was switched off must be gone from the server too
            return ok and (self.has_eap or not self.eap_provisioned) and (self.has_cert or not self.cert_provisioned)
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
        obj, _unused = cls.objects.get_or_create(pk=1)
        return obj


class PSKState(models.Model):
    """The one pre-shared key everybody shares. The worker keeps `key` up to date; the web app only sets the flag."""

    key = models.CharField(max_length=128, blank=True)
    changed_at = models.DateTimeField(null=True, blank=True)
    regenerate_requested = models.BooleanField(default=False)
    last_error = models.CharField(max_length=500, blank=True)

    @classmethod
    def get(cls):
        obj, _unused = cls.objects.get_or_create(pk=1)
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
    ike_limit_state = models.CharField(max_length=10, blank=True)  # "active" | "off" | "error" (set by the worker)
    ike_limit_error = models.CharField(max_length=300, blank=True)

    @classmethod
    def get(cls):
        obj, _unused = cls.objects.get_or_create(pk=1)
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
    def enable_command_cert(self):
        return self.enable_command("cert")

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

    kind = models.CharField(max_length=4, choices=LoginKind.choices)
    name = models.CharField(max_length=64)
    password = models.CharField(max_length=128, blank=True)  # eap: its password; cert: its p12 password
    seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("kind", "name")]
        ordering = ["kind", "name"]


class DisconnectRequest(models.Model):
    """Disconnect button on the live page. The worker cuts the connection on its next cycle."""

    ike_id = models.CharField(max_length=20)
    started = models.BigIntegerField(default=0)  # when that connection began (unix seconds), so a reused id is never cut by mistake
    created_at = models.DateTimeField(auto_now_add=True)


class UsageDaily(models.Model):
    """Traffic per local day. user = NULL is the whole VPN (also PSK and logins the panel does not manage)."""

    date = models.DateField(db_index=True)
    user = models.ForeignKey(VPNUser, null=True, on_delete=models.CASCADE, related_name="usage")
    bytes = models.BigIntegerField(default=0)

    class Meta:
        unique_together = [("date", "user")]


class PanelSettings(models.Model):
    """Admin preferences (single row): defaults for new users and display options."""

    class DefaultLogin(models.TextChoices):
        BOTH = "both", _("Both")
        EAP = "eap", _("iPhone and Windows (username and password)")
        CERT = "cert", _("Android (file)")

    default_days = models.PositiveSmallIntegerField(null=True, blank=True, default=30)
    default_gb = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    default_devices = models.PositiveSmallIntegerField(null=True, blank=True, default=1)
    default_login = models.CharField(max_length=4, choices=DefaultLogin.choices, default=DefaultLogin.BOTH)
    days_presets = models.CharField(max_length=60, default="7,30,60,90")
    gb_presets = models.CharField(max_length=60, default="10,30,50,100")
    time_zone = models.CharField(max_length=64, default="Asia/Tehran")
    jalali = models.BooleanField(default=True)
    public_url = models.CharField(max_length=200, blank=True)  # base of customer links; empty = the address the admin uses
    username_prefix = models.CharField(max_length=20, default="user")
    username_digits = models.PositiveSmallIntegerField(default=2)
    first_use_default = models.BooleanField(default=True)  # new users start counting days at their first connection
    numeric_passwords = models.BooleanField(default=True)
    password_length = models.PositiveSmallIntegerField(default=6)
    ike_limit_enabled = models.BooleanField(default=True)  # per-source-IP rate limit on new IKE connections (iptables raw)
    ike_limit_rate = models.PositiveSmallIntegerField(default=12)  # new connections per minute from one address
    ike_limit_burst = models.PositiveSmallIntegerField(default=24)
    # the short "copy message": which optional lines it has (Server / Username / Password are always there)
    # Since v2.2 the message has one "📲 Setup" link (/i/<token>) and these extra lines are off unless the admin wants them.
    message_android = models.BooleanField(default=False)  # Android: ca.pem link, or the .p12 link + file password
    message_iphone = models.BooleanField(default=False)  # one-tap iPhone profile link
    message_status = models.BooleanField(default=False)  # the customer's status page link
    message_guide = models.BooleanField(default=False)  # the public setup guide /g
    message_language = models.CharField(max_length=5, choices=[("fa", "فارسی"), ("en", "English"), ("panel", _("Same as the panel"))],
                                        default="fa")  # the language the delivery card's message starts in
    profile_password = models.BooleanField(default=True)  # put the password inside the iPhone profile
    # the setup page (/i/<token>): which method is shown first per platform, and the name the VPN gets on the device
    setup_ios = models.CharField(max_length=12, choices=[("brooog", _("IKEv2 app")), ("profile", _("Profile (one file)"))], default="brooog")
    setup_android = models.CharField(max_length=12, choices=[("strongswan", _("strongSwan app")), ("brooog", _("IKEv2 app"))],
                                     default="strongswan")
    brand_name = models.CharField(max_length=40, default="VPN")
    brand_with_username = models.BooleanField(default=True)  # "{brand} – {username}" instead of only "{brand}"

    @classmethod
    def get(cls):
        obj, _unused = cls.objects.get_or_create(pk=1)
        return obj

    @staticmethod
    def _numbers(text, cast):
        out = []
        for part in (text or "").split(","):
            part = part.strip()
            if part:
                try:
                    out.append(cast(part))
                except ValueError:
                    pass
        return out

    @property
    def day_chips(self):
        return self._numbers(self.days_presets, int)

    @property
    def gb_chips(self):
        return self._numbers(self.gb_presets, int)

    def display_name(self, username=""):
        """The name the VPN gets on the phone (iPhone profile, strongSwan profile)."""
        brand = (self.brand_name or "").strip() or "VPN"
        return "%s – %s" % (brand, username) if (self.brand_with_username and username) else brand


class PanelRequest(models.Model):
    """A change the web app cannot make itself (it needs root): the worker applies it and reports back."""

    class Kind(models.TextChoices):
        ACCESS = "access", _("Panel address and port")

    class State(models.TextChoices):
        PENDING = "pending", _("Pending")
        DONE = "done", _("Done")
        FAILED = "failed", _("Failed")

    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.ACCESS)
    port = models.PositiveIntegerField(null=True, blank=True)
    address = models.CharField(max_length=253, blank=True)
    state = models.CharField(max_length=8, choices=State.choices, default=State.PENDING)
    message = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    done_at = models.DateTimeField(null=True, blank=True)


class AdminProfile(models.Model):
    """Per-admin preferences: the interface language (also kept in a cookie for the login page)."""

    user = models.OneToOneField(dj_settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ikev_profile")
    language = models.CharField(max_length=5, blank=True)  # "en" | "fa"; empty = not chosen yet


class AppFile(models.Model):
    """An Android app file (APK) for direct download on the setup page: /apk/<app>.apk. The file is
    PANEL_DATA_DIR/apk/<app>.apk (uploaded in Settings → «Android app files» or by `manage.py import_assets`)."""

    class App(models.TextChoices):
        STRONGSWAN = "strongswan", "strongSwan"
        IKEV2 = "ikev2", _("IKEv2 app")

    app = models.CharField(max_length=20, choices=App.choices, unique=True)
    package = models.CharField(max_length=120)  # from the manifest, checked against the app's allowed packages
    version = models.CharField(max_length=40, blank=True)  # versionName from the manifest (the admin may edit it)
    version_code = models.PositiveBigIntegerField(null=True, blank=True)
    sha256 = models.CharField(max_length=64)
    size = models.PositiveBigIntegerField(default=0)
    uploaded_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return "%s %s" % (self.app, self.version)


class GuideImage(models.Model):
    """A picture of the setup page (/i/<token>, /g), shown next to one step of one method. The file is re-encoded and
    resized by the web app and lives in PANEL_DATA_DIR/guide/; the name is random, so it can be cached forever."""

    class Device(models.TextChoices):  # the "device" is the setup METHOD since v2.2 (the field name stays)
        IOS_APP = "ios-brooog", _("iPhone: IKEv2 app")
        IOS_PROFILE = "ios-profile", _("iPhone: profile (one file)")
        ANDROID_STRONGSWAN = "android-strongswan", _("Android: strongSwan app")
        ANDROID_APP = "android-brooog", _("Android: IKEv2 app")
        WINDOWS = "windows", _("Windows")
        # pictures of the v2.1 guide: shown nowhere until the admin moves them to a step
        IPHONE_APP = "iphone_app", _("Old guide: iPhone, app")
        IPHONE_BUILTIN = "iphone_builtin", _("Old guide: iPhone, built-in VPN")
        ANDROID = "android", _("Old guide: Android")

    device = models.CharField(max_length=20, choices=Device.choices, db_index=True)
    step = models.CharField(max_length=20, blank=True, default="")  # key of the step (vpn/setup.py); "" for Windows / old pictures
    position = models.PositiveIntegerField(default=0)
    file = models.CharField(max_length=64, unique=True)  # e.g. 3f9a...e1.jpg inside PANEL_DATA_DIR/guide
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    caption_en = models.CharField(max_length=200, blank=True)
    caption_fa = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["device", "step", "position", "id"]
