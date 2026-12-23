#!/usr/bin/env python3
"""Build the DEFAULT setup-guide pictures and app icons shipped with the panel from the admin's guide-assets folder.

    venv/bin/python deploy/tools/build_guide_defaults.py guide-assets

Writes vpn/static/vpn/guide/<method>/<step>-<n>.webp (max 1080 px wide, WebP q82, no metadata), the app icons
vpn/static/vpn/apps/<app>-<192|96>.<webp|png>, and vpn/guide_defaults.json (what the setup page reads). The
Brooog name and logo are blurred out of the IKEv2-app screenshots (customers only see «IKEv2 app»).
The images go to steps BY CONTENT (see vpn/guide_assets.py), not strictly in file order. guide-assets itself is never committed.
"""
import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from vpn.guide_assets import image_files, method_of, step_for  # noqa: E402  (pure Python, no Django)

STATIC = ROOT / "vpn" / "static" / "vpn"
MAX_WIDTH = 1080
QUALITY = 82

# areas with the Brooog name / logo, in the ORIGINAL pixels of each IKEv2-app screenshot
BLUR = {  # "<method>/<file>": boxes
    # iPhone, IKEv2 app (guide-assets/IOS - IKEV2/new/, 4 screenshots)
    "ios-brooog/01.jpg": [(295, 300, 435, 340), (920, 785, 1110, 835)],
    "ios-brooog/02.png": [(245, 145, 470, 195), (755, 315, 915, 378), (608, 918, 1075, 1082)],
    "ios-brooog/03.png": [(235, 98, 440, 145), (228, 270, 360, 325), (80, 983, 526, 1108)],
    "ios-brooog/04.png": [(915, 180, 1100, 230), (106, 872, 598, 1020)],
    # Android, IKEv2 app (the older iPhone screenshots + one Android screen)
    "android-brooog/photo_1_2026-12-23_06-45-32.jpg": [(55, 40, 350, 160), (520, 95, 920, 172), (220, 325, 362, 382),
                                                       (582, 596, 834, 642), (92, 922, 495, 1068)],
    "android-brooog/photo_2_2026-12-23_06-45-32.jpg": [(55, 35, 350, 155), (550, 75, 910, 142), (245, 310, 370, 362), (120, 952, 515, 1065)],
    "android-brooog/photo_3_2026-12-23_06-45-32.jpg": [(50, 35, 335, 150), (225, 310, 350, 362), (98, 952, 492, 1065)],
    "android-brooog/photo_2_2026-12-23_06-45-32 part 2.png": [(45, 20, 370, 145), (620, 78, 842, 152)],
}
ICONS = {"ikev2": re.compile(r"^ikev2\.(png|jpe?g|webp)$", re.I), "strongswan": re.compile(r"^strongswan\.(png|jpe?g|webp)$", re.I)}


def flat_rgb(im):
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.split()[-1])
        return bg
    return im.convert("RGB")


def blur(im, boxes):
    for box in boxes:
        region = im.crop(box)
        small = region.resize((max(1, region.width // 12), max(1, region.height // 12)), Image.BILINEAR)
        region = small.resize(region.size, Image.BILINEAR).filter(ImageFilter.GaussianBlur(radius=10))
        im.paste(region, box)
    return im


# One overview picture per method and language (all steps in one grid), shown at the top of the method card instead of
# pictures per step. method -> lang -> (subfolder of that method's folder, column swap or None).
# The FA grid comes with «مرحله 1» at the top LEFT: its two card columns are swapped so it reads right to left
# (1 top-right, 2 top-left, 3 bottom-right, 4 bottom-left). (left card start, left card end, right card start,
# right card end) in original pixels; the outer margins and the middle gap keep their place.
OVERVIEWS = {"ios-brooog": {"fa": ("new2", (20, 589, 609, 1180))}}
OVERVIEW_MAX_WIDTH = 1200


def swap_columns(im, cols):
    a, l_end, r_start, b = cols
    out = im.copy()
    x = a
    for box in ((r_start, 0, b, im.height), (l_end, 0, r_start, im.height), (a, 0, l_end, im.height)):
        part = im.crop(box)
        out.paste(part, (x, 0))
        x += part.width
    assert x == b
    return out


def overviews(src):
    manifest = {}
    for folder in sorted(p for p in src.iterdir() if p.is_dir()):
        match = method_of(folder.name)
        if not match or match[0] not in OVERVIEWS:
            continue
        method, asset = match
        for lang, (sub, cols) in OVERVIEWS[method].items():
            files = [f for f in sorted((folder / sub).iterdir()) if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")]
            if len(files) != 1:
                raise SystemExit("%s/%s: expected one overview picture, found %d" % (folder.name, sub, len(files)))
            im = flat_rgb(Image.open(files[0]))
            if cols:
                im = swap_columns(im, cols)
            if im.width > OVERVIEW_MAX_WIDTH:
                im = im.resize((OVERVIEW_MAX_WIDTH, round(im.height * OVERVIEW_MAX_WIDTH / im.width)), Image.LANCZOS)
            name = "overview-%s.webp" % lang
            im.save(STATIC / "guide" / asset / name, "WEBP", quality=QUALITY, method=6)
            manifest.setdefault(method, {})[lang] = {"file": "%s/%s" % (asset, name), "w": im.width, "h": im.height}
            print("%-20s %-10s <- %s%s" % (method, name, files[0].name, " (columns swapped)" if cols else ""))
    return manifest


def guide(src):
    manifest = {}
    out_root = STATIC / "guide"
    for folder in sorted(p for p in src.iterdir() if p.is_dir()):
        match = method_of(folder.name)
        if not match:
            continue
        method, asset = match
        files = [] if method in OVERVIEWS else image_files(folder)  # a method with an overview gets no step pictures
        target = out_root / asset
        target.mkdir(parents=True, exist_ok=True)
        for old in target.glob("*.webp"):
            old.unlink()
        counts = {}
        steps = manifest.setdefault(method, {})
        for i, f in enumerate(files):
            step = step_for(method, i)
            if step is None:  # this screenshot is not used
                print("%-20s %-10s <- %s" % (method, "(not used)", f.name))
                continue
            counts[step] = counts.get(step, 0) + 1
            im = flat_rgb(Image.open(f))
            im = blur(im, BLUR.get("%s/%s" % (method, f.name), []))
            if im.width > MAX_WIDTH:
                im = im.resize((MAX_WIDTH, round(im.height * MAX_WIDTH / im.width)), Image.LANCZOS)
            name = "%s-%d.webp" % (step, counts[step])
            im.save(target / name, "WEBP", quality=QUALITY, method=6)  # no exif / icc passed: metadata is dropped
            steps.setdefault(step, []).append({"file": "%s/%s" % (asset, name), "w": im.width, "h": im.height})
            print("%-20s %-10s <- %s" % (method, name, f.name))
    return {m: steps for m, steps in manifest.items() if steps}  # a method with an overview has no entry


def icons(src):
    out = STATIC / "apps"
    out.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        for app, rx in ICONS.items():
            if rx.match(f.name):
                im = flat_rgb(Image.open(f))
                side = min(im.size)
                im = im.crop(((im.width - side) // 2, (im.height - side) // 2, (im.width + side) // 2, (im.height + side) // 2))
                for size in (192, 96):
                    small = im.resize((size, size), Image.LANCZOS)
                    small.save(out / ("%s-%d.webp" % (app, size)), "WEBP", quality=90, method=6)
                    small.save(out / ("%s-%d.png" % (app, size)), "PNG", optimize=True)
                print("icon %-10s <- %s" % (app, f.name))


def main():
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "guide-assets")
    manifest = guide(src)
    over = overviews(src)
    icons(src)
    (ROOT / "vpn" / "guide_defaults.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", "utf-8")
    (ROOT / "vpn" / "guide_overviews.json").write_text(json.dumps(over, indent=1, sort_keys=True) + "\n", "utf-8")


if __name__ == "__main__":
    main()
