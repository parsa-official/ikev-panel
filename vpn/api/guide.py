"""Settings → «Setup guide»: the pictures of the setup page (/i/<token>, /g), one or more per step of each method,
with captions and an order. Settings → «Android app files»: the APKs served at /apk/<app>.apk."""
from __future__ import annotations

from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.translation import gettext as _
from rest_framework import status
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import apk, guideimg, prefs, setup
from ..models import GuideImage

OLD_DEVICES = ("iphone_app", "iphone_builtin", "android")  # pictures of the v2.1 guide, shown nowhere until moved


def image_payload(img):
    return {"id": img.pk, "device": img.device, "step": img.step, "position": img.position, "url": reverse("guide_image", args=[img.file]),
            "width": img.width, "height": img.height, "caption_en": img.caption_en, "caption_fa": img.caption_fa}


def _caption(value):
    return str(value or "").strip()[:200]


def _next_position(device, step):
    last = GuideImage.objects.filter(device=device, step=step).aggregate(m=Max("position"))["m"]
    return (last or 0) + 1


def methods_payload():
    """The methods and their steps, with the pictures shipped with the panel for each step (shown when the admin has
    none of their own)."""
    labels = dict(GuideImage.Device.choices)
    return [{"key": key, "label": str(labels[key]),
             "steps": [{"key": step, "label": str(label),
                        "defaults": [{"url": d["src"], "width": d["w"], "height": d["h"]} for d in setup.default_slides(key, step)]}
                       for step, label in steps],
             # one picture of all steps per language, at the top of the card (not for Windows)
             "overviews": [{"key": "overview-%s" % lang, "lang": lang,
                            "defaults": [{"url": d["src"], "width": d["w"], "height": d["h"]}
                                         for d in [setup.default_overview(key, lang)] if d]}
                           for lang in setup.OVERVIEW_LANGS] if key in setup.METHOD_ICONS else []}
            for key, steps in setup.SLOTS.items()]


class GuideImagesView(APIView):
    parser_classes = [MultiPartParser, JSONParser]

    def get(self, request):
        labels = dict(GuideImage.Device.choices)
        return Response({
            "methods": methods_payload(),
            "old_devices": [{"key": d, "label": str(labels[d])} for d in OLD_DEVICES],
            "images": [image_payload(i) for i in GuideImage.objects.all()],
            "guide_url": reverse("guide"),
            "max_mb": guideimg.MAX_BYTES // (1024 * 1024),
        })

    def post(self, request):
        device = request.data.get("device")
        step = request.data.get("step") or ""
        if not setup.slot_ok(device, step):
            return Response({"detail": _("Choose a step.")}, status=status.HTTP_400_BAD_REQUEST)
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": _("Choose a picture.")}, status=status.HTTP_400_BAD_REQUEST)
        if upload.size > guideimg.MAX_BYTES:
            return Response({"detail": _("The picture is larger than 3 MB.")}, status=status.HTTP_400_BAD_REQUEST)
        try:
            name, width, height = guideimg.save(upload.read(guideimg.MAX_BYTES + 1))
        except guideimg.ImageError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if step in setup.OVERVIEW_SLOTS:  # one overview picture per method and language: the new one replaces the old
            for prev in GuideImage.objects.filter(device=device, step=step):
                guideimg.remove(prev.file)
                prev.delete()
        img = GuideImage.objects.create(device=device, step=step, file=name, width=width, height=height,
                                        position=_next_position(device, step),
                                        caption_en=_caption(request.data.get("caption_en")), caption_fa=_caption(request.data.get("caption_fa")))
        return Response(dict(image_payload(img), message=_("Picture added.")), status=status.HTTP_201_CREATED)


class GuideImageView(APIView):
    def patch(self, request, pk):
        """Captions, or a move to another step ({"device", "step"}: e.g. a picture of the old guide)."""
        img = get_object_or_404(GuideImage, pk=pk)
        fields = []
        for field in ("caption_en", "caption_fa"):
            if field in request.data:
                setattr(img, field, _caption(request.data.get(field)))
                fields.append(field)
        message = _("Caption saved.")
        if "device" in request.data:
            device, step = request.data.get("device"), request.data.get("step") or ""
            if not setup.slot_ok(device, step):
                return Response({"detail": _("Choose a step.")}, status=status.HTTP_400_BAD_REQUEST)
            if (device, step) != (img.device, img.step):
                img.device, img.step, img.position = device, step, _next_position(device, step)
                fields += ["device", "step", "position"]
                message = _("Picture moved.")
        if fields:
            img.save(update_fields=fields)
        return Response(dict(image_payload(img), message=message))

    def delete(self, request, pk):
        img = get_object_or_404(GuideImage, pk=pk)
        name = img.file
        img.delete()
        guideimg.remove(name)
        return Response({"message": _("Picture deleted.")})


class GuideReorderView(APIView):
    def post(self, request):
        device = request.data.get("device")
        step = request.data.get("step") or ""
        ids = request.data.get("ids")
        if not setup.slot_ok(device, step) or not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            return Response({"detail": _("Unknown action.")}, status=status.HTTP_400_BAD_REQUEST)
        have = set(GuideImage.objects.filter(device=device, step=step).values_list("id", flat=True))
        if set(ids) != have or len(ids) != len(have):
            return Response({"detail": _("The list of pictures changed meanwhile. Reload the page.")}, status=status.HTTP_409_CONFLICT)
        with transaction.atomic():
            for position, pk in enumerate(ids, 1):
                GuideImage.objects.filter(pk=pk).update(position=position)
        return Response({"message": _("Order saved."),
                         "images": [image_payload(i) for i in GuideImage.objects.filter(device=device, step=step)]})


class GuideResetView(APIView):
    """«Reset to default»: delete the admin's pictures of one step, so the step shows the pictures shipped with the panel."""

    def post(self, request):
        device, step = request.data.get("device"), request.data.get("step") or ""
        if not setup.slot_ok(device, step):
            return Response({"detail": _("Choose a step.")}, status=status.HTTP_400_BAD_REQUEST)
        for img in list(GuideImage.objects.filter(device=device, step=step)):
            name = img.file
            img.delete()
            guideimg.remove(name)
        return Response({"message": _("This step shows the default pictures again.")})


def apk_payload():
    return {"apps": [{"app": app, "label": str(meta["label"]) if app == "strongswan" else _("IKEv2 app"),
                      "packages": list(meta["packages"]), "source": meta["source"], "file": apk.info(app),
                      "url": reverse("public_apk", args=[app])} for app, meta in apk.APPS.items()],
            "max_mb": apk.max_mb()}


class ApkListView(APIView):
    """Settings → «Android app files»: the two apps and their current files."""

    def get(self, request):
        return Response(apk_payload())


class ApkView(APIView):
    """One app: POST a new file (multipart, optional version), PATCH the shown version, DELETE the file."""
    parser_classes = [MultiPartParser, JSONParser]

    def _check(self, app):
        if app not in apk.APPS:
            return Response({"detail": _("Unknown app.")}, status=status.HTTP_404_NOT_FOUND)
        return None

    def post(self, request, app):
        bad = self._check(app)
        if bad:
            return bad
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": _("Choose a file.")}, status=status.HTTP_400_BAD_REQUEST)
        if apk.is_split_name(upload.name):
            return Response({"detail": _("This is a split APK: it does not install on its own. Upload a universal APK.")},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            apk.save_upload(app, upload, request.data.get("version") or "")
        except apk.ApkError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        prefs.invalidate()
        return Response(dict(apk_payload(), message=_("App file saved.")), status=status.HTTP_201_CREATED)

    def patch(self, request, app):
        bad = self._check(app)
        if bad:
            return bad
        try:
            apk.set_version(app, request.data.get("version"))
        except apk.ApkError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(dict(apk_payload(), message=_("Version saved.")))

    def delete(self, request, app):
        bad = self._check(app)
        if bad:
            return bad
        apk.remove(app)
        return Response(dict(apk_payload(), message=_("App file deleted.")))
