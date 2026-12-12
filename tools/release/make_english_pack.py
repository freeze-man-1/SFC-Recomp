#!/usr/bin/env python3
"""Makes the private English pack: one zip with the built English files, the disc patch and an install guide.

    python3 tools/release/make_english_pack.py --iso "Spectral Force Chronicle (Japan).iso"

Steps:
  1. runs tools/lang/build.py <lang> (skip with --no-build), so the pack holds the current catalogs;
  2. with --iso: builds the English image with tools/make_en_iso.py into a work folder, writes the BPS patch, and
     measures the image (size, MD5, SHA-1, CRC-32) for the guide; the image itself is deleted afterwards unless
     --keep-iso names where to keep it;
  3. writes <out> (default dist/SFC-English-Pack.zip): README.txt (from english_pack_README.txt next to this file),
     sfc-<lang>.bps, lang/<lang>/ (catalogs, movie subtitles and build), tools/make_en_iso.py, tools/lang/, the disc's file list,
     and the pictures in --screenshots.

The pack holds game files rebuilt from the disc (the build folder) and the patch: it is for your own use and people
you know, never for a public upload, this repository or a release bundle (docs/english-iso.md, Sharing).
"""
import argparse
import datetime
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'english_pack_README.txt')
SOURCE_MD5 = '97297bede12c537f6aa2a8619f501e88'
SOURCE_SHA1 = 'bcfc52dcab92e9093f381c5009bfe3146e526714'
SOURCE_SIZE = 3138781184


def measure(path):
    md5, sha1, crc = hashlib.md5(), hashlib.sha1(), 0
    with open(path, 'rb') as f:
        while True:
            b = f.read(1 << 24)
            if not b:
                break
            md5.update(b)
            sha1.update(b)
            crc = zlib.crc32(b, crc)
    return os.path.getsize(path), md5.hexdigest(), sha1.hexdigest(), '%08x' % crc


def run(cmd):
    print('$ ' + ' '.join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)


def add_tree(z, src, arc):
    for dirpath, dirs, names in os.walk(src):
        dirs[:] = sorted(d for d in dirs if d != '__pycache__')
        for name in sorted(names):
            if name.endswith('.pyc'):
                continue
            p = os.path.join(dirpath, name)
            z.write(p, os.path.join(arc, os.path.relpath(p, src)).replace(os.sep, '/'))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--iso', help='your image of the Japanese disc (SLPM-65967); without it the pack has no patch')
    ap.add_argument('--lang', default='en')
    ap.add_argument('--disc', default='disc', help="the disc's files, for build.py (default: disc)")
    ap.add_argument('--out', default=os.path.join('dist', 'SFC-English-Pack.zip'))
    ap.add_argument('--screenshots', help='folder of .png pictures to put in screenshots/')
    ap.add_argument('--keep-iso', help='keep the English image at this path instead of deleting it')
    ap.add_argument('--no-build', action='store_true', help='use lang/<lang>/build as it is')
    a = ap.parse_args()

    lang_dir = os.path.join(ROOT, 'lang', a.lang)
    build = os.path.join(lang_dir, 'build')
    if not a.no_build:
        run([sys.executable, 'tools/lang/build.py', a.lang, '--disc', a.disc])
    if not os.path.isdir(build):
        sys.exit('no %s: run tools/lang/build.py %s first' % (build, a.lang))

    work = tempfile.mkdtemp(prefix='sfc-pack-', dir=os.path.join(ROOT, 'runs') if os.path.isdir(
        os.path.join(ROOT, 'runs')) else None)
    bps = None
    image = {}
    try:
        if a.iso:
            iso = a.keep_iso or os.path.join(work, 'sfc-%s.iso' % a.lang)
            bps = os.path.join(work, 'sfc-%s.bps' % a.lang)
            run([sys.executable, 'tools/make_en_iso.py', a.iso, '--lang', a.lang, '--out', iso, '--bps', bps])
            print('Measuring %s...' % iso, flush=True)
            size, md5, sha1, crc = measure(iso)
            image = dict(size=size, md5=md5, sha1=sha1, crc=crc)
            if not a.keep_iso:
                os.remove(iso)

        if image:
            checks = ('  English image:   {size:,} bytes\n'
                      '                   MD5    {md5}\n'
                      '                   SHA-1  {sha1}\n'
                      '                   CRC-32 {crc}').format(**image)
            patch_note = 'sfc-%s.bps' % a.lang
        else:
            checks = '  (this pack was made without a disc image, so it has no patch and no image checksums)'
            patch_note = '(no patch in this pack)'
        text = open(TEMPLATE, encoding='utf-8').read().format(
            date=datetime.date.today().isoformat(), lang=a.lang, image_checks=checks, patch=patch_note,
            source_md5=SOURCE_MD5, source_sha1=SOURCE_SHA1, source_size='{:,}'.format(SOURCE_SIZE))

        out = os.path.join(ROOT, a.out) if not os.path.isabs(a.out) else a.out
        os.makedirs(os.path.dirname(out), exist_ok=True)
        top = os.path.splitext(os.path.basename(out))[0]
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            z.writestr(top + '/README.txt', text.replace('\n', '\r\n'))  # readable in Windows Notepad too
            if bps:
                z.write(bps, '%s/sfc-%s.bps' % (top, a.lang))
            add_tree(z, build, '%s/lang/%s/build' % (top, a.lang))
            if os.path.isdir(os.path.join(lang_dir, 'movies')):  # movie subtitles (tools/lang/subtitles.py)
                add_tree(z, os.path.join(lang_dir, 'movies'), '%s/lang/%s/movies' % (top, a.lang))
            for name in sorted(os.listdir(lang_dir)):
                p = os.path.join(lang_dir, name)
                if os.path.isfile(p) and (name.endswith('.po') or name in ('images.json', 'language.ini')):
                    z.write(p, '%s/lang/%s/%s' % (top, a.lang, name))
            z.write(os.path.join(ROOT, 'tools', 'make_en_iso.py'), top + '/tools/make_en_iso.py')
            add_tree(z, os.path.join(ROOT, 'tools', 'lang'), top + '/tools/lang')
            z.write(os.path.join(ROOT, 'launcher', 'data', 'slpm_65967.sha1'),
                    top + '/launcher/data/slpm_65967.sha1')
            if a.screenshots:
                for name in sorted(os.listdir(a.screenshots)):
                    if name.lower().endswith('.png'):
                        z.write(os.path.join(a.screenshots, name), '%s/screenshots/%s' % (top, name))
        print('Wrote %s (%.1f MB)' % (out, os.path.getsize(out) / 1e6))
        if image:
            print(checks)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    main()
