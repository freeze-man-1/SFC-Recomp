#!/usr/bin/env python3
"""Creates or refreshes a language's catalogs from the templates.

    python3 tools/lang/update.py <code> [--name "Language name"]

For each lang/template/<domain>.pot, writes lang/<code>/<domain>.po with every template entry, keeping the
translations, flags and translator notes already in the .po. Entries the templates no longer have are kept at the
end, commented out with the 'obsolete' flag, so no work is lost. Run tools/lang/extract.py first when the game
text changed.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('code')
    ap.add_argument('--name', help='language name for a new language.ini')
    ap.add_argument('--lang', default='lang')
    a = ap.parse_args()
    tdir = os.path.join(a.lang, 'template')
    ldir = os.path.join(a.lang, a.code)
    os.makedirs(ldir, exist_ok=True)
    ini = os.path.join(ldir, 'language.ini')
    if not os.path.exists(ini):
        with open(ini, 'w', encoding='utf-8') as f:
            f.write('# Shown in tools and logs. The folder name (%s) is the code used by PS2X_LANG and '
                    'lang/settings.ini.\nname = %s\n' % (a.code, a.name or a.code))
    for domain in catalog.DOMAINS:
        template = catalog.read_po(os.path.join(tdir, domain + '.pot'))
        path = os.path.join(ldir, domain + '.po')
        old = {(e.ctxt, e.msgid): e for e in catalog.read_po(path)} if os.path.exists(path) else {}
        out, done = [], 0
        for t in template:
            e = old.pop((t.ctxt, t.msgid), None)
            if e is not None:
                t.msgstr, t.flags, t.translator = e.msgstr, e.flags - {'obsolete'}, e.translator
                done += bool(t.msgstr)
            out.append(t)
        for e in old.values():
            if e.msgstr:
                e.flags |= {'obsolete'}
                out.append(e)
        header = {
            'Project-Id-Version': 'Spectral Force Chronicle',
            'Language': a.code,
            'Content-Type': 'text/plain; charset=UTF-8',
            'Content-Transfer-Encoding': '8bit',
            'X-Domain': '%s (%s)' % (domain, catalog.DESCRIPTION[domain]),
        }
        catalog.write_po(path, out, header)
        print('%-10s %5d / %5d translated  %s' % (domain, done, len(template), path))


if __name__ == '__main__':
    main()
