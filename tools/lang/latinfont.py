"""Redraws the game font's ASCII letters from an outline font, for translations into languages written in them.

The game's own proportional ASCII (JAPFONT.XBF, codes 0x20-0x7E) was made for the odd English word in Japanese
text. Its letters sit on two baselines (capitals one row lower than lowercase), carry uneven gaps ('l' and 't'
have empty columns on one side) and have 1- or 2-pixel stems, so English set in it looks uneven, and the
high-resolution glyphs that hdfont.py fits to those pixel shapes come out squeezed or thin.

make() replaces those glyphs: each letter is drawn from the outline font at its size (METRICS) on one baseline,
its advance is the font's own plus its tracking, and the high-resolution glyph is the same outline drawn hdfont.SCALE times larger at the
same place (returned for hdfont.build(exact=...)), so the pixel and smooth versions agree. Widths change, so wrap
translations with the font make() returns. Japanese glyphs are left as they are.

build.py, fitcheck.py and hdfont.py use it for every language whose language.ini does not say `latin_font = no`.
Without Pillow or an outline font the game's own letters stay.

The font is DejaVu Sans, shipped in fonts/ (its licence is next to it) so that every computer draws the same
letters: its hinting keeps 1-bit letters at this size even and open, where Noto Sans and Segoe UI blur into each
other once the picture is scaled. Fonts installed on the system are the fallback.
"""
import os
import subprocess

BUNDLED = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fonts', 'DejaVuSans.ttf')
SIZE = 20          # pixel size of the em, for fonts not in METRICS
TRACKING = 1       # empty game pixels added after every letter and to the space, for fonts not in METRICS: Noto
                   # Sans' own advances leave neighbours touching once the picture is scaled ("tt", "ng")
METRICS = {        # by file name: (size, tracking). DejaVu's x-height is large: 18 px gives 10 (the game's own: 12),
    'dejavusans': (18, 0),  # and its own spacing keeps letters apart
}
BASELINE = 17      # row under the baseline: ascenders reach row 2-3, descenders row 20. Rows 0-1 are cut off on
                   # screen (the game moves a glyph one row up in its texture); the kanji use rows 2-20 too.
CANDIDATES = [     # paths, fontconfig names or file names; the first one found is used
    BUNDLED, 'DejaVu Sans:style=Book', 'DejaVuSans.ttf',
    'Noto Sans:style=Regular', 'NotoSans-Regular.ttf',
    'segoeui.ttf', 'arial.ttf',
]
CODES = range(0x21, 0x7F)
WEIGHT = 1         # extra stroke on the high-resolution glyphs, in their pixels (1 = a quarter game pixel)


def metrics(ttf):
    """(size, tracking) for an outline font file."""
    name = os.path.splitext(os.path.basename(ttf))[0].lower().replace('-', '').replace('_', '')
    return METRICS.get(name, (SIZE, TRACKING))


def wanted(lang_dir):
    """False when lang/<code>/language.ini says latin_font = no (or the language is the disc's Japanese)."""
    path = os.path.join(lang_dir, 'language.ini')
    if os.path.basename(os.path.normpath(lang_dir)) == 'ja':
        return False
    try:
        for line in open(path, encoding='utf-8'):
            k, _, v = line.partition('=')
            if k.strip() == 'latin_font':
                return v.strip().lower() not in ('no', 'false', '0', 'off')
    except OSError:
        pass
    return True


def apply(font, lang_dir):
    """make() when the language wants it and Pillow is there; returns its result or ({}, None)."""
    if not wanted(lang_dir):
        return {}, None
    try:
        return make(font)
    except ImportError:
        return {}, None


def find_ttf(candidates=CANDIDATES):
    for c in candidates:
        if os.path.isabs(c):
            if os.path.exists(c):
                return c
            continue
        if c.lower().endswith(('.ttf', '.otf', '.ttc')):
            for d in (os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts'),
                      '/usr/share/fonts/truetype/noto', '/usr/share/fonts/truetype/dejavu',
                      '/usr/share/fonts/noto', '/usr/share/fonts/TTF', '/Library/Fonts'):
                p = os.path.join(d, c)
                if os.path.exists(p):
                    return p
            continue
        try:
            out = subprocess.run(['fc-match', '-f', '%{file}', c], capture_output=True, text=True,
                                 timeout=10, encoding="utf-8").stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
        fam = c.split(':')[0].lower().replace(' ', '')
        if out and os.path.exists(out) and fam in os.path.basename(out).lower().replace('-', '').replace('_', ''):
            return out
    return None


def _pack(rows, w, h):
    bits = bytearray((w * h + 7) // 8)
    for y in range(h):
        for x in range(w):
            if rows[y][x]:
                i = y * w + x
                bits[i >> 3] |= 1 << (i & 7)
    return bytes(bits)


def make(font, ttf=None, size=None, baseline=BASELINE, weight=WEIGHT, tracking=None):
    """Replaces font's ASCII glyphs in place. Returns ({code: hd coverage bytes}, ttf path) or ({}, None)."""
    from PIL import Image, ImageDraw, ImageFont
    import hdfont
    ttf = ttf or find_ttf()
    if not ttf:
        return {}, None
    size = size or metrics(ttf)[0]
    tracking = metrics(ttf)[1] if tracking is None else tracking
    K = hdfont.SCALE
    small = ImageFont.truetype(ttf, size)
    big = ImageFont.truetype(ttf, size * K)
    h = font.glyphs[ord('A')][1]
    exact = {}
    sp = font.glyphs[0x20]
    sp[0] = max(3, round(small.getlength(' '))) + tracking
    sp[2] = (sp[0] + 7) // 8
    for code in CODES:
        ch = chr(code)
        adv = max(2, round(small.getlength(ch)))
        # 1-bit glyph, hinted by FreeType, drawn on a wide canvas so bearings that leave the cell are kept.
        pad = size
        img = Image.new('1', (adv + 2 * pad, h), 0)
        d = ImageDraw.Draw(img)
        d.fontmode = '1'
        d.text((pad, baseline), ch, fill=1, font=small, anchor='ls')
        box = img.getbbox()
        if box is None:
            continue
        # Keep the ink inside the cell: widen the cell for a letter wider than its advance, shift one that hangs out.
        w = max(adv, box[2] - box[0])
        shift = 0
        if box[0] - pad < 0:
            shift = pad - box[0]
        elif box[2] - pad > w:
            shift = w - (box[2] - pad)
        w += tracking  # the extra room goes after the ink
        px = img.load()
        rows = [[px[x + pad - shift, y] if 0 <= x + pad - shift < img.width else 0 for x in range(w)]
                for y in range(h)]
        bits = _pack(rows, w, h)
        g = font.glyphs[code]
        font.add_bitmap(code, w, h, (w + 7) // 8, g[3], bits)
        # The same outline, K times larger, at the same origin and shift.
        hd = Image.new('L', (w * K, h * K), 0)
        ImageDraw.Draw(hd).text((shift * K, baseline * K), ch, fill=255, font=big, anchor='ls',
                                 stroke_width=weight, stroke_fill=255)
        exact[code] = hd.tobytes()
    return exact, ttf
