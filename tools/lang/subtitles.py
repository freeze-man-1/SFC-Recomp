#!/usr/bin/env python3
"""Movie subtitles: SubRip (.srt) files for the game's movies, by the translator, in lang/<code>/movies/.

    lang/<code>/movies/0/2200300.srt     the movie MOVIE/0/2200300.PSS on the disc
    lang/<code>/movies/SKILL/0600300.srt the movie MOVIE/SKILL/0600300.PSS
    lang/<code>/movies/font.ttf          optional: the letters to draw them with (default DejaVu Sans)

Times count from the movie's first picture. A line may hold a line break; the game wraps long ones itself.

build.py copies them (checked) into lang/<code>/build/SUBTITLES/ with the font, where the PC, Android and browser
versions read them: they are drawn over the movie, and the options (F10 > Game > Movie subtitles) switch them off,
move them (on the picture at the bottom or top, or under it) and size them. For a PS2 or an emulator, make_en_iso.py
--movie-subtitles draws them into the movies themselves (pssburn.py), since a PS2 game cannot be given an overlay.

    python3 tools/lang/subtitles.py check en    lists the movies with subtitles and any problems
"""
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FONT = os.path.join(HERE, 'fonts', 'DejaVuSans.ttf')
TIME = re.compile(r'^\s*(\d+):(\d\d):(\d\d)[,.](\d{1,3})\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d{1,3})')


def parse(text):
    """[(start, end, text)] from SubRip text; raises ValueError for a malformed cue."""
    if text.startswith('﻿'):
        text = text[1:]
    cues = []
    for block in re.split(r'\r?\n\s*\r?\n', text.strip()):
        lines = [ln.rstrip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        i = 0
        if not TIME.match(lines[0]):
            i = 1
        if i >= len(lines) or not TIME.match(lines[i]):
            raise ValueError('no times in cue: %r' % block[:60])
        m = TIME.match(lines[i]).groups()
        t = [int(x) for x in m]
        start = t[0] * 3600 + t[1] * 60 + t[2] + int(m[3].ljust(3, '0')) / 1000.0
        end = t[4] * 3600 + t[5] * 60 + t[6] + int(m[7].ljust(3, '0')) / 1000.0
        if end <= start:
            raise ValueError('cue ends before it starts: %s' % lines[i])
        body = '\n'.join(lines[i + 1:])
        if not body:
            raise ValueError('cue without text: %s' % lines[i])
        cues.append((start, end, body))
    return sorted(cues)


def stamp(t):
    ms = int(round(t * 1000))
    return '%02d:%02d:%02d,%03d' % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def write(path, cues):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        for n, (s, e, text) in enumerate(cues, 1):
            f.write('%d\n%s --> %s\n%s\n\n' % (n, stamp(s), stamp(e), text))


def files(lang_dir):
    """{relative path without .srt ("0/2200300"): full path} under lang/<code>/movies."""
    root = os.path.join(lang_dir, 'movies')
    out = {}
    for dirpath, dirs, names in os.walk(root):
        dirs.sort()
        for name in sorted(names):
            if name.lower().endswith('.srt'):
                p = os.path.join(dirpath, name)
                out[os.path.relpath(p, root)[:-4].replace(os.sep, '/')] = p
    return out


def font_for(lang_dir):
    own = os.path.join(lang_dir, 'movies', 'font.ttf')
    return own if os.path.isfile(own) else DEFAULT_FONT


def check(lang_dir, disc=None):
    """[problems] for the subtitle files (malformed, no such movie on the disc)."""
    problems = []
    for rel, p in files(lang_dir).items():
        try:
            parse(open(p, encoding='utf-8').read())
        except (ValueError, UnicodeDecodeError) as e:
            problems.append('movies/%s.srt: %s' % (rel, e))
        if disc and not os.path.isfile(os.path.join(disc, 'MOVIE', *(rel + '.PSS').split('/'))):
            problems.append('movies/%s.srt: no movie MOVIE/%s.PSS on the disc' % (rel, rel))
    return problems


def build(lang_dir, out_dir, disc=None):
    """Copies the subtitles to <out_dir>/SUBTITLES (replacing what was there); returns (count, problems)."""
    dest = os.path.join(out_dir, 'SUBTITLES')
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    found = files(lang_dir)
    problems = check(lang_dir, disc)
    if not found:
        return 0, problems
    for rel, p in found.items():
        write(os.path.join(dest, *(rel + '.srt').split('/')), parse(open(p, encoding='utf-8').read()))
    shutil.copyfile(font_for(lang_dir), os.path.join(dest, 'font.ttf'))
    return len(found), problems


def main():
    if len(sys.argv) < 3 or sys.argv[1] != 'check':
        sys.exit(__doc__)
    lang_dir = os.path.join('lang', sys.argv[2])
    for rel in files(lang_dir):
        print(rel, len(parse(open(files(lang_dir)[rel], encoding='utf-8').read())), 'lines')
    for p in check(lang_dir, 'disc' if os.path.isdir('disc') else None):
        print('problem:', p)


if __name__ == '__main__':
    main()
