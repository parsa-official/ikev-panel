import secrets

import django.db.models.deletion
from django.db import migrations, models

import vpn.models


def to_two_logins(apps, schema_editor):
    """auth_type/provisioned -> has_eap/has_cert, eap_provisioned/cert_provisioned, plus a unique token each."""
    VPNUser = apps.get_model("vpn", "VPNUser")
    for user in VPNUser.objects.all():
        is_cert = user.auth_type == "cert"
        user.has_cert = is_cert
        user.has_eap = not is_cert
        user.eap_provisioned = bool(user.provisioned and not is_cert)
        user.cert_provisioned = bool(user.provisioned and is_cert)
        user.cert_generation = 1 if (is_cert and user.provisioned) else 0
        user.token = secrets.token_urlsafe(32)
        user.save(update_fields=["has_cert", "has_eap", "eap_provisioned", "cert_provisioned", "cert_generation", "token"])


def back_to_one_login(apps, schema_editor):
    VPNUser = apps.get_model("vpn", "VPNUser")
    for user in VPNUser.objects.all():
        user.auth_type = "cert" if (user.has_cert and not user.has_eap) else "eap"
        user.provisioned = bool(user.eap_provisioned or user.cert_provisioned)
        user.save(update_fields=["auth_type", "provisioned"])


class Migration(migrations.Migration):

    dependencies = [
        ("vpn", "0003_server_info_unmanaged_devices"),
    ]

    operations = [
        migrations.AddField(model_name="vpnuser", name="has_eap", field=models.BooleanField(default=True, verbose_name="یوزر و رمز")),
        migrations.AddField(model_name="vpnuser", name="has_cert", field=models.BooleanField(default=False, verbose_name="فایل اندروید")),
        migrations.AddField(model_name="vpnuser", name="eap_provisioned", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="vpnuser", name="cert_provisioned", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="vpnuser", name="cert_generation", field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name="vpnuser", name="android_file_changed", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="vpnuser", name="first_use_days", field=models.PositiveSmallIntegerField(blank=True, null=True)),
        migrations.AddField(
            model_name="vpnuser", name="reset_interval",
            field=models.CharField(choices=[("none", "هیچ‌وقت"), ("daily", "روزانه"), ("weekly", "هفتگی"), ("monthly", "ماهانه")], default="none", max_length=8),
        ),
        migrations.AddField(model_name="vpnuser", name="next_reset_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="vpnuser", name="batch", field=models.CharField(blank=True, db_index=True, max_length=16)),
        # token in three steps: nullable, filled one by one (a callable default would give every old row the same value), then unique
        migrations.AddField(model_name="vpnuser", name="token", field=models.CharField(max_length=64, null=True)),
        migrations.RunPython(to_two_logins, back_to_one_login),
        migrations.AlterField(model_name="vpnuser", name="token", field=models.CharField(default=vpn.models.generate_token, max_length=64, unique=True)),
        migrations.RemoveField(model_name="vpnuser", name="auth_type"),
        migrations.RemoveField(model_name="vpnuser", name="provisioned"),
        migrations.CreateModel(
            name="UsageDaily",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("date", models.DateField(db_index=True)),
                ("bytes", models.BigIntegerField(default=0)),
                ("user", models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name="usage", to="vpn.vpnuser")),
            ],
            options={"unique_together": {("date", "user")}},
        ),
        migrations.CreateModel(
            name="PanelSettings",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("default_days", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("default_gb", models.DecimalField(blank=True, decimal_places=2, max_digits=9, null=True)),
                ("default_devices", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("default_login", models.CharField(choices=[("both", "هر دو"), ("eap", "آیفون و ویندوز (یوزر و رمز)"), ("cert", "اندروید (فایل)")], default="both", max_length=4)),
                ("days_presets", models.CharField(default="7,30,60,90", max_length=60)),
                ("gb_presets", models.CharField(default="10,30,50,100", max_length=60)),
                ("time_zone", models.CharField(default="Asia/Tehran", max_length=64)),
                ("jalali", models.BooleanField(default=True)),
                ("public_url", models.CharField(blank=True, max_length=200)),
            ],
        ),
        migrations.CreateModel(
            name="PanelRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(choices=[("access", "آدرس و پورت پنل")], default="access", max_length=10)),
                ("port", models.PositiveIntegerField(blank=True, null=True)),
                ("address", models.CharField(blank=True, max_length=253)),
                ("state", models.CharField(choices=[("pending", "در انتظار"), ("done", "انجام شد"), ("failed", "ناموفق")], default="pending", max_length=8)),
                ("message", models.CharField(blank=True, max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("done_at", models.DateTimeField(blank=True, null=True)),
            ],
        ),
    ]
