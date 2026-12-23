import re
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy

from . import hostctl, naming, passwords, prefs, sysstat
from .models import (
    GB, USERNAME_PATTERN, PanelSettings, ResetInterval, VPNUser, next_reset_after, username_validator,
)

LOGIN_CHOICES = [
    ("both", gettext_lazy("Both")),
    ("eap", gettext_lazy("iPhone & Windows (username and password)")),
    ("cert", gettext_lazy("Android (file)")),
]


def logins_from_choice(choice):
    """('both'|'eap'|'cert') -> (has_eap, has_cert)"""
    return choice in ("both", "eap"), choice in ("both", "cert")


def choice_from_user(user):
    if user.has_eap and user.has_cert:
        return "both"
    return "cert" if user.has_cert else "eap"


def _gb_to_bytes(value):
    return None if value in (None, "") else int(Decimal(value) * GB)


def default_login_for(settings_obj, methods):
    wanted = settings_obj.default_login
    eap_ok, cert_ok = "eap" in methods, "cert" in methods
    if wanted == "both" and not (eap_ok and cert_ok):
        return "eap" if eap_ok else "cert"
    if wanted == "cert" and not cert_ok:
        return "eap"
    if wanted == "eap" and not eap_ok:
        return "cert"
    return wanted


def _taken_message(name_prefix_hint, prefix, digits):
    """'That name is taken. Next free name: user07'"""
    return _("This username is already taken. The next free name is %(name)s.") % {"name": naming.next_username(prefix, digits)}


class LimitsForm(forms.Form):
    """Days, traffic, devices, reset: shared by single create, edit and bulk create."""

    days = forms.IntegerField(
        label=gettext_lazy("Duration (days)"), required=False, min_value=1, max_value=3650,
        help_text=gettext_lazy("Empty = no expiry"),
        widget=forms.NumberInput(attrs={"dir": "ltr", "inputmode": "numeric"}),
    )
    first_use = forms.BooleanField(
        label=gettext_lazy("Start on first connection"), required=False,
        help_text=gettext_lazy("The days are counted from the first time the customer connects, not from today."),
    )
    traffic_gb = forms.DecimalField(
        label=gettext_lazy("Traffic (GB)"), required=False, min_value=Decimal("0.1"), max_value=Decimal("100000"), decimal_places=2,
        help_text=gettext_lazy("Empty = unlimited"),
        widget=forms.NumberInput(attrs={"dir": "ltr", "step": "0.5", "inputmode": "decimal"}),
    )
    max_devices = forms.IntegerField(
        label=gettext_lazy("Max simultaneous devices"), required=False, min_value=1, max_value=100,
        help_text=gettext_lazy("Empty = unlimited. If more connect, the newest ones are disconnected."),
        widget=forms.NumberInput(attrs={"dir": "ltr", "inputmode": "numeric"}),
    )
    reset_interval = forms.ChoiceField(
        label=gettext_lazy("Traffic reset"), choices=ResetInterval.choices, initial=ResetInterval.NONE, required=False,
        help_text=gettext_lazy("Usage is zeroed on this schedule, and a customer who ran out of traffic is active again."),
    )
    note = forms.CharField(label=gettext_lazy("Note"), required=False, max_length=200)

    def apply_limits(self, user, creating):
        """Copy days/first-use/traffic/devices/reset/note from the form onto a VPNUser (not saved).

        "Start on first connection" only means something together with a number of days; without days the customer
        simply has no expiry."""
        d = self.cleaned_data
        now = timezone.now()
        user.note = d.get("note", "")
        user.max_devices = d.get("max_devices")
        user.traffic_limit = _gb_to_bytes(d.get("traffic_gb"))
        days = d.get("days")
        if d.get("first_use") and days:
            keep = (not creating) and user.waiting_first_use and user.first_use_days == days
            if not keep:
                user.first_use_days = days
                user.expires_at = None
        else:
            user.first_use_days = None
            if creating:
                user.expires_at = None if days is None else now + timedelta(days=days)
            elif days != self.initial_days_left(user):  # only move the date when the number was actually changed
                user.expires_at = None if days is None else now + timedelta(days=days)
        interval = d.get("reset_interval") or ResetInterval.NONE
        if interval != user.reset_interval or (interval != ResetInterval.NONE and user.next_reset_at is None):
            user.next_reset_at = next_reset_after(now, interval)
        user.reset_interval = interval

    @staticmethod
    def initial_days_left(user):
        return user.days_left


def _fill_defaults(initial, defaults, methods):
    initial.setdefault("login_type", default_login_for(defaults, methods))
    initial.setdefault("days", defaults.default_days)
    initial.setdefault("traffic_gb", defaults.default_gb)
    initial.setdefault("max_devices", defaults.default_devices)
    initial.setdefault("first_use", defaults.first_use_default)
    return initial


def _check_login_type(choice, methods, current=None):
    """A login type needs its sign-in method turned on at the server (a login the user already has may stay)."""
    eap, cert = logins_from_choice(choice)
    if eap and "eap" not in methods and not (current and current.has_eap):
        raise forms.ValidationError(_("Username and password login is not turned on on the server."))
    if cert and "cert" not in methods and not (current and current.has_cert):
        raise forms.ValidationError(_("File (certificate) login is not turned on on the server."))
    return choice


class UserCreateForm(LimitsForm):
    username = forms.CharField(
        label=gettext_lazy("Username"), max_length=64, validators=[username_validator],
        widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "off", "spellcheck": "false", "autofocus": True}),
    )
    password = forms.CharField(
        label=gettext_lazy("Password"), required=False, max_length=64,
        help_text=gettext_lazy("Empty = a random password is generated."),
        widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "off", "spellcheck": "false"}),
    )
    login_type = forms.ChoiceField(label=gettext_lazy("Login type"), choices=LOGIN_CHOICES, widget=forms.RadioSelect)
    field_order = ["username", "password", "login_type", "days", "first_use", "traffic_gb", "max_devices", "reset_interval", "note"]

    def __init__(self, *args, methods=("eap", "cert"), defaults=None, **kwargs):
        """methods: the sign-in methods turned on at the server; only logins that use them can be chosen."""
        self.methods = set(methods)
        self.ps = defaults or PanelSettings()
        initial = _fill_defaults(kwargs.pop("initial", {}) or {}, self.ps, self.methods)
        if self.ps.pk:
            initial.setdefault("username", naming.next_username(self.ps.username_prefix, self.ps.username_digits))
        super().__init__(*args, initial=initial, **kwargs)
        self.fields["password"].widget.attrs["placeholder"] = _("automatic")
        self.fields["password"].help_text = self._password_help()

    def _password_help(self):
        if self.ps.numeric_passwords:
            return _("Empty = a random %(n)d-digit password. Typed passwords: digits only, at least 6.") % {"n": self.ps.password_length}
        return _("Empty = a random %(n)d-character password. Typed passwords: letters and digits, at least 6.") % {"n": self.ps.password_length}

    def clean_password(self):
        value = self.cleaned_data.get("password", "")
        return passwords.validate(value, self.ps) if value else ""

    def clean_login_type(self):
        return _check_login_type(self.cleaned_data["login_type"], self.methods)

    def clean(self):
        data = super().clean()
        eap, cert = logins_from_choice(data.get("login_type"))
        if not eap:
            data["password"] = ""  # no password login: whatever was typed is ignored
            self.errors.pop("password", None)
        name = data.get("username")
        if name and "username" not in self.errors:
            if cert and name.lower() == "ca":
                self.add_error("username", _("This name is reserved for the server's own certificate. Pick another."))
            elif naming.taken(name, eap, cert):
                # taken in the meantime (another tab) or by a login that exists only on the server
                self.add_error("username", _taken_message(name, self.ps.username_prefix, self.ps.username_digits))
        return data

    def save(self, batch=""):
        d = self.cleaned_data
        has_eap, has_cert = logins_from_choice(d["login_type"])
        user = VPNUser(
            username=d["username"], has_eap=has_eap, has_cert=has_cert,
            password=(d["password"] or passwords.generate(self.ps)) if has_eap else "", batch=batch,
        )
        self.apply_limits(user, creating=True)
        user.status = user.status_after_change()
        user.save()
        return user


class UserEditForm(LimitsForm):
    password = forms.CharField(
        label=gettext_lazy("Password"), required=False, max_length=128,
        widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "off", "spellcheck": "false"}),
        help_text=gettext_lazy("If you change it, connected devices are disconnected and must reconnect with the new password."),
    )
    login_type = forms.ChoiceField(
        label=gettext_lazy("Login type"), choices=LOGIN_CHOICES, widget=forms.RadioSelect,
        help_text=gettext_lazy("Adding or removing a login: a removed login is deleted from the server (its certificate is revoked)."),
    )
    enabled = forms.BooleanField(label=gettext_lazy("Enabled"), required=False)
    reset_usage = forms.BooleanField(label=gettext_lazy("Start usage from zero"), required=False)
    field_order = ["login_type", "password", "days", "first_use", "traffic_gb", "max_devices", "reset_interval", "note", "enabled", "reset_usage"]

    def __init__(self, *args, user, methods=("eap", "cert"), **kwargs):
        self.user = user
        self.methods = set(methods)
        self.ps = prefs.panel_settings()
        initial = {
            "login_type": choice_from_user(user),
            "password": user.password,
            "days": user.first_use_days if user.waiting_first_use else user.days_left,
            "first_use": user.waiting_first_use,
            "traffic_gb": None if user.traffic_limit is None else round(Decimal(user.traffic_limit) / GB, 2),
            "max_devices": user.max_devices,
            "reset_interval": user.reset_interval,
            "note": user.note,
            "enabled": user.status != VPNUser.Status.DISABLED,
        }
        super().__init__(*args, initial=initial, **kwargs)
        self.fields["days"].label = _("Days left from today")
        self.fields["days"].help_text = _("Increase the number to renew. Empty = no expiry.")

    def clean_password(self):
        value = self.cleaned_data.get("password", "")
        if not value or value == self.user.password:
            return value  # an existing password is never forced to follow today's rules
        return passwords.validate(value, self.ps)

    def clean_login_type(self):
        return _check_login_type(self.cleaned_data["login_type"], self.methods, self.user)

    def clean(self):
        data = super().clean()
        eap, _unused = logins_from_choice(data.get("login_type"))
        if not eap:
            self.errors.pop("password", None)
        return data

    def save(self):
        d = self.cleaned_data
        u = self.user
        has_eap, has_cert = logins_from_choice(d["login_type"])
        u.has_eap, u.has_cert = has_eap, has_cert
        if has_eap:
            u.password = d["password"] or u.password or passwords.generate(self.ps)
        self.apply_limits(u, creating=False)
        fields = ["has_eap", "has_cert", "password", "note", "expires_at", "first_use_days", "traffic_limit", "max_devices",
                  "reset_interval", "next_reset_at", "status", "updated_at"]
        if d["reset_usage"]:
            u.used_bytes = 0
            fields.append("used_bytes")
        else:
            u.refresh_from_db(fields=["used_bytes"])  # the worker may have added traffic meanwhile
        u.status = u.status_after_change(enabled=d["enabled"])
        u.save(update_fields=fields)
        return u


class BulkCreateForm(LimitsForm):
    prefix = forms.CharField(label=gettext_lazy("Name prefix"), max_length=50, required=False,
                             widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "off"}))
    count = forms.IntegerField(label=gettext_lazy("How many"), min_value=1, max_value=200, initial=10,
                               widget=forms.NumberInput(attrs={"dir": "ltr", "inputmode": "numeric"}))
    start = forms.IntegerField(label=gettext_lazy("Start number"), min_value=0, max_value=999999,
                               widget=forms.NumberInput(attrs={"dir": "ltr", "inputmode": "numeric"}))
    padding = forms.IntegerField(label=gettext_lazy("Digits (padded with zeros)"), min_value=0, max_value=8,
                                 widget=forms.NumberInput(attrs={"dir": "ltr", "inputmode": "numeric"}))
    login_type = forms.ChoiceField(label=gettext_lazy("Login type"), choices=LOGIN_CHOICES, widget=forms.RadioSelect)
    field_order = ["prefix", "count", "start", "padding", "login_type", "days", "first_use", "traffic_gb", "max_devices", "reset_interval", "note"]

    def __init__(self, *args, methods=("eap", "cert"), defaults=None, **kwargs):
        self.methods = set(methods)
        self.ps = defaults or PanelSettings()
        initial = _fill_defaults(kwargs.pop("initial", {}) or {}, self.ps, self.methods)
        initial.setdefault("prefix", self.ps.username_prefix)
        initial.setdefault("padding", self.ps.username_digits)
        initial.setdefault("start", naming.next_number(self.ps.username_prefix) if self.ps.pk else 1)
        super().__init__(*args, initial=initial, **kwargs)

    def clean_prefix(self):
        prefix = self.cleaned_data["prefix"]
        if not re.match(r"^[A-Za-z0-9._@-]*$", prefix):
            raise forms.ValidationError(_("The prefix may only contain English letters, digits and . _ @ -"))
        return prefix

    def clean_login_type(self):
        return _check_login_type(self.cleaned_data["login_type"], self.methods)

    def names(self):
        d = self.cleaned_data
        return [naming.format_name(d["prefix"], d["start"] + i, d["padding"]) for i in range(d["count"])]

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        names = self.names()
        eap, cert = logins_from_choice(data["login_type"])
        pattern = re.compile(USERNAME_PATTERN)
        bad = [n for n in names if not pattern.match(n)]
        if bad:
            self.add_error("prefix", _("The name %(name)s is not valid (up to 64 characters: English letters, digits and . _ @ -).") % {"name": bad[0]})
        elif cert and any(n.lower() == "ca" for n in names):
            self.add_error("prefix", _("The name \"ca\" is reserved for the server's own certificate."))
        else:
            clashes = [n for n in names if naming.taken(n, eap, cert)]
            if clashes:
                self.add_error("prefix", _("These names are already taken: %(names)s. The next free name is %(next)s.") % {
                    "names": ", ".join(sorted(clashes)[:5]), "next": naming.next_username(data["prefix"], data["padding"])})
        return data

    def save(self, batch):
        d = self.cleaned_data
        has_eap, has_cert = logins_from_choice(d["login_type"])
        users = []
        for name in self.names():
            user = VPNUser(username=name, has_eap=has_eap, has_cert=has_cert,
                           password=passwords.generate(self.ps) if has_eap else "", batch=batch)
            self.apply_limits(user, creating=True)
            user.status = user.status_after_change()
            users.append(user)
        VPNUser.objects.bulk_create(users)  # tokens are generated per object by the field default
        return list(VPNUser.objects.filter(batch=batch).order_by("id"))


# ---------------------------------------------------------------- settings page
class AdminAccountForm(forms.Form):
    current_password = forms.CharField(label=gettext_lazy("Current password"), widget=forms.PasswordInput(attrs={"dir": "ltr", "autocomplete": "current-password"}))
    username = forms.CharField(label=gettext_lazy("Admin username"), max_length=150, widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "username"}))
    new_password = forms.CharField(label=gettext_lazy("New password"), required=False, widget=forms.PasswordInput(attrs={"dir": "ltr", "autocomplete": "new-password"}),
                                   help_text=gettext_lazy("Empty = keep the current password. At least 10 characters."))
    new_password2 = forms.CharField(label=gettext_lazy("Repeat the new password"), required=False, widget=forms.PasswordInput(attrs={"dir": "ltr", "autocomplete": "new-password"}))

    def __init__(self, *args, admin, **kwargs):
        self.admin = admin
        kwargs.setdefault("initial", {"username": admin.get_username()})
        super().__init__(*args, **kwargs)

    def clean_current_password(self):
        if not self.admin.check_password(self.cleaned_data["current_password"]):
            raise forms.ValidationError(_("The current password is wrong."))
        return self.cleaned_data["current_password"]

    def clean_username(self):
        name = self.cleaned_data["username"].strip()
        other = get_user_model().objects.filter(username__iexact=name).exclude(pk=self.admin.pk)
        if other.exists():
            raise forms.ValidationError(_("Another admin already uses this username."))
        return name

    def clean(self):
        data = super().clean()
        p1, p2 = data.get("new_password"), data.get("new_password2")
        if p1 or p2:
            if p1 != p2:
                self.add_error("new_password2", _("The two passwords do not match."))
            else:
                try:
                    validate_password(p1, self.admin)
                except forms.ValidationError as exc:
                    self.add_error("new_password", exc)
        return data

    def save(self):
        d = self.cleaned_data
        self.admin.username = d["username"]
        if d.get("new_password"):
            self.admin.set_password(d["new_password"])
        self.admin.save()
        return self.admin


class AccessForm(forms.Form):
    """Port and address of the panel itself. The worker (root) applies it; see PanelRequest."""

    # no min/max here: validate_port gives the translated message for every case (reserved, out of range, in use)
    port = forms.IntegerField(label=gettext_lazy("Panel port"), widget=forms.NumberInput(attrs={"dir": "ltr", "inputmode": "numeric"}))
    address = forms.CharField(label=gettext_lazy("Panel address or domain"), required=False, max_length=253,
                              widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "off", "spellcheck": "false"}),
                              help_text=gettext_lazy("Without http and without a port. Empty = keep the current address."))

    def __init__(self, *args, current_port, **kwargs):
        self.current_port = current_port
        super().__init__(*args, **kwargs)

    def clean_port(self):
        port = self.cleaned_data["port"]
        try:
            hostctl.validate_port(port, self.current_port, sysstat.listening_ports())
        except hostctl.AccessError as exc:
            raise forms.ValidationError(self._message(str(exc), port))
        return port

    @staticmethod
    def _message(message, port):
        if "reserved" in message:
            return _("Port %(port)d is reserved for the web server, other projects on this server or the VPN itself.") % {"port": port}
        if "already used" in message:
            return _("Port %(port)d is already used by another program on this server.") % {"port": port}
        return _("The port must be a number from 1024 to 65535.")

    def clean_address(self):
        address = self.cleaned_data["address"].strip().lower()
        try:
            hostctl.validate_address(address)
        except hostctl.AccessError:
            raise forms.ValidationError(_("A domain or an IP address only, without http:// and without a port."))
        return address


def _clean_numbers(value):
    parts = [p.strip() for p in value.split(",") if p.strip()]
    if len(parts) > 8 or not all(re.fullmatch(r"\d{1,5}", p) for p in parts):
        raise forms.ValidationError(_("Numbers only, separated by commas (at most 8)."))
    return ",".join(parts)


class DefaultsForm(forms.ModelForm):
    default_login = forms.ChoiceField(label=gettext_lazy("Default login type"), choices=LOGIN_CHOICES)
    first_use_default = forms.BooleanField(label=gettext_lazy("New users start on first connection"), required=False,
                                           help_text=gettext_lazy("Pre-checks \"Start on first connection\" when creating users (it only applies when days are set)."))
    numeric_passwords = forms.BooleanField(label=gettext_lazy("Numeric passwords only"), required=False,
                                           help_text=gettext_lazy("Generated passwords are digits only, and typed ones must be digits too."))

    class Meta:
        model = PanelSettings
        fields = ["default_login", "default_days", "default_gb", "default_devices", "days_presets", "gb_presets",
                  "username_prefix", "username_digits", "first_use_default", "numeric_passwords", "password_length"]
        labels = {
            "default_days": gettext_lazy("Default duration (days)"), "default_gb": gettext_lazy("Default traffic (GB)"),
            "default_devices": gettext_lazy("Default max devices"),
            "days_presets": gettext_lazy("Quick day buttons"), "gb_presets": gettext_lazy("Quick traffic buttons (GB)"),
            "username_prefix": gettext_lazy("Username prefix"), "username_digits": gettext_lazy("Number of digits"),
            "password_length": gettext_lazy("Generated password length"),
        }
        help_texts = {
            "days_presets": gettext_lazy("Separated by commas, e.g. 7,30,60,90"), "gb_presets": gettext_lazy("e.g. 10,30,50,100"),
            "username_prefix": gettext_lazy("New usernames are suggested as prefix + number: user01, user02, ..."),
            "username_digits": gettext_lazy("1 to 8. The number grows past this (user99 is followed by user100)."),
            "password_length": gettext_lazy("6 to 12. 8 or more digits are recommended."),
        }
        widgets = {
            "default_days": forms.NumberInput(attrs={"dir": "ltr"}), "default_gb": forms.NumberInput(attrs={"dir": "ltr", "step": "0.5"}),
            "default_devices": forms.NumberInput(attrs={"dir": "ltr"}),
            "days_presets": forms.TextInput(attrs={"dir": "ltr"}), "gb_presets": forms.TextInput(attrs={"dir": "ltr"}),
            "username_prefix": forms.TextInput(attrs={"dir": "ltr", "autocomplete": "off"}),
            "username_digits": forms.NumberInput(attrs={"dir": "ltr", "min": 1, "max": 8}),
            "password_length": forms.NumberInput(attrs={"dir": "ltr", "min": 6, "max": 12}),
        }

    def clean_days_presets(self):
        return _clean_numbers(self.cleaned_data["days_presets"])

    def clean_gb_presets(self):
        return _clean_numbers(self.cleaned_data["gb_presets"])

    def clean_username_prefix(self):
        prefix = self.cleaned_data["username_prefix"].strip()
        if not re.fullmatch(r"[A-Za-z0-9._@-]{1,20}", prefix):
            raise forms.ValidationError(_("1 to 20 characters: English letters, digits and . _ @ -"))
        return prefix

    def clean_username_digits(self):
        digits = self.cleaned_data["username_digits"]
        if not 1 <= digits <= 8:
            raise forms.ValidationError(_("Choose a number from 1 to 8."))
        return digits

    def clean_password_length(self):
        length = self.cleaned_data["password_length"]
        if not passwords.MIN_GENERATED <= length <= passwords.MAX_GENERATED:
            raise forms.ValidationError(_("Choose a number from %(min)d to %(max)d.") % {"min": passwords.MIN_GENERATED, "max": passwords.MAX_GENERATED})
        return length


class RateLimitForm(forms.ModelForm):
    ike_limit_enabled = forms.BooleanField(label=gettext_lazy("Limit new connections per source IP"), required=False,
                                           help_text=gettext_lazy("Slows down password guessing: an address that opens too many new connections is dropped for a while."))

    class Meta:
        model = PanelSettings
        fields = ["ike_limit_enabled", "ike_limit_rate", "ike_limit_burst"]
        labels = {"ike_limit_rate": gettext_lazy("New connections per minute"), "ike_limit_burst": gettext_lazy("Burst")}
        help_texts = {
            "ike_limit_rate": gettext_lazy("Per source address. Many customers can share one mobile-carrier address, so keep it generous."),
            "ike_limit_burst": gettext_lazy("How many connections are allowed at once before the rate applies."),
        }
        widgets = {"ike_limit_rate": forms.NumberInput(attrs={"dir": "ltr", "min": 1, "max": 600}),
                   "ike_limit_burst": forms.NumberInput(attrs={"dir": "ltr", "min": 1, "max": 1000})}

    def clean_ike_limit_rate(self):
        rate = self.cleaned_data["ike_limit_rate"]
        if not 1 <= rate <= 600:
            raise forms.ValidationError(_("Choose a number from 1 to 600."))
        return rate

    def clean_ike_limit_burst(self):
        burst = self.cleaned_data["ike_limit_burst"]
        if not 1 <= burst <= 1000:
            raise forms.ValidationError(_("Choose a number from 1 to 1000."))
        return burst


TIMEZONES = [
    "Asia/Tehran", "UTC", "Europe/Istanbul", "Asia/Dubai", "Europe/Berlin", "Europe/London", "America/New_York",
]


class MessageForm(forms.ModelForm):
    """Which optional lines the short "copy message" gets (Server / Username / Password are always in it)."""
    message_android = forms.BooleanField(label=gettext_lazy("Android certificate link"), required=False,
                                         help_text=gettext_lazy("The ca.pem link, or the .p12 link and file password for certificate users."))
    message_iphone = forms.BooleanField(label=gettext_lazy("iPhone one-tap install link"), required=False)
    message_status = forms.BooleanField(label=gettext_lazy("Status page link"), required=False)
    message_guide = forms.BooleanField(label=gettext_lazy("Setup guide link"), required=False)
    message_language = forms.ChoiceField(label=gettext_lazy("Default message language"),
                                         choices=[("fa", "فارسی"), ("en", "English"), ("panel", gettext_lazy("Same as the panel"))])
    profile_password = forms.BooleanField(label=gettext_lazy("Put the password inside the iPhone profile"), required=False,
                                          help_text=gettext_lazy("Off: the iPhone asks for the password once when the VPN is turned on."))

    class Meta:
        model = PanelSettings
        fields = ["message_android", "message_guide", "message_iphone", "message_status", "message_language", "profile_password"]


class SetupPageForm(forms.ModelForm):
    """Settings → «Setup page»: the method shown first per platform, and the VPN's name on the device."""
    setup_ios = forms.ChoiceField(label=gettext_lazy("iPhone: recommended method"),
                                  choices=[("brooog", gettext_lazy("IKEv2 app")), ("profile", gettext_lazy("Profile (one file)"))])
    setup_android = forms.ChoiceField(label=gettext_lazy("Android: recommended method"),
                                      choices=[("strongswan", gettext_lazy("strongSwan app")), ("brooog", gettext_lazy("IKEv2 app"))])
    brand_name = forms.CharField(label=gettext_lazy("Brand name"), max_length=40,
                                 help_text=gettext_lazy("The name of the VPN on the customer's phone (iPhone profile, strongSwan)."))
    brand_with_username = forms.BooleanField(label=gettext_lazy("Add the username to the name"), required=False)

    class Meta:
        model = PanelSettings
        fields = ["setup_ios", "setup_android", "brand_name", "brand_with_username"]

    def clean_brand_name(self):
        name = " ".join(self.cleaned_data["brand_name"].split())
        if not name:
            raise forms.ValidationError(gettext_lazy("Type a name."))
        if any(ch in name for ch in "<>\"\\"):
            raise forms.ValidationError(gettext_lazy("The name must not contain < > \" or \\."))
        return name


class DisplayForm(forms.ModelForm):
    time_zone = forms.CharField(label=gettext_lazy("Time zone"), max_length=64, widget=forms.TextInput(attrs={"dir": "ltr", "list": "tzlist"}))
    jalali = forms.BooleanField(label=gettext_lazy("Jalali dates (in Persian)"), required=False,
                                help_text=gettext_lazy("English always shows Gregorian dates."))
    public_url = forms.CharField(
        label=gettext_lazy("Base address of customer links"), required=False, max_length=200,
        widget=forms.TextInput(attrs={"dir": "ltr", "placeholder": "https://example.com:8090"}),
        help_text=gettext_lazy("Empty = the address you are using to open the panel now."),
    )

    class Meta:
        model = PanelSettings
        fields = ["time_zone", "jalali", "public_url"]

    def clean_time_zone(self):
        name = self.cleaned_data["time_zone"].strip()
        if not prefs.is_valid_timezone(name):
            raise forms.ValidationError(_("Unknown time zone (for example Asia/Tehran)."))
        return name

    def clean_public_url(self):
        url = self.cleaned_data["public_url"].strip().rstrip("/")
        if url and not re.match(r"^https?://[A-Za-z0-9.-]+(:\d{1,5})?$", url):
            raise forms.ValidationError(_("Write it like https://example.com:8090, without a path."))
        return url
