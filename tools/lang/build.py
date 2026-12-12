#!/usr/bin/env python3
"""Builds a language's game files from its catalogs.

    python3 tools/lang/build.py en [--disc disc]

Reads lang/<code>/<domain>.po, puts every translated entry into the game's text files and writes the changed
archives to lang/<code>/build/JAPPACK/..., plus a font that can draw spaces inside one-word fields, at
lang/<code>/build/RESOURCE/FONT/JAPFONT.XBF. The runtime reads files there before the disc when that language is
chosen. Untranslated and fuzzy entries stay Japanese.

Translations are checked against the font, the loaders' limits and the room the Japanese had; lines wider than
that room are wrapped at spaces. Problems are listed; --strict makes them fatal.
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog  # noqa: E402
import extract  # noqa: E402
import layout  # noqa: E402
import strpack  # noqa: E402
import textfile  # noqa: E402
import xbf  # noqa: E402
import hdfont  # noqa: E402
import latinfont  # noqa: E402
import images  # noqa: E402
import codepatch  # noqa: E402
import subtitles  # noqa: E402

NBSP = 0x00a0


def load(lang_dir):
    """{domain: {(ctxt, msgid): msgstr}} of finished translations."""
    out = {}
    for domain in catalog.DOMAINS:
        path = os.path.join(lang_dir, domain + '.po')
        out[domain] = {}
        if not os.path.exists(path):
            continue
        for e in catalog.read_po(path):
            if e.msgstr and 'fuzzy' not in e.flags:
                out[domain][(e.ctxt, e.msgid)] = e.msgstr
    return out


def check(text, msgid, ctxt, font, problems, where):
    want = re.findall(r'\{\d+\}', msgid)
    if sorted(re.findall(r'\{\d+\}', text)) != sorted(want):
        problems.append('%s: needs exactly %s' % (where, ' '.join(want) or 'no {n}'))
    missing = sorted({c for c in re.sub(r'\{\d+\}', '', text) if c not in ' \n' and font.width(c) is None})
    if missing:
        problems.append('%s: the font has no %s' % (where, ' '.join('%r (U+%04X)' % (c, ord(c)) for c in missing)))
    limit = catalog.FIELD_LIMIT.get(ctxt)
    if limit and len(text) > limit:
        problems.append('%s: %d characters, at most %d' % (where, len(text), limit))
    if '\t' in text:
        problems.append('%s: tabs end the field; remove them' % where)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('code', help='language folder under lang/, e.g. en')
    ap.add_argument('--disc', default='disc')
    ap.add_argument('--lang', default='lang')
    ap.add_argument('--strict', action='store_true', help='stop without writing when there are problems')
    a = ap.parse_args()

    lang_dir = os.path.join(a.lang, a.code)
    out_dir = os.path.join(lang_dir, 'build')
    font = xbf.read(os.path.join(a.disc, 'RESOURCE', 'FONT', 'JAPFONT.XBF'))
    rooms = layout.rooms(extract.collect(a.disc), font)
    # Rooms are measured with the game's letters; translations are wrapped with the ones they will be drawn in.
    exact, latin_ttf = latinfont.apply(font, lang_dir)
    if latin_ttf:
        print('letters drawn from %s' % latin_ttf)
    trans = load(lang_dir)
    problems, written, done, total = [], [], 0, 0
    pack_dir = os.path.join(a.disc, 'JAPPACK')

    outputs = []
    for domain, archives in catalog.DOMAINS.items():
        table = trans[domain]
        seen = set()
        for archive in archives:
            pack, files = catalog.text_files(pack_dir, archive)
            changed = False
            for name, ext, data in files:
                short = name.rsplit('\\', 1)[-1]

                def translate(u):
                    ctxt = catalog.context(name, u)
                    key = (ctxt, u.source)
                    where = '%s.po %s:%d %s' % (domain, short, u.line + 1, u.source.split('\n')[0][:20])
                    t = table.get(key)
                    if t is None:
                        return None
                    if key not in seen:
                        seen.add(key)
                        check(t, u.source, ctxt, font, problems, where)
                    room = rooms.get((domain, ctxt))
                    if room and ctxt not in catalog.AUTO_WRAP:
                        if room.lines > 1:
                            t, issues = layout.wrap(font, t, room)
                        else:
                            issues = ['%d px, room is %d' % (layout.width(font, t), room.width)] \
                                if layout.width(font, t) > room.width else []
                        problems.extend('%s: %s' % (where, i) for i in issues if key not in seen or True)
                    return textfile.to_game(t, u)

                new = textfile.rebuild(ext, data, translate)
                if new != data:
                    for n, line in enumerate(new.decode('utf-16-le')[1:].split('\r\n')):
                        if len(line) > catalog.LINE_LIMIT:
                            problems.append('%s %s:%d: line is %d characters, the game reads %d'
                                            % (archive, short, n + 1, len(line), catalog.LINE_LIMIT))
                    pack.set(name, new)
                    changed = True
            if changed:
                outputs.append((archive, pack))
        n = len({(catalog.context(nm, u), u.source) for arch in archives
                 for nm, ext, d in catalog.text_files(pack_dir, arch)[1] for u in textfile.units(ext, d)})
        done += len(seen)
        total += n
        print('%-10s %5d / %5d translated' % (domain, len(seen), n))

    # Menu words drawn into textures (lang/<code>/images.json); see images.py.
    try:
        spec = images.load(lang_dir)
        if spec:
            done_archives = {arc for arc, _ in outputs}
            for archive, pack in images.build(spec, pack_dir).items():
                if archive in done_archives:
                    problems.append('images.json: %s also holds text; its pictures are not redrawn' % archive)
                else:
                    outputs.append((archive, pack))
    except ImportError:
        print('menu pictures stay Japanese: Python has no Pillow and numpy (pip install pillow numpy)')

    # Movie subtitles (lang/<code>/movies/*.srt) to build/SUBTITLES; see subtitles.py.
    n_subs, sub_problems = subtitles.build(lang_dir, out_dir, a.disc)
    problems.extend(sub_problems)
    if n_subs:
        print('%d movies with subtitles' % n_subs)

    problems = list(dict.fromkeys(problems))
    for p in problems:
        print('problem:', p)
    print('%d / %d entries translated, %d problems' % (done, total, len(problems)))
    if a.strict and problems:
        sys.exit(1)

    for archive, pack in outputs:
        path = os.path.join(out_dir, 'JAPPACK', archive)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        strpack.write(path, pack)
        written.append(path)
    if outputs:
        if NBSP not in font.glyphs:
            font.add_alias(NBSP, ' ')
        # The battle goals list defeated units as name + 、 + space (WinConditions_Build 0x193078 writes U+3001 as
        # an immediate, 0x1931D4), so a translation that has no 、 of its own draws it as a comma: "Ryuhain, Chicol".
        if not any('、' in t for d in trans.values() for t in d.values()):
            font.add_alias(0x3001, ',')
        path = os.path.join(out_dir, 'RESOURCE', 'FONT', 'JAPFONT.XBF')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        xbf.write(path, font)
        written.append(path)
        # High-resolution glyphs for scaled rendering (PS2X_GS_SCALE > 1); see hdfont.py.
        path = os.path.join(out_dir, 'HDFONT.BIN')
        try:
            n, _, ttf = hdfont.build(font, path, exact=exact)
            print('%d high-resolution glyphs from %s' % (n, ttf or 'the game font'))
            written.append(path)
        except ImportError:
            # Pillow is not installed: the game shows its own pixel font at every scale.
            print('no high-resolution glyphs: Python has no Pillow (pip install pillow)')
            if os.path.exists(path):
                os.remove(path)
    # Layout changes in the game's code that the pictures need (images.json "layout"; see codepatch.py).
    spec = images.load(lang_dir) or {}
    path = codepatch.write(out_dir, spec.get('layout'))
    if path:
        written.append(path)
    # Drop archives left from an earlier build that no longer differ from the disc.
    keep = {os.path.normpath(p) for p in written}
    for root, _, names in os.walk(os.path.join(out_dir, 'JAPPACK')):
        for nm in names:
            p = os.path.normpath(os.path.join(root, nm))
            if p not in keep:
                os.remove(p)
                print('removed', p)
    for p in written:
        print('wrote', p)


if __name__ == '__main__':
    main()
