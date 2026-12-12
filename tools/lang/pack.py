#!/usr/bin/env python3
"""Language packs: a translation that can be shared without any of the game's own text.

    python3 tools/lang/pack.py export en [--out sfc-lang-en.sfclang] [--version 1.0] [--author NAME]
    python3 tools/lang/pack.py install PACK|URL --disc DIR --lang DIR
    python3 tools/lang/pack.py info PACK|URL

A pack (.sfclang, a zip) holds the translated text only. Each entry names the place its text replaces (the archive,
the file and the line, as in the catalogs' "#:" lines, with the kind of field) and a short hash of the Japanese there, never the Japanese
itself:

    pack.ini        format, game, code, name, version, author, entries
    entries.jsonl   one JSON object a line: {"d": domain, "c": field kind, "r": place, "h": hash, "t": translation}
    README.txt      optional, the translator's own notes (copied from lang/<code>/README.txt)
    images.json     optional, the menu words redrawn in pictures (lang/<code>/images.json, see images.py): only
                    coordinates and the translation
    movies/*.srt    optional, subtitles for the movies (lang/<code>/movies, see subtitles.py), and movies/font.ttf

`install` reads the Japanese from the player's own disc, puts each translation where its place and hash match,
writes lang/<code>/*.po and runs build.py, which makes the game files under lang/<code>/build/. A pack made for
other text (another release of the game, a changed line) shows as entries that do not match, and those lines stay
Japanese.

`export` refuses a translation that still contains Japanese characters (kana, kanji, full-width forms): a pack must
not carry the game's text, not even a name left untranslated.

`install` never overwrites a translation someone is making: a lang/<code> folder with catalogs that did not come
from a pack makes it stop (rename that folder first). Replacing a pack installed earlier needs --replace; without it
the installer prints "@@confirm <question>" and exits with code 3, and the launcher asks the player.

The progress lines "@@step", "@@done <code>", "@@confirm <question>" and "@@error <message>" are for the launcher.
"""
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog  # noqa: E402
import extract  # noqa: E402
import subtitles  # noqa: E402

FORMAT = 1
GAME = 'SLPM-65967'
EXT = '.sfclang'
CODE = re.compile(r'^[a-z]{2,3}([-_][A-Za-z0-9]{2,8})?$')
JAPANESE = re.compile(r'[　-ヿ㐀-䶿一-鿿豈-﫿＀-￯]')
MOVIE_NAME = re.compile(r'^[A-Za-z0-9_]+(/[A-Za-z0-9_]+)*$')
MAX_PACK = 64 << 20  # a whole translation is a few MB; refuse anything far bigger


def source_hash(msgid):
    return hashlib.sha1(msgid.encode('utf-8')).hexdigest()[:12]


def fail(msg):
    print('@@error ' + msg, flush=True)
    sys.exit(msg)


def read_ini(text):
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith(('#', ';')) and '=' in line:
            k, v = line.split('=', 1)
            out[k.strip()] = v.strip()
    return out


# ------------------------------------------------------------------------------------------------ export

def export(a):
    if not CODE.match(a.code) or a.code == 'ja':
        sys.exit('%s: not a language code for a translation' % a.code)
    lang_dir = os.path.join(a.lang, a.code)
    info = read_ini(open(os.path.join(lang_dir, 'language.ini'), encoding='utf-8').read()) \
        if os.path.exists(os.path.join(lang_dir, 'language.ini')) else {}
    entries, refused = [], []
    for domain in catalog.DOMAINS:
        path = os.path.join(lang_dir, domain + '.po')
        if not os.path.exists(path):
            continue
        for e in catalog.read_po(path):
            if not e.msgstr or 'fuzzy' in e.flags or 'obsolete' in e.flags or not e.refs:
                continue
            if JAPANESE.search(e.msgstr) or e.msgstr == e.msgid:
                refused.append('%s %s: %s' % (domain, e.refs[0], 'same as the Japanese' if e.msgstr == e.msgid
                                              else 'contains Japanese characters'))
                continue
            entries.append({'d': domain, 'c': e.ctxt, 'r': e.refs[0], 'h': source_hash(e.msgid), 't': e.msgstr})
    images = None
    path = os.path.join(lang_dir, 'images.json')
    if os.path.exists(path):
        images = open(path, encoding='utf-8').read()
        for t in json.loads(images).get('textures', []):
            for e in t.get('edits', []):
                if JAPANESE.search(e.get('text', '')):
                    refused.append('images.json %s: %s contains Japanese characters' % (t.get('file'), e['box']))
    movies = {}
    for rel, p in subtitles.files(lang_dir).items():
        text = open(p, encoding='utf-8').read()
        try:
            subtitles.parse(text)
        except ValueError as e:
            refused.append('movies/%s.srt: %s' % (rel, e))
        if JAPANESE.search(text):
            refused.append('movies/%s.srt contains Japanese characters' % rel)
        movies[rel] = text
    for r in refused:
        print('refused:', r)
    if refused:
        sys.exit('%d entries keep Japanese text; translate them or leave them empty (they then stay Japanese)'
                 % len(refused))
    if not entries:
        sys.exit('%s: no finished translations' % lang_dir)

    out = a.out or 'sfc-lang-%s%s' % (a.code, EXT)
    ini = ['# Spectral Force Chronicle language pack (tools/lang/pack.py). It holds translations only: the game',
           '# text they replace is read from the player\'s own disc when the pack is installed.',
           'format = %d' % FORMAT, 'game = %s' % GAME, 'code = %s' % a.code,
           'name = %s' % (a.name or info.get('name', a.code)), 'version = %s' % a.version,
           'author = %s' % (a.author or ''), 'entries = %d' % len(entries)]
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('pack.ini', '\n'.join(ini) + '\n')
        z.writestr('entries.jsonl', ''.join(json.dumps(e, ensure_ascii=False) + '\n' for e in entries))
        readme = os.path.join(lang_dir, 'README.txt')
        if os.path.exists(readme):
            z.write(readme, 'README.txt')
        if images:
            z.writestr('images.json', images)
        for rel, text in movies.items():
            z.writestr('movies/%s.srt' % rel, text)
        font = os.path.join(lang_dir, 'movies', 'font.ttf')
        if movies and os.path.isfile(font):
            z.write(font, 'movies/font.ttf')
    print('%s: %d entries, %d movies with subtitles, %d bytes' % (out, len(entries), len(movies),
                                                                  os.path.getsize(out)))


# ------------------------------------------------------------------------------------------------ install

def open_pack(src):
    """(pack.ini dict, [entry], README text or None, images.json text or None, {movie: subtitle text},
    font.ttf bytes or None) from a file or an https URL."""
    if re.match(r'^[a-z]+://', src):
        if not src.startswith('https://'):
            fail('only https:// addresses are downloaded')
        print('@@step Downloading %s' % src, flush=True)
        req = urllib.request.Request(src, headers={'User-Agent': 'sfc-recomp-launcher'})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(MAX_PACK + 1)
        if len(data) > MAX_PACK:
            fail('the download is too big to be a language pack')
        f = io.BytesIO(data)
    else:
        if not os.path.isfile(src):
            fail('%s: no such file' % src)
        if os.path.getsize(src) > MAX_PACK:
            fail('%s: too big to be a language pack' % src)
        f = open(src, 'rb')
    try:
        with zipfile.ZipFile(f) as z:
            names = set(z.namelist())
            if 'pack.ini' not in names or 'entries.jsonl' not in names:
                fail('not a language pack (no pack.ini / entries.jsonl)')
            ini = read_ini(z.read('pack.ini').decode('utf-8'))
            entries = [json.loads(line) for line in z.read('entries.jsonl').decode('utf-8').splitlines() if line]
            readme = z.read('README.txt').decode('utf-8', 'replace') if 'README.txt' in names else None
            images = z.read('images.json').decode('utf-8') if 'images.json' in names else None
            if images is not None:
                json.loads(images)
            movies = {}
            for n in names:
                if n.startswith('movies/') and n.lower().endswith('.srt'):
                    rel = n[len('movies/'):-4]
                    if not MOVIE_NAME.match(rel):
                        fail('the pack has a subtitle file with a strange name: %s' % n)
                    movies[rel] = z.read(n).decode('utf-8')
                    try:
                        subtitles.parse(movies[rel])
                    except ValueError:
                        fail('the pack has a broken subtitle file: %s' % n)
            font = z.read('movies/font.ttf') if 'movies/font.ttf' in names else None
    except zipfile.BadZipFile:
        fail('not a language pack (not a zip file)')
    except ValueError:
        fail('the pack has a broken images.json')
    finally:
        f.close()
    try:
        fmt = int(ini.get('format', '0'))
    except ValueError:
        fmt = 0
    if fmt != FORMAT:
        fail('pack format %s; this release reads format %d' % (ini.get('format'), FORMAT))
    if ini.get('game') != GAME:
        fail('the pack is for %s, not %s' % (ini.get('game'), GAME))
    code = ini.get('code', '')
    if not CODE.match(code) or code == 'ja':
        fail('bad language code %r in the pack' % code)
    for e in entries:
        if not isinstance(e, dict) or not all(isinstance(e.get(k), str) for k in 'dcrht') \
                or e['d'] not in catalog.DOMAINS:
            fail('the pack has a broken entry')
    return ini, entries, readme, images, movies, font


def describe(info, code):
    text = info.get('name') or code
    if info.get('version'):
        text += ' version %s' % info['version']
    if info.get('author'):
        text += ' by %s' % info['author']
    return text


def install(a):
    ini, entries, readme, images, movies, font = open_pack(a.pack)
    code, name = ini['code'], ini.get('name') or ini['code']
    lang_dir = os.path.join(a.lang, code)
    if os.path.isdir(lang_dir):
        own = any(n.endswith('.po') for n in os.listdir(lang_dir))
        old_ini = os.path.join(lang_dir, 'pack.ini')
        if own and not os.path.exists(old_ini):
            fail('%s already holds a translation that was not installed from a pack (your own work?). It is left '
                 'as it is: rename or move that folder, then add the pack again.' % lang_dir)
        if os.path.exists(old_ini) and not a.replace:
            old = read_ini(open(old_ini, encoding='utf-8').read())
            print('@@confirm Replace %s with %s?' % (describe(old, code), describe(ini, code)), flush=True)
            sys.exit(3)
    print('@@step Reading the game text from the disc', flush=True)
    if not os.path.isdir(os.path.join(a.disc, 'JAPPACK')):
        fail('%s: no JAPPACK folder; choose the game files first' % a.disc)
    domains = extract.collect(a.disc)

    print('@@step Matching %d translations' % len(entries), flush=True)
    places = {}
    for domain, table in domains.items():
        for e in table.values():
            for r in e.refs:
                places[(domain, r, e.ctxt)] = e  # one line can hold several fields (an item's name and text)
    matched, missing, changed = 0, 0, 0
    for p in entries:
        e = places.get((p['d'], p['r'], p['c']))
        if e is None:
            missing += 1
        elif source_hash(e.msgid) != p['h']:
            changed += 1
        else:
            e.msgstr = p['t']
            matched += 1
    print('%d of %d translations placed; %d places not found, %d with other Japanese text (they stay Japanese)'
          % (matched, len(entries), missing, changed), flush=True)
    if matched == 0:
        fail('none of the pack matches this disc')

    print('@@step Writing the catalogs', flush=True)
    os.makedirs(lang_dir, exist_ok=True)
    for domain, table in domains.items():
        header = {'Project-Id-Version': 'Spectral Force Chronicle', 'Language': code,
                  'Content-Type': 'text/plain; charset=UTF-8', 'Content-Transfer-Encoding': '8bit',
                  'X-Domain': '%s (%s)' % (domain, catalog.DESCRIPTION[domain]),
                  'X-Pack': '%s %s' % (name, ini.get('version', ''))}
        catalog.write_po(os.path.join(lang_dir, domain + '.po'), list(table.values()), header)
    with open(os.path.join(lang_dir, 'language.ini'), 'w', encoding='utf-8', newline='\n') as f:
        f.write('# Installed from a language pack (tools/lang/pack.py).\nname = %s\n' % name)
    with open(os.path.join(lang_dir, 'pack.ini'), 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join('%s = %s' % kv for kv in ini.items()) + '\nmatched = %d\n' % matched)
    if readme is not None:
        with open(os.path.join(lang_dir, 'README.txt'), 'w', encoding='utf-8', newline='\n') as f:
            f.write(readme)
    path = os.path.join(lang_dir, 'images.json')
    if images is not None:
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(images)
    elif os.path.exists(path):
        os.remove(path)
    movie_dir = os.path.join(lang_dir, 'movies')
    if os.path.isdir(movie_dir):
        shutil.rmtree(movie_dir)
    for rel, text in movies.items():
        subtitles.write(os.path.join(movie_dir, *(rel + '.srt').split('/')), subtitles.parse(text))
    if movies and font:
        with open(os.path.join(movie_dir, 'font.ttf'), 'wb') as f:
            f.write(font)

    print('@@step Building the game files', flush=True)
    build = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'build.py')
    r = subprocess.run([sys.executable, build, code, '--disc', a.disc, '--lang', a.lang])
    if r.returncode != 0:
        fail('building the language failed')
    print('@@done %s' % code, flush=True)


def info(a):
    ini, entries, readme, _, movies, _ = open_pack(a.pack)
    for k, v in ini.items():
        print('%s = %s' % (k, v))
    print('entries in file = %d' % len(entries))
    print('movies with subtitles = %d' % len(movies))
    if readme:
        print('\n' + readme)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    e = sub.add_parser('export', help='make a pack from lang/<code>/*.po')
    e.add_argument('code')
    e.add_argument('--lang', default='lang')
    e.add_argument('--out')
    e.add_argument('--name', help='language name (default: lang/<code>/language.ini)')
    e.add_argument('--version', default='1')
    e.add_argument('--author')
    i = sub.add_parser('install', help="install a pack against the player's disc")
    i.add_argument('pack', help='a .sfclang file or an https:// address')
    i.add_argument('--disc', required=True)
    i.add_argument('--lang', required=True)
    i.add_argument('--replace', action='store_true', help='replace a pack installed earlier with the same code')
    n = sub.add_parser('info', help="show a pack's details")
    n.add_argument('pack')
    a = ap.parse_args()
    {'export': export, 'install': install, 'info': info}[a.cmd](a)


if __name__ == '__main__':
    main()
