#!/usr/bin/env python3
"""Redraws the words baked into the game's menu pictures (buttons, status labels, battle results).

    python3 tools/lang/images.py en [--disc disc] [--lang lang] [--png DIR]

Some menu words are not text but pixels in RenderWare textures (UI/MAP.STR: MAP001.BMP, MAP002.BMP, ...). A
language translates them in lang/<code>/images.json: for each texture, boxes to wipe and the words to draw there.
The file holds only coordinates and the translation, nothing of the game; the pictures are read from the player's
disc when building. build.py runs this after the text; --png writes before/after pictures for checking.

images.json:
  {
    "fonts":  {"bold": ["DejaVu Sans:style=Bold", "arialbd.ttf"], ...},   optional, font name -> candidates
    "styles": {"name": {"font": "bold", "size": 20, "color": [r,g,b], "color2": [r,g,b] (gradient to the bottom),
                        "shadow": [r,g,b], "shadow_offset": [dx,dy], "outline": [r,g,b], "glow": [r,g,b],
                        "glow_radius": 3, "align": "left|center|right", "min_squeeze": 0.7, "base": "other style"}},
    "textures": [
      {"archive": "UI/MAP.STR", "file": "MAP002.BMP", "edits": [
         {"box": [x, y, w, h], "text": "Organize", "style": "name",
          "wipe": "clear" | {"tile": [x, y, w]} | {"color": [r,g,b,a]} | {"vgradient": [[r,g,b], [r,g,b]]},
                                                                            how to remove the Japanese (default clear)
          "wipe_box": [x, y, w, h]}                                         area to wipe, when not the box
         {"box": [x, y, w, h], "glyphs": [[sx, sy, w, h, dx, dy], ...]}    or: letters copied from elsewhere in the
                                                                            same picture (before any edit) to dx,dy
      ]}
    ]
  }
"tile" repeats a clean strip (w pixels wide, as tall as the wipe area, starting at x,y) across the area: right for
flat buttons. "glyphs" rebuilds a word from the picture's own letters (pixel fonts that a TrueType font cannot
match); where copied letters overlap, the brighter pixel wins, so shared outlines merge. Text is fitted into its box: squeezed sideways down to min_squeeze, then made smaller. Each texture's
mask texture (the ...A.BMP next to it) is rebuilt from the new alpha inside the edited boxes.
"""
import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import strpack  # noqa: E402

FONTS = {
    'bold': ['DejaVu Sans:style=Bold', 'Noto Sans:style=Bold', 'Arial:style=Bold',
             'DejaVuSans-Bold.ttf', 'arialbd.ttf'],
    'condensed': ['DejaVu Sans Condensed:style=Bold', 'Liberation Sans Narrow:style=Bold',
                  'Arial Narrow:style=Bold', 'DejaVuSansCondensed-Bold.ttf', 'ARIALNB.TTF', 'arialbd.ttf'],
    'narrow': ['Liberation Sans Narrow:style=Regular', 'Nimbus Sans Narrow:style=Regular', 'Arial Narrow',
               'LiberationSansNarrow-Regular.ttf', 'ARIALN.TTF', 'arial.ttf'],
    'serif': ['DejaVu Serif:style=Bold', 'Noto Serif:style=Bold', 'Times New Roman:style=Bold',
              'DejaVuSerif-Bold.ttf', 'timesbd.ttf'],
}
_font_cache = {}


def find_font(candidates):
    for c in candidates:
        if os.path.isabs(c) and os.path.exists(c):
            return c
        if ':' in c:
            try:
                out = subprocess.run(['fc-match', '-f', '%{file}\n%{family}', c], capture_output=True, text=True,
                                     timeout=10, encoding="utf-8").stdout.split('\n')
                if out[0] and os.path.exists(out[0]) and c.split(':')[0].lower() in out[1].lower():
                    return out[0]
            except (OSError, subprocess.SubprocessError):
                pass
            continue
        for d in (os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts'), '/usr/share/fonts/truetype/dejavu',
                  '/usr/share/fonts/TTF', '/Library/Fonts', '/System/Library/Fonts/Supplemental'):
            if os.path.exists(os.path.join(d, c)):
                return os.path.join(d, c)
    return None


def style_of(spec, name):
    styles = spec.get('styles', {})
    s = dict(styles.get(name, {}))
    while 'base' in s:
        base = s.pop('base')
        s = {**styles.get(base, {}), **s}
    return s


def font(spec, name, size):
    from PIL import ImageFont
    key = (name, size)
    if key not in _font_cache:
        cands = spec.get('fonts', {}).get(name, FONTS.get(name, FONTS['bold']))
        path = find_font(cands)
        if not path:
            raise SystemExit('images.py: no font for "%s" (tried %s)' % (name, ', '.join(cands)))
        _font_cache[key] = ImageFont.truetype(path, size)
    return _font_cache[key]


def render(spec, text, st, w, h):
    """An RGBA picture w x h with the text drawn in style st."""
    from PIL import Image, ImageDraw, ImageFilter, ImageChops
    import numpy as np

    pad = 1 + (1 if st.get('outline') else 0)
    shadow = st.get('shadow_offset', [1, 1]) if st.get('shadow') else [0, 0]
    room_w = w - 2 * pad - max(0, shadow[0])
    room_h = h - 2 * pad - max(0, shadow[1])
    size = st.get('size', h - 4)
    squeeze_min = st.get('min_squeeze', 0.7)
    while True:
        f = font(spec, st.get('font', 'bold'), size)
        x0, y0, x1, y1 = f.getbbox(text)
        cap = f.getbbox('H')
        tw = x1 - x0
        sq = min(1.0, room_w / tw) if tw else 1.0
        if (sq >= squeeze_min and cap[3] - cap[1] <= room_h) or size <= 6:
            break
        size -= 1
    sq = max(sq, squeeze_min)
    # Draw at full width, then squeeze sideways.
    big = Image.new('L', (tw + 4, h * 2), 0)
    top = (h - (cap[3] - cap[1])) // 2 - cap[1] + st.get('dy', 0) - max(0, shadow[1]) // 2
    ImageDraw.Draw(big).text((2 - x0, top + h // 2), text, font=f, fill=255)
    big = big.crop((0, h // 2, tw + 4, h // 2 + h))
    nw = max(1, round((tw + 4) * sq))
    if nw != tw + 4:
        big = big.resize((nw, h), Image.LANCZOS)
    align = st.get('align', 'center')
    if align == 'left':
        x = pad - 2
    elif align == 'right':
        x = w - pad - nw + 2 - max(0, shadow[0])
    else:
        x = (w - nw - max(0, shadow[0])) // 2
    ink = Image.new('L', (w, h), 0)
    ink.paste(big, (x + st.get('dx', 0), 0))

    out = Image.new('RGBA', (w, h), (0, 0, 0, 0))

    def layer(mask, colour):
        c = Image.new('RGBA', (w, h), tuple(colour[:3]) + (255,))
        c.putalpha(mask)
        out.alpha_composite(c)

    if st.get('glow'):
        g = ink.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(st.get('glow_radius', 3)))
        g = g.point(lambda v: min(255, v * 2))
        layer(g, st['glow'])
    body = ink
    if st.get('outline'):
        body = ink.filter(ImageFilter.MaxFilter(3))
    if st.get('shadow'):
        sh = ImageChops.offset(body, shadow[0], shadow[1])
        layer(sh, st['shadow'])
    if st.get('outline'):
        layer(body, st['outline'])
    if st.get('color2'):
        a = np.array(ink).astype(float)
        rows = np.nonzero(a.max(1))[0]
        r0, r1 = (rows.min(), rows.max()) if len(rows) else (0, h - 1)
        t = np.clip((np.arange(h) - r0) / max(1, r1 - r0), 0, 1)[:, None, None]
        c1, c2 = np.array(st['color'][:3], float), np.array(st['color2'][:3], float)
        grad = (c1 * (1 - t) + c2 * t) * np.ones((h, w, 1))
        g = Image.fromarray(np.dstack([grad, a]).astype(np.uint8), 'RGBA')
        out.alpha_composite(g)
    else:
        layer(ink, st.get('color', [255, 255, 255]))
    return out


def apply_texture(spec, tex, edits):
    """Returns the boxes changed."""
    import numpy as np
    from PIL import Image
    img = tex.rgba()
    orig = img.copy()
    boxes = []
    for e in edits:
        x, y, w, h = e['box']
        wx, wy, ww, wh = e.get('wipe_box', e['box'])
        wipe = e.get('wipe', 'clear')
        if wipe == 'clear':
            img[wy:wy + wh, wx:wx + ww] = 0
        elif 'tile' in wipe:
            sx, sy, sw = wipe['tile']
            strip = img[sy:sy + wh, sx:sx + sw].copy()
            for i in range(ww):
                img[wy:wy + wh, wx + i] = strip[:, i % sw]
        elif 'color' in wipe:
            img[wy:wy + wh, wx:wx + ww] = wipe['color']
        elif 'vgradient' in wipe:
            c1, c2 = (np.array(c[:3], float) for c in wipe['vgradient'])
            t = np.linspace(0, 1, wh)[:, None]
            img[wy:wy + wh, wx:wx + ww, :3] = np.round(c1 * (1 - t) + c2 * t)[:, None, :].astype(np.uint8)
            img[wy:wy + wh, wx:wx + ww, 3] = 255
        for sx, sy, gw, gh, dx, dy in e.get('glyphs', []):
            src = orig[sy:sy + gh, sx:sx + gw].astype(int)
            dst = img[dy:dy + gh, dx:dx + gw].astype(int)
            take = (src[..., 3] > 0) & ((dst[..., 3] == 0) | (src[..., :3].sum(-1) > dst[..., :3].sum(-1)))
            img[dy:dy + gh, dx:dx + gw][take] = orig[sy:sy + gh, sx:sx + gw][take]
        if e.get('text'):
            st = style_of(spec, e.get('style', ''))
            st.update(e.get('style_override', {}))
            pic = render(spec, e['text'], st, w, h)
            base = Image.fromarray(img[y:y + h, x:x + w].copy(), 'RGBA')
            base.alpha_composite(pic)
            img[y:y + h, x:x + w] = np.array(base)
        boxes.append((min(x, wx), min(y, wy), max(x + w, wx + ww), max(y + h, wy + wh)))
    tex.set_rgba(img)
    return boxes


def sync_mask(mask_tex, img, boxes):
    m = mask_tex.rgba()
    for x0, y0, x1, y1 in boxes:
        a = img[y0:y1, x0:x1, 3]
        m[y0:y1, x0:x1, 0] = a
        m[y0:y1, x0:x1, 1] = a
        m[y0:y1, x0:x1, 2] = a
        m[y0:y1, x0:x1, 3] = 255
    mask_tex.set_rgba(m)


def build(spec, pack_dir, png_dir=None):
    """Applies spec to the disc's archives. Returns {archive: strpack.Pack} for the archives that changed."""
    import rwtex  # needs numpy
    packs = {}
    for t in spec.get('textures', []):
        arc = t['archive']
        if arc not in packs:
            packs[arc] = strpack.read(os.path.join(pack_dir, *arc.split('/')))
        pack = packs[arc]
        entry = next(n for n in pack.names() if n.rsplit('\\', 1)[-1].upper() == t['file'].upper())
        d = rwtex.Dictionary(pack.get(entry))
        tex = d.get(t['file'])
        before = tex.rgba()
        boxes = apply_texture(spec, tex, t['edits'])
        pack.set(entry, d.bytes())
        if tex.mask:
            m_entry = next((n for n in pack.names() if n.rsplit('\\', 1)[-1].upper() == tex.mask.upper()), None)
            if m_entry:
                md = rwtex.Dictionary(pack.get(m_entry))
                sync_mask(md.get(tex.mask), tex.rgba(), boxes)
                pack.set(m_entry, md.bytes())
        if png_dir:
            from PIL import Image
            import numpy as np
            os.makedirs(png_dir, exist_ok=True)
            for tag, im in (('before', before), ('after', tex.rgba())):
                bg = Image.new('RGBA', (tex.w, tex.h), (40, 90, 40, 255))
                bg.alpha_composite(Image.fromarray(np.asarray(im), 'RGBA'))
                bg.convert('RGB').save(os.path.join(png_dir, '%s.%s.png' % (t['file'], tag)))
        print('%-10s %-12s %d words redrawn' % (arc, t['file'], sum(1 for e in t['edits'] if e.get('text'))))
    return packs


def load(lang_dir):
    path = os.path.join(lang_dir, 'images.json')
    if not os.path.exists(path):
        return None
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('code')
    ap.add_argument('--disc', default='disc')
    ap.add_argument('--lang', default='lang')
    ap.add_argument('--png', help='write before/after pictures here instead of building')
    a = ap.parse_args()
    spec = load(os.path.join(a.lang, a.code))
    if not spec:
        raise SystemExit('no %s/%s/images.json' % (a.lang, a.code))
    build(spec, os.path.join(a.disc, 'JAPPACK'), a.png)


if __name__ == '__main__':
    main()
