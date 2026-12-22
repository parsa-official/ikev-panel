"""Pictures of the public setup guide: checked to be real PNG / JPEG / WebP images, re-encoded (no metadata survives),
shrunk to at most 1280 px wide and saved as JPEG under a random name in GUIDE_DIR. Written by the web app itself:
nothing here runs a command or touches a root file."""
from __future__ import annotations

import io
import os
import secrets
import warnings

from django.conf import settings
from django.utils.translation import gettext as _

MAX_BYTES = 3 * 1024 * 1024
MAX_WIDTH = 1280
MAX_PIXELS = 40_000_000  # refuse "decompression bombs" (a tiny file that expands to a huge picture)
ALLOWED = {"PNG", "JPEG", "WEBP"}
JPEG_QUALITY = 82


class ImageError(ValueError):
    """The upload is not acceptable; the message is translated."""


def process(data: bytes):
    """bytes of an upload -> (jpeg bytes, width, height). Raises ImageError."""
    from PIL import Image, ImageOps

    if not data:
        raise ImageError(_("The file is empty."))
    if len(data) > MAX_BYTES:
        raise ImageError(_("The picture is larger than 3 MB."))
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            with Image.open(io.BytesIO(data)) as probe:
                kind = probe.format
                probe.verify()  # structure check; the image must be opened again after this
            if kind not in ALLOWED:
                raise ImageError(_("Only PNG, JPG and WebP pictures can be uploaded."))
            img = Image.open(io.BytesIO(data))
            if img.width * img.height > MAX_PIXELS:
                raise ImageError(_("The picture is too large."))
            img.load()
        except ImageError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise ImageError(_("The picture is too large."))
        except Exception:  # Pillow raises many kinds for broken or fake files
            raise ImageError(_("This file is not a valid picture."))
    img = ImageOps.exif_transpose(img)  # phone photos: apply the rotation, then the EXIF data is dropped
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        img = Image.new("RGB", rgba.size, (255, 255, 255))
        img.paste(rgba, mask=rgba.split()[-1])  # transparent parts become white
    elif img.mode != "RGB":
        img = img.convert("RGB")
    if img.width > MAX_WIDTH:
        img = img.resize((MAX_WIDTH, round(img.height * MAX_WIDTH / img.width)), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
    return out.getvalue(), img.width, img.height


def save(data: bytes):
    """Process and store an upload. Returns (file name, width, height)."""
    jpeg, width, height = process(data)
    settings.GUIDE_DIR.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(12) + ".jpg"
    tmp = settings.GUIDE_DIR / (name + ".tmp")
    tmp.write_bytes(jpeg)
    os.chmod(tmp, 0o640)
    os.replace(tmp, settings.GUIDE_DIR / name)
    return name, width, height


def remove(name: str):
    try:
        (settings.GUIDE_DIR / name).unlink()
    except OSError:
        pass
