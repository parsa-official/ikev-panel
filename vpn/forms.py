from datetime import timedelta
from decimal import Decimal

from django import forms
from django.utils import timezone

from .models import GB, VPNUser, generate_password, password_chars_validator, password_validator, username_validator


def _gb_to_bytes(value):
    return None if value in (None, "") else int(Decimal(value) * GB)


def _passes(validator, value):
    try:
        validator(value)
    except forms.ValidationError:
        return False
    return True


class _Base(forms.Form):
    password = forms.CharField(
        label="رمز", required=False, max_length=64, validators=[password_validator],
        help_text="خالی بگذار تا یه رمز تصادفی ساخته بشه.",
        widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "off", "spellcheck": "false"}),
    )
    days = forms.IntegerField(
        label="مدت (روز)", required=False, min_value=0, max_value=3650,
        help_text="خالی = بدون انقضا",
        widget=forms.NumberInput(attrs={"dir": "ltr", "inputmode": "numeric"}),
    )
    traffic_gb = forms.DecimalField(
        label="حجم (گیگابایت)", required=False, min_value=Decimal("0.1"), max_value=Decimal("100000"), decimal_places=2,
        help_text="خالی = نامحدود",
        widget=forms.NumberInput(attrs={"dir": "ltr", "step": "0.5", "inputmode": "decimal"}),
    )
    max_devices = forms.IntegerField(
        label="حداکثر دستگاه هم‌زمان", required=False, min_value=1, max_value=100,
        help_text="خالی = نامحدود. اگه بیشتر وصل بشن، جدیدترین‌ها قطع می‌شن.",
        widget=forms.NumberInput(attrs={"dir": "ltr", "inputmode": "numeric"}),
    )
    note = forms.CharField(label="یادداشت", required=False, max_length=200)

    def expiry_from_days(self):
        days = self.cleaned_data.get("days")
        return None if days is None else timezone.now() + timedelta(days=days)


class UserCreateForm(_Base):
    CHOICES = {
        VPNUser.AuthType.EAP: "نام کاربری و رمز",
        VPNUser.AuthType.CERT: "گواهی (برای اندروید و دستگاه‌هایی که فایل می‌گیرن)",
    }
    auth_type = forms.ChoiceField(label="روش ورود", choices=[], widget=forms.RadioSelect)
    username = forms.CharField(
        label="نام کاربری", max_length=64, validators=[username_validator],
        widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "off", "spellcheck": "false", "autofocus": True}),
    )
    field_order = ["auth_type", "username", "password", "days", "traffic_gb", "max_devices", "note"]

    def __init__(self, *args, methods=("eap", "cert"), **kwargs):
        """methods: the sign-in methods turned on at the server; only those can be chosen."""
        super().__init__(*args, **kwargs)
        choices = [(k, v) for k, v in self.CHOICES.items() if k in methods]
        self.fields["auth_type"].choices = choices
        if choices:
            self.fields["auth_type"].initial = choices[0][0]

    def clean_username(self):
        name = self.cleaned_data["username"]
        if VPNUser.objects.filter(username__iexact=name).exists():
            raise forms.ValidationError("این نام کاربری قبلاً ساخته شده.")
        return name

    def clean(self):
        data = super().clean()
        if data.get("auth_type") == VPNUser.AuthType.CERT:
            data["password"] = ""  # a certificate has no login password, whatever was typed
            self.errors.pop("password", None)  # the (hidden) field is not needed, so its errors are not either
            if (data.get("username") or "").lower() == "ca":
                self.add_error("username", "این نام برای گواهی خود سرور رزرو شده، یه نام دیگه بذار.")
        return data

    def save(self):
        d = self.cleaned_data
        is_cert = d["auth_type"] == VPNUser.AuthType.CERT
        user = VPNUser(
            username=d["username"],
            auth_type=d["auth_type"],
            password="" if is_cert else (d["password"] or generate_password()),
            note=d["note"],
            max_devices=d["max_devices"],
            expires_at=self.expiry_from_days(),
            traffic_limit=_gb_to_bytes(d["traffic_gb"]),
        )
        user.status = user.status_after_change()
        user.save()
        return user


class UserEditForm(_Base):
    enabled = forms.BooleanField(label="فعال باشد", required=False)
    reset_usage = forms.BooleanField(label="مصرف از صفر شروع شود", required=False)
    field_order = ["password", "days", "traffic_gb", "max_devices", "note", "enabled", "reset_usage"]

    def __init__(self, *args, user, **kwargs):
        self.user = user
        initial = {
            "password": user.password,
            "days": user.days_left,
            "traffic_gb": None if user.traffic_limit is None else round(Decimal(user.traffic_limit) / GB, 2),
            "note": user.note,
            "max_devices": user.max_devices,
            "enabled": user.status != VPNUser.Status.DISABLED,
        }
        super().__init__(*args, initial=initial, **kwargs)
        if user.is_cert:
            del self.fields["password"]  # certificate logins have no password to change
            self.order_fields(["days", "traffic_gb", "max_devices", "note", "enabled", "reset_usage"])
        else:
            if not _passes(password_validator, user.password):
                # an imported login with a password the panel would not make itself: only brooog's own limits apply
                self.fields["password"].validators = [password_chars_validator]
            self.fields["password"].help_text = "اگه عوضش کنی، دستگاه‌های وصل قطع می‌شن و باید با رمز جدید وصل بشن."
        self.fields["days"].label = "روزهای باقی‌مانده از امروز"
        self.fields["days"].help_text = "برای تمدید عدد را بیشتر کن. خالی = بدون انقضا"

    def save(self):
        d = self.cleaned_data
        u = self.user
        fields = ["note", "expires_at", "traffic_limit", "status", "updated_at"]
        if not u.is_cert:
            u.password = d["password"] or u.password
            fields.append("password")
        u.note = d["note"]
        u.max_devices = d["max_devices"]
        fields.append("max_devices")
        if d["days"] != u.days_left:  # only move the date when the number was actually changed
            u.expires_at = self.expiry_from_days()
        u.traffic_limit = _gb_to_bytes(d["traffic_gb"])
        if d["reset_usage"]:
            u.used_bytes = 0
            fields.append("used_bytes")
        else:
            u.refresh_from_db(fields=["used_bytes"])  # the worker may have added traffic meanwhile
        u.status = u.status_after_change(enabled=d["enabled"])
        u.save(update_fields=fields)
        return u
