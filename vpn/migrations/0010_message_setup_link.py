"""v2.2: the copy message has one "📲 Setup" link (/i/<token>); the separate Android-certificate and guide lines now live
on that page. They were ON by default before, so a panel that still has them on gets them switched off (an admin who
wants them back ticks them again in Settings → Message)."""
from django.db import migrations


def forwards(apps, schema_editor):
    apps.get_model("vpn", "PanelSettings").objects.update(message_android=False, message_guide=False)


def backwards(apps, schema_editor):
    apps.get_model("vpn", "PanelSettings").objects.update(message_android=True, message_guide=True)


class Migration(migrations.Migration):
    dependencies = [("vpn", "0009_setup_page")]
    operations = [migrations.RunPython(forwards, backwards)]
