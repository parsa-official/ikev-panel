"""New users default to 30 days and 1 device. Only settings still at the old defaults (empty = no expiry /
unlimited) are changed; a value the admin chose is kept. Reversing puts back only what this migration set."""
from django.db import migrations

OLD = {"default_days": None, "default_devices": None}
NEW = {"default_days": 30, "default_devices": 1}


def forwards(apps, schema_editor):
    PanelSettings = apps.get_model("vpn", "PanelSettings")
    for field, value in NEW.items():
        PanelSettings.objects.filter(**{field + "__isnull": True}).update(**{field: value})


def backwards(apps, schema_editor):
    PanelSettings = apps.get_model("vpn", "PanelSettings")
    for field, value in NEW.items():
        PanelSettings.objects.filter(**{field: value}).update(**{field: OLD[field]})


class Migration(migrations.Migration):
    dependencies = [("vpn", "0007_short_links_guide_message")]
    operations = [migrations.RunPython(forwards, backwards)]
