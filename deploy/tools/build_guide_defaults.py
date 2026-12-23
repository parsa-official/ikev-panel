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


def guide(src):
    manifest = {}
    out_root = STATIC / "guide"
    for folder in sorted(p for p in src.iterdir() if p.is_dir()):
        match = method_of(folder.name)
        if not match:
            continue
        method, asset = match
        files = image_files(folder)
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
    return manifest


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
    icons(src)
    (ROOT / "vpn" / "guide_defaults.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", "utf-8")


if __name__ == "__main__":
    main()
