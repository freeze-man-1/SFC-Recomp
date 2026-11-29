#!/usr/bin/env python3
"""Draw the project's icon: an original emblem, not taken from the game or its packaging.

    python3 tools/release/make_icon.py [--out launcher/data]

An upright sword before a pale spectral halo with a four-point star, on a deep indigo tile with a gold rim: the
feel of a fantasy war story, with none of the game's characters, logo or lettering. Writes icon.png (256 px),
icon.bmp (256 px, 32-bit with alpha, what SDL_LoadBMP reads for the window icon) and icon.ico (16-256 px, the
Windows program icon). Needs Pillow; the outputs are committed, so only a change to the drawing needs it.
"""
import argparse
import math
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter

S = 1024  # drawn at 4x the largest size, then reduced


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(len(a)))


def radial(size, center, inner, outer, radius):
    img = Image.new('RGBA', (size, size))
    px = img.load()
    cx, cy = center
    for y in range(size):
        for x in range(size):
            t = min(1.0, math.hypot(x - cx, y - cy) / radius)
            px[x, y] = lerp(inner, outer, t * t * (3 - 2 * t))
    return img


def vertical(size, box, top, bottom):
    x0, y0, x1, y1 = box
    img = Image.new('RGBA', size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for y in range(y0, y1 + 1):
        d.line([(x0, y), (x1, y)], fill=lerp(top, bottom, (y - y0) / max(1, y1 - y0)))
    return img


def masked(fill, mask):
    out = Image.new('RGBA', fill.size, (0, 0, 0, 0))
    out.paste(fill, (0, 0), mask)
    return out


def glow(mask, color, radius, strength=1.0):
    blurred = mask.filter(ImageFilter.GaussianBlur(radius))
    if strength != 1.0:
        blurred = blurred.point(lambda v: min(255, int(v * strength)))
    layer = Image.new('RGBA', mask.size, color + (0,))
    layer.putalpha(blurred)
    return layer


def star(d, cx, cy, r_long, r_short, fill):
    pts = []
    for i in range(8):
        a = -math.pi / 2 + i * math.pi / 4
        r = r_long if i % 2 == 0 else r_short
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    d.polygon(pts, fill=fill)


def draw():
    margin = 40
    tile = Image.new('L', (S, S), 0)
    ImageDraw.Draw(tile).rounded_rectangle([margin, margin, S - margin, S - margin], radius=200, fill=255)

    # Background: indigo, lighter violet behind the halo.
    bg = radial(S // 4, (S // 8, S // 9), (70, 52, 140, 255), (10, 9, 28, 255), S // 4 * 0.75).resize((S, S), Image.BICUBIC)
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    img.paste(bg, (0, 0), tile)

    # Faint mist bands low in the tile.
    mist = Image.new('L', (S, S), 0)
    md = ImageDraw.Draw(mist)
    for i, (y, h, a) in enumerate([(690, 90, 60), (770, 70, 45), (840, 60, 35)]):
        md.ellipse([120 - i * 30, y, S - 120 + i * 30, y + h], fill=a)
    mist = ImageChops.multiply(mist.filter(ImageFilter.GaussianBlur(28)), tile)
    img.alpha_composite(glow(mist, (120, 200, 255), 1))

    # Halo: a soft ring and a brighter thin ring.
    cx, cy, r = S // 2, 405, 250
    ring = Image.new('L', (S, S), 0)
    ImageDraw.Draw(ring).ellipse([cx - r, cy - r, cx + r, cy + r], outline=255, width=26)
    img.alpha_composite(glow(ring, (110, 210, 255), 40, 1.6))
    thin = Image.new('L', (S, S), 0)
    ImageDraw.Draw(thin).ellipse([cx - r, cy - r, cx + r, cy + r], outline=255, width=9)
    img.alpha_composite(masked(Image.new('RGBA', (S, S), (215, 245, 255, 255)), thin))

    # Star at the top of the halo.
    sm = Image.new('L', (S, S), 0)
    star(ImageDraw.Draw(sm), cx, cy - r, 95, 18, 255)
    img.alpha_composite(glow(sm, (150, 225, 255), 22, 1.8))
    img.alpha_composite(masked(Image.new('RGBA', (S, S), (245, 252, 255, 255)), sm))

    # Sword: blade with a central ridge, gold guard, grip and pommel.
    blade = Image.new('L', (S, S), 0)
    bd = ImageDraw.Draw(blade)
    top, guard_y = 165, 650
    bd.polygon([(cx, top), (cx + 46, top + 110), (cx + 38, guard_y), (cx - 38, guard_y), (cx - 46, top + 110)], fill=255)
    img.alpha_composite(glow(blade, (140, 215, 255), 30, 1.2))
    steel = vertical((S, S), (0, top, S, guard_y), (240, 248, 255, 255), (130, 150, 190, 255))
    img.alpha_composite(masked(steel, blade))
    left = Image.new('L', (S, S), 0)
    ImageDraw.Draw(left).polygon([(cx, top + 30), (cx, guard_y), (cx - 38, guard_y), (cx - 44, top + 112)], fill=255)
    img.alpha_composite(masked(Image.new('RGBA', (S, S), (60, 70, 120, 90)), left))
    ridge = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(ridge).line([(cx, top + 40), (cx, guard_y - 10)], fill=(255, 255, 255, 200), width=5)
    img.alpha_composite(ridge)

    gold = vertical((S, S), (0, 600, S, 900), (255, 226, 140, 255), (170, 110, 40, 255))
    hilt = Image.new('L', (S, S), 0)
    hd = ImageDraw.Draw(hilt)
    hd.rounded_rectangle([cx - 175, guard_y - 4, cx + 175, guard_y + 40], radius=20, fill=255)  # guard
    for sx in (-1, 1):  # curled ends
        ex = cx + sx * 175
        hd.ellipse([ex - 34, guard_y - 30, ex + 34, guard_y + 38], fill=255)
    hd.polygon([(cx - 60, guard_y + 30), (cx + 60, guard_y + 30), (cx, guard_y + 95)], fill=255)  # langet
    hd.rounded_rectangle([cx - 24, guard_y + 40, cx + 24, guard_y + 200], radius=12, fill=255)  # grip
    hd.ellipse([cx - 46, guard_y + 190, cx + 46, guard_y + 282], fill=255)  # pommel
    shadow = glow(hilt, (0, 0, 0), 14, 1.0)
    img.alpha_composite(shadow)
    img.alpha_composite(masked(gold, hilt))
    wrap = Image.new('L', (S, S), 0)
    wd = ImageDraw.Draw(wrap)
    for y in range(guard_y + 58, guard_y + 196, 26):
        wd.line([(cx - 22, y), (cx + 22, y + 14)], fill=255, width=7)
    img.alpha_composite(masked(Image.new('RGBA', (S, S), (110, 60, 20, 200)), wrap))
    gem = Image.new('L', (S, S), 0)
    ImageDraw.Draw(gem).ellipse([cx - 24, guard_y + 212, cx + 24, guard_y + 260], fill=255)
    img.alpha_composite(glow(gem, (120, 220, 255), 12, 1.5))
    img.alpha_composite(masked(Image.new('RGBA', (S, S), (150, 235, 255, 255)), gem))
    gem2 = Image.new('L', (S, S), 0)
    ImageDraw.Draw(gem2).ellipse([cx - 16, guard_y + 40 - 22, cx + 16, guard_y + 40 + 10], fill=255)
    img.alpha_composite(masked(Image.new('RGBA', (S, S), (150, 235, 255, 255)), gem2))

    # Gold rim.
    rim = Image.new('L', (S, S), 0)
    ImageDraw.Draw(rim).rounded_rectangle([margin + 14, margin + 14, S - margin - 14, S - margin - 14], radius=188,
                                          outline=255, width=12)
    img.alpha_composite(masked(vertical((S, S), (0, 0, S, S), (255, 222, 140, 255), (150, 100, 40, 255)), rim))

    # Keep everything inside the tile.
    a = ImageChops.multiply(img.getchannel('A'), tile)
    img.putalpha(a)
    return img


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--out', default=os.path.join(os.path.dirname(__file__), '..', '..', 'launcher', 'data'))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    big = draw()
    icon = big.resize((256, 256), Image.LANCZOS)
    icon.save(os.path.join(a.out, 'icon.png'), optimize=True)
    icon.save(os.path.join(a.out, 'icon.bmp'))
    icon.save(os.path.join(a.out, 'icon.ico'), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print('wrote icon.png, icon.bmp, icon.ico in', os.path.abspath(a.out))


if __name__ == '__main__':
    main()
