#!/usr/bin/env python3
"""Writes the translation templates lang/template/<domain>.pot from the game's Japanese text.

    python3 tools/lang/extract.py [--disc disc] [--out lang/template]

Each entry says where the text is used and the room the Japanese had (lines and pixel width in the game font),
which the builder also uses to wrap translations.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog  # noqa: E402
import layout  # noqa: E402
import textfile  # noqa: E402
import xbf  # noqa: E402


def collect(disc):
    """{domain: {(ctxt, msgid): Entry}} in first-seen order."""
    pack_dir = os.path.join(disc, 'JAPPACK')
    out = {}
    for domain, archives in catalog.DOMAINS.items():
        entries = out.setdefault(domain, {})
        for archive in archives:
            _, files = catalog.text_files(pack_dir, archive)
            for name, ext, data in files:
                for u in textfile.units(ext, data):
                    ctxt = catalog.context(name, u)
                    e = entries.get((ctxt, u.source))
                    if e is None:
                        e = entries[(ctxt, u.source)] = catalog.Entry(ctxt, u.source)
                    e.refs.append('%s:%s:%d' % (archive, name.rsplit('\\', 1)[-1], u.line + 1))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--disc', default='disc')
    ap.add_argument('--out', default='lang/template')
    a = ap.parse_args()
    font = xbf.read(os.path.join(a.disc, 'RESOURCE', 'FONT', 'JAPFONT.XBF'))
    domains = collect(a.disc)
    rooms = layout.rooms(domains, font)
    os.makedirs(a.out, exist_ok=True)
    total = 0
    for domain, entries in domains.items():
        for e in entries.values():
            if e.ctxt:
                e.comments.append('Field: %s' % e.ctxt)
            room = rooms.get((domain, e.ctxt))
            if e.ctxt in catalog.AUTO_WRAP:
                e.comments.append('The game wraps this text by itself; a newline starts a new paragraph.')
            elif room:
                e.comments.append('Room: %s' % room.describe())
            limit = catalog.FIELD_LIMIT.get(e.ctxt)
            if limit:
                e.comments.append('At most %d characters.' % limit)
            if '{1}' in e.msgid:
                e.comments.append('Keep every {n}: the game puts a name or stat there.')
        header = {
            'Project-Id-Version': 'Spectral Force Chronicle',
            'Content-Type': 'text/plain; charset=UTF-8',
            'Content-Transfer-Encoding': '8bit',
            'X-Domain': '%s (%s)' % (domain, catalog.DESCRIPTION[domain]),
        }
        path = os.path.join(a.out, domain + '.pot')
        catalog.write_po(path, list(entries.values()), header)
        total += len(entries)
        print('%-10s %5d entries  %s' % (domain, len(entries), path))
    print('%d entries' % total)


if __name__ == '__main__':
    main()
