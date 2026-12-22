"""Settings → «Setup guide»: the pictures of the public guide (/g) per device, with captions and an order."""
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

from .. import guideimg
from ..models import GuideImage

DEVICES = [d for d, _label in GuideImage.Device.choices]


def image_payload(img):
    return {"id": img.pk, "device": img.device, "position": img.position, "url": reverse("guide_image", args=[img.file]),
            "width": img.width, "height": img.height, "caption_en": img.caption_en, "caption_fa": img.caption_fa}


def _caption(value):
    return str(value or "").strip()[:200]


class GuideImagesView(APIView):
    parser_classes = [MultiPartParser, JSONParser]

    def get(self, request):
        return Response({
            "devices": [{"key": d, "label": str(label)} for d, label in GuideImage.Device.choices],
            "images": [image_payload(i) for i in GuideImage.objects.all()],
            "guide_url": reverse("guide"),
            "max_mb": guideimg.MAX_BYTES // (1024 * 1024),
        })

    def post(self, request):
        device = request.data.get("device")
        if device not in DEVICES:
            return Response({"detail": _("Choose a device.")}, status=status.HTTP_400_BAD_REQUEST)
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": _("Choose a picture.")}, status=status.HTTP_400_BAD_REQUEST)
        if upload.size > guideimg.MAX_BYTES:
            return Response({"detail": _("The picture is larger than 3 MB.")}, status=status.HTTP_400_BAD_REQUEST)
        try:
            name, width, height = guideimg.save(upload.read(guideimg.MAX_BYTES + 1))
        except guideimg.ImageError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        last = GuideImage.objects.filter(device=device).aggregate(m=Max("position"))["m"]
        img = GuideImage.objects.create(device=device, file=name, width=width, height=height, position=(last or 0) + 1,
                                        caption_en=_caption(request.data.get("caption_en")), caption_fa=_caption(request.data.get("caption_fa")))
        return Response(dict(image_payload(img), message=_("Picture added.")), status=status.HTTP_201_CREATED)


class GuideImageView(APIView):
    def patch(self, request, pk):
        img = get_object_or_404(GuideImage, pk=pk)
        for field in ("caption_en", "caption_fa"):
            if field in request.data:
                setattr(img, field, _caption(request.data.get(field)))
        img.save(update_fields=["caption_en", "caption_fa"])
        return Response(dict(image_payload(img), message=_("Caption saved.")))

    def delete(self, request, pk):
        img = get_object_or_404(GuideImage, pk=pk)
        name = img.file
        img.delete()
        guideimg.remove(name)
        return Response({"message": _("Picture deleted.")})


class GuideReorderView(APIView):
    def post(self, request):
        device = request.data.get("device")
        ids = request.data.get("ids")
        if device not in DEVICES or not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            return Response({"detail": _("Unknown action.")}, status=status.HTTP_400_BAD_REQUEST)
        have = set(GuideImage.objects.filter(device=device).values_list("id", flat=True))
        if set(ids) != have or len(ids) != len(have):
            return Response({"detail": _("The list of pictures changed meanwhile. Reload the page.")}, status=status.HTTP_409_CONFLICT)
        with transaction.atomic():
            for position, pk in enumerate(ids, 1):
                GuideImage.objects.filter(pk=pk).update(position=position)
        return Response({"message": _("Order saved."), "images": [image_payload(i) for i in GuideImage.objects.filter(device=device)]})
