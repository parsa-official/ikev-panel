"""Settings → «Setup guide»: the pictures of the setup page (/i/<token>, /g), one or more per step of each method,
with captions and an order. Settings → «Android app file»: the strongSwan APK served at /apk/strongswan.apk."""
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
from ..models import GuideImage, PanelSettings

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
    labels = dict(GuideImage.Device.choices)
    return [{"key": key, "label": str(labels[key]), "steps": [{"key": step, "label": str(label)} for step, label in steps]}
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


def apk_payload(conf=None):
    found = apk.info(conf or PanelSettings.get())
    return {"apk": found, "url": reverse("public_apk"), "max_mb": apk.MAX_BYTES // (1024 * 1024), "source": apk.SOURCE_URL}


class ApkView(APIView):
    """Settings → «Android app file»: GET the current file's details, POST a new file (+ version), PATCH the version,
    DELETE the file."""
    parser_classes = [MultiPartParser, JSONParser]

    def get(self, request):
        return Response(apk_payload())

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": _("Choose a file.")}, status=status.HTTP_400_BAD_REQUEST)
        try:
            version = apk.clean_version(request.data.get("version")) or apk.version_from_name(upload.name)
            sha256, size = apk.save(upload)
        except apk.ApkError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        conf = PanelSettings.get()
        apk.record(conf, sha256, size, version)
        prefs.invalidate()
        return Response(dict(apk_payload(conf), message=_("App file saved.")), status=status.HTTP_201_CREATED)

    def patch(self, request):
        conf = PanelSettings.get()
        if not conf.apk_sha256:
            return Response({"detail": _("Upload the app file first.")}, status=status.HTTP_400_BAD_REQUEST)
        try:
            conf.apk_version = apk.clean_version(request.data.get("version"))
        except apk.ApkError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        conf.save(update_fields=["apk_version"])
        prefs.invalidate()
        return Response(dict(apk_payload(conf), message=_("Version saved.")))

    def delete(self, request):
        conf = PanelSettings.get()
        apk.remove(conf)
        prefs.invalidate()
        return Response(dict(apk_payload(conf), message=_("App file deleted.")))
