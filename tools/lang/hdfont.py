#!/usr/bin/env python3
"""Makes the high-resolution glyphs that keep text sharp when the renderer scales the picture (PS2X_GS_SCALE > 1).

    python3 tools/lang/hdfont.py <code> [--ttf FONT] [--index N]

The game draws each character as its own 32x32 texture made from the 1-bit glyph in JAPFONT.XBF. This tool draws
every glyph again, 4x larger and anti-aliased, from an outline font, and writes lang/<code>/build/HDFONT.BIN. The
renderer recognises a character texture by its pixels and samples the large glyph in its place, so nothing in the
game changes. tools/lang/build.py runs this for its language; for Japanese (the disc as it is) run it with `ja`.

Each outline glyph is fitted to the ink box of the game's glyph, so line breaks, spacing and alignment stay exactly
as the game lays them out. Characters the outline font lacks are scaled up from the game's own pixels. A
translation's ASCII letters are redrawn by latinfont.py, which passes their glyphs in as they are.

HDFONT.BIN (little-endian):
  "HDF2", u32 scale (4), u32 count
  count x { u64 key, u8 width, u8 height, u8 ink x, u8 ink y,
            then (width*scale) x (height*scale) coverage bytes, 0..255, for the whole glyph }
key: 64-bit FNV-1a of the bytes (ink width, ink height, ink bits), where the ink bits are the glyph's pixels inside
the box around its ink, row by row, packed 8 to a byte from bit 0. The game moves a glyph inside its texture (one
row up), so the renderer keys a texture by its ink alone and places the large glyph where that ink is.
"""
import argparse
import os
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xbf  # noqa: E402
import latinfont  # noqa: E402

SCALE = 4
# Codes the game font draws as another character (Shift-JIS habit: 0x5C is the yen sign).
SHOWN_AS = {0x5C: '\u00a5'}
FALLBACK_TTF = '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'


def bitmap(font, code):
    """The glyph's pixels as rows of 0/1 (width x height)."""
    w, h, _b4, _b5, size, off = font.glyphs[code]
    bits = font.data[off:off + size]
    return [[(bits[(y * w + x) >> 3] >> ((y * w + x) & 7)) & 1 for x in range(w)] for y in range(h)]


def ink_box(rows):
    ink = [(x, y) for y, row in enumerate(rows) for x, v in enumerate(row) if v]
    if not ink:
        return None
    return (min(p[0] for p in ink), min(p[1] for p in ink), max(p[0] for p in ink), max(p[1] for p in ink))


def ink_key(rows):
    x0, y0, x1, y1 = ink_box(rows)
    iw, ih = x1 - x0 + 1, y1 - y0 + 1
    bits = bytearray((iw * ih + 7) // 8)
    for y in range(ih):
        for x in range(iw):
            if rows[y0 + y][x0 + x]:
                i = y * iw + x
                bits[i >> 3] |= 1 << (i & 7)
    h = 0xcbf29ce484222325
    for b in bytes([iw, ih]) + bits:
        h = ((h ^ b) * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return h


def find_ttf():
    try:
        out = subprocess.run(['fc-match', '-f', '%{file}', 'Noto Sans CJK JP:style=Regular'], capture_output=True,
                             text=True, timeout=10, encoding="utf-8").stdout.strip()
        if out and os.path.exists(out):
            return out
    except (OSError, subprocess.SubprocessError):
        pass
    if os.path.exists(FALLBACK_TTF):
        return FALLBACK_TTF
    # Windows' own Japanese fonts.
    windir = os.environ.get('WINDIR', r'C:\Windows')
    for name in ('YuGothR.ttc', 'meiryo.ttc', 'msgothic.ttc'):
        path = os.path.join(windir, 'Fonts', name)
        if os.path.exists(path):
            return path
    return None


class Outline:
    """Draws characters from an outline font, cropped to their ink."""

    def __init__(self, path, index):
        from PIL import ImageFont
        self.size = 256
        self.font = ImageFont.truetype(path, self.size, index=index)
        try:
            from fontTools.ttLib import TTFont  # optional: exact "has this character" answers
            self.cmap = TTFont(path, fontNumber=index).getBestCmap()
        except Exception:
            self.cmap = None
        self._notdef = self._ink('\U0010FFFD')

    def _ink(self, ch):
        from PIL import Image, ImageDraw
        img = Image.new('L', (self.size * 2, self.size * 2), 0)
        ImageDraw.Draw(img).text((self.size // 2, self.size // 2), ch, fill=255, font=self.font)
        box = img.getbbox()
        return img.crop(box) if box else None

    def glyph(self, ch):
        if self.cmap is not None and ord(ch) not in self.cmap:
            return None
        img = self._ink(ch)
        if img is None or (self._notdef is not None and img.tobytes() == self._notdef.tobytes()):
            return None
        return img


def draw(rows, outline, ch):
    """Coverage bytes (width*SCALE x height*SCALE) for one glyph, or None when it has no ink."""
    from PIL import Image
    h, w = len(rows), len(rows[0]) if rows else 0
    ink = [(x, y) for y in range(h) for x in range(w) if rows[y][x]]
    if not ink:
        return None
    x0, x1 = min(p[0] for p in ink), max(p[0] for p in ink)
    y0, y1 = min(p[1] for p in ink), max(p[1] for p in ink)
    W, H = w * SCALE, h * SCALE
    canvas = Image.new('L', (W, H), 0)
    src = outline.glyph(ch) if outline and ch.isprintable() and not ch.isspace() else None
    if src is not None:
        bw, bh = (x1 - x0 + 1) * SCALE, (y1 - y0 + 1) * SCALE
        sw, sh = src.size
        # Stretch to the game glyph's ink box unless that distorts the letter a lot. Otherwise keep the letter's
        # shape at the box's long side (a 1-pixel 'I' gets its real width, a 1-pixel '-' its real thickness) as far
        # as the glyph's cell allows, centred on the box.
        stretch = (bw / sw) / (bh / sh)
        if 0.6 <= stretch <= 1.6:
            tw, th = bw, bh
        else:
            f = min(bh / sh, W / sw) if stretch < 1 else min(bw / sw, H / sh)
            tw, th = max(1, round(sw * f)), max(1, round(sh * f))
        img = src.resize((tw, th), Image.LANCZOS)
        left = min(max(0, x0 * SCALE + (bw - tw) // 2), W - tw)
        canvas.paste(img, (left, y0 * SCALE + (bh - th) // 2))
    else:
        small = Image.new('L', (w, h), 0)
        small.putdata([255 if rows[y][x] else 0 for y in range(h) for x in range(w)])
        canvas = small.resize((W, H), Image.NEAREST)
    return canvas.tobytes()


def build(font, out_path, ttf=None, index=0, exact=None):
    """exact: {code: coverage} for glyphs drawn elsewhere at this file's scale (latinfont.make)."""
    exact = exact or {}
    ttf = ttf or find_ttf()
    outline = Outline(ttf, index) if ttf else None
    seen, records, missing = set(), [], 0
    for code in sorted(font.glyphs):
        rows = bitmap(font, code)
        box = ink_box(rows)
        if box is None:
            continue
        key = ink_key(rows)
        if key in seen:
            continue
        cov = exact.get(code) or draw(rows, outline, SHOWN_AS.get(code, chr(code)))
        if cov is None:
            continue
        seen.add(key)
        if code not in exact and (outline is None or outline.glyph(SHOWN_AS.get(code, chr(code))) is None):
            missing += 1
        records.append(struct.pack('<QBBBB', key, len(rows[0]), len(rows), box[0], box[1]) + cov)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, 'wb') as f:
        f.write(b'HDF2' + struct.pack('<II', SCALE, len(records)))
        for r in records:
            f.write(r)
    return len(records), missing, ttf


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('code', help="language folder under lang/ (ja: the disc's own font)")
    ap.add_argument('--disc', default='disc')
    ap.add_argument('--lang', default='lang')
    ap.add_argument('--ttf', help='outline font (default: Noto Sans CJK JP)')
    ap.add_argument('--index', type=int, default=0, help='face number inside a .ttc')
    a = ap.parse_args()
    build_dir = os.path.join(a.lang, a.code, 'build')
    path = os.path.join(build_dir, 'RESOURCE', 'FONT', 'JAPFONT.XBF')
    if not os.path.exists(path):
        path = os.path.join(a.disc, 'RESOURCE', 'FONT', 'JAPFONT.XBF')
    font = xbf.read(path)
    exact, _ = latinfont.apply(font, os.path.join(a.lang, a.code))  # the same letters build.py wrote
    n, missing, ttf = build(font, os.path.join(build_dir, 'HDFONT.BIN'), a.ttf, a.index, exact)
    print('%d high-resolution glyphs from %s (%d scaled up from the game font) -> %s'
          % (n, ttf or 'no outline font', missing, os.path.join(build_dir, 'HDFONT.BIN')))


if __name__ == '__main__':
    main()
