from django.db import migrations


def merge(apps, schema_editor):
    """The iPhone profile method's first two steps («Open in Safari», «Download») became one step ("download"): the
    admin's pictures of the old first step move to its start, in their order."""
    GuideImage = apps.get_model("vpn", "GuideImage")
    old = list(GuideImage.objects.filter(device="ios-profile", step="safari").order_by("position", "id"))
    if not old:
        return
    later = list(GuideImage.objects.filter(device="ios-profile", step="download").order_by("position", "id"))
    for position, img in enumerate(old + later, 1):
        GuideImage.objects.filter(pk=img.pk).update(step="download", position=position)


def split(apps, schema_editor):
    pass  # going back: the pictures stay on the "download" step


class Migration(migrations.Migration):
    dependencies = [("vpn", "0012_app_files")]
    operations = [migrations.RunPython(merge, split)]
