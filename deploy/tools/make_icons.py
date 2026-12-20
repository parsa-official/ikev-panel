#!/usr/bin/env python3
"""Draws the PWA icons (shield + keyhole on the panel's teal). Needs Pillow, which is NOT a panel dependency:
   pip install pillow && python deploy/tools/make_icons.py
The generated PNG files are committed, so the server never needs Pillow."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[2] / "vpn" / "static" / "vpn" / "icons"
TEAL_TOP, TEAL_BOTTOM = (20, 150, 138), (11, 94, 87)
SS = 4  # draw 4x bigger, then shrink: smooth edges


def gradient(size):
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        t = y / (size - 1)
        row = tuple(int(TEAL_TOP[i] + (TEAL_BOTTOM[i] - TEAL_TOP[i]) * t) for i in range(3))
        for x in range(size):
            px[x, y] = row
    return img


def shield(draw, cx, cy, w, h, fill):
    """A shield: flat-ish crown with soft shoulders, curved sides, pointed bottom. Outline drawn clockwise."""
    top, bottom = cy - h / 2, cy + h / 2
    shoulder_y = top + h * 0.12
    n = 48
    right = []  # from the right shoulder down to the tip
    for i in range(n + 1):
        t = i / n
        x = cx + (w / 2) * (1 - t ** 2.2)
        y = shoulder_y + (bottom - shoulder_y) * t
        right.append((x, y))
    left = [(2 * cx - x, y) for x, y in reversed(right[:-1])]  # from just above the tip up to the left shoulder
    outline = [(cx, top), (cx + w * 0.2, top + h * 0.035)] + right + left + [(cx - w * 0.2, top + h * 0.035)]
    draw.polygon(outline, fill=fill)


def icon(size, maskable=False, rounded=True):
    big = size * SS
    img = gradient(big)
    if rounded and not maskable:
        mask = Image.new("L", (big, big), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=int(big * 0.22), fill=255)
        bg = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        bg.paste(img, (0, 0), mask)
        img = bg
    else:
        img = img.convert("RGBA")
    draw = ImageDraw.Draw(img)
    scale = 0.62 if maskable else 0.74  # maskable icons keep the picture inside the safe zone
    h = big * scale * 0.86
    w = h * 0.84
    cx, cy = big / 2, big / 2 + big * 0.01
    shield(draw, cx, cy, w, h, (255, 255, 255, 255))
    # keyhole
    r = w * 0.12
    kcy = cy - h * 0.06
    draw.ellipse((cx - r, kcy - r, cx + r, kcy + r), fill=TEAL_BOTTOM + (255,))
    draw.polygon([(cx - r * 0.55, kcy + r * 0.6), (cx + r * 0.55, kcy + r * 0.6), (cx + r * 0.9, kcy + r * 3.1), (cx - r * 0.9, kcy + r * 3.1)], fill=TEAL_BOTTOM + (255,))
    return img.resize((size, size), Image.LANCZOS)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    icon(192).save(OUT / "icon-192.png", optimize=True)
    icon(512).save(OUT / "icon-512.png", optimize=True)
    icon(512, maskable=True).convert("RGB").save(OUT / "maskable-512.png", optimize=True)
    icon(180, rounded=False).convert("RGB").save(OUT / "apple-touch-icon.png", optimize=True)
    print("icons written to", OUT)


if __name__ == "__main__":
    main()
