#!/usr/bin/env python3
"""Draft movie subtitles: writes a timed Japanese .srt for each of the game's movies, from your own disc, to translate.

    python3 tools/lang/movie_transcribe.py <disc folder> --lang en

For each MOVIE/**/*.PSS on the disc it takes the movie's sound, has Whisper (speech recognition, run on your own
computer) write down what is said, and saves lang/<code>/movies-ja/<path>.srt with one cue per spoken line, timed
from the movie's first picture. Movies with no speech (logos, songs without words) get no file.

Translating: copy a draft into lang/<code>/movies/ (same path) and replace each Japanese line with your language,
keeping or adjusting the times; split a long line into two cues if it reads better. Speech recognition makes
mistakes (names above all): listen to the movie where a line looks wrong. pack.py refuses to export a file that
still holds Japanese, so an untranslated draft never reaches a language pack. The drafts are the game's own script:
keep them on your computer (lang/*/movies-ja/ is ignored by git) and never share them.

Needs faster-whisper, installed by you (best in a virtual environment):

    python3 -m venv ~/.cache/sfc-whisper && ~/.cache/sfc-whisper/bin/pip install faster-whisper
    ~/.cache/sfc-whisper/bin/python tools/lang/movie_transcribe.py <disc folder> --lang en

The first run downloads the Whisper model you choose from Hugging Face (large-v3, the default and the most accurate
for Japanese, is about 3 GB; --model medium is about 1.5 GB and faster). On a CPU large-v3 takes roughly one to two
minutes per minute of movie; the whole disc is a few hours. It continues where it stopped: movies that already have
a draft are skipped (--force redoes them).
"""
import argparse
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import pssburn  # noqa: E402
import subtitles  # noqa: E402

# Whisper writes these when there is music or silence and nobody speaks.
HALLUCINATIONS = ('ご視聴ありがとうございました', 'ご視聴ありがとうございます', 'チャンネル登録', 'おやすみなさい',
                  '字幕', 'お疲れ様でした', 'ありがとうございました。')


def movie_sound(path):
    """The movie's sound as 16 kHz mono floats for Whisper (the PSS keeps 48 kHz 16-bit PCM in 0x200-byte blocks)."""
    import numpy as np
    d = open(path, 'rb').read()
    body = b''.join(d[p + 4:e] for c, _, p, e in pssburn.packets(d) if c == pssburn.AUDIO)
    if body[:4] != b'SShd':
        return None
    head = struct.unpack('<I', body[4:8])[0]
    kind, rate, channels, interleave = struct.unpack('<IIII', body[8:24])
    j = 8 + head
    if body[j:j + 4] != b'SSbd' or kind != 1 or rate != 48000:
        return None
    data = body[j + 8:]
    block = interleave * channels
    data = data[:len(data) - len(data) % block]
    pcm = np.frombuffer(data, '<i2').reshape(-1, channels, interleave // 2)
    mono = pcm.astype(np.float32).mean(axis=1).reshape(-1) / 32768.0
    mono = mono[:len(mono) - len(mono) % 3]
    return mono.reshape(-1, 3).mean(axis=1)  # 48 kHz to 16 kHz


def spoken_words(seg):
    """The words of a segment, without stray words Whisper puts far from the rest (often in music before a line)."""
    words = [(w.start, w.end, w.word) for w in (seg.words or [])] or [(seg.start, seg.end, seg.text)]
    groups, cur = [], [words[0]]
    for a, b in zip(words, words[1:]):
        if b[0] - a[1] > 1.5:
            groups.append(cur)
            cur = []
        cur.append(b)
    groups.append(cur)
    keep = [g for g in groups if sum(len(w[2].strip()) for w in g) >= 3]
    if not keep:
        keep = [max(groups, key=lambda g: sum(len(w[2]) for w in g))]
    return [w for g in keep for w in g]


def draft(model, sound):
    """[(start, end, text)] for one movie."""
    segs, _ = model.transcribe(sound, language='ja', beam_size=5, vad_filter=True,
                               vad_parameters=dict(min_silence_duration_ms=300),
                               condition_on_previous_text=False, word_timestamps=True)
    cues = []
    for seg in segs:
        text = seg.text.strip()
        if not text or any(h in text for h in HALLUCINATIONS):
            continue
        if seg.no_speech_prob > 0.6 and len(text) < 6:
            continue
        if not any(ch.isalnum() for ch in text):
            continue
        words = spoken_words(seg)
        text = ''.join(w[2] for w in words).strip() or text
        cues.append([max(0.0, words[0][0] - 0.08), words[-1][1], text])
    # long enough to read, never over the next line
    for k, c in enumerate(cues):
        nxt = cues[k + 1][0] - 0.05 if k + 1 < len(cues) else 1e9
        want = max(c[1] + 0.5, c[0] + 1.0 + 0.12 * len(c[2]))
        c[1] = max(min(want, nxt), min(c[1] + 0.2, nxt))
    return [tuple(c) for c in cues]


def movies(disc):
    """[(MOVIE-relative path without .PSS, file path)] of the disc's movies."""
    top = next((os.path.join(disc, n) for n in os.listdir(disc) if n.upper() == 'MOVIE'), None)
    if not top:
        sys.exit(f'no MOVIE folder in {disc}')
    out = []
    for d, _, names in os.walk(top):
        for n in names:
            if n.upper().endswith('.PSS'):
                rel = os.path.relpath(os.path.join(d, n), top)[:-4].replace(os.sep, '/')
                out.append((rel, os.path.join(d, n)))
    return sorted(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('disc', help='the game\'s disc folder (the one holding SLPM_659.67 and MOVIE/)')
    ap.add_argument('--lang', default='en', help='the language you translate into: drafts go to lang/<code>/movies-ja/')
    ap.add_argument('--out', help='another folder for the drafts')
    ap.add_argument('--model', default='large-v3', help='Whisper model (default large-v3; medium, small: faster, worse)')
    ap.add_argument('--device', default='auto', help='cpu, cuda or auto (default)')
    ap.add_argument('--threads', type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument('--only', nargs='*', help='just these movies, e.g. 0/2200300 SKILL/0600300')
    ap.add_argument('--force', action='store_true', help='redo movies that already have a draft')
    a = ap.parse_args()

    try:
        import numpy  # noqa: F401
        from faster_whisper import WhisperModel
    except ImportError:
        sys.exit('needs faster-whisper (and numpy): see the top of this file for how to install it')
    out = a.out or os.path.join(ROOT, 'lang', a.lang, 'movies-ja')
    todo = [m for m in movies(a.disc) if not a.only or m[0] in a.only]
    if a.only and len(todo) != len(a.only):
        sys.exit('not on the disc: ' + ', '.join(sorted(set(a.only) - {m[0] for m in todo})))
    todo = [m for m in todo if a.force or not os.path.exists(os.path.join(out, m[0] + '.srt'))]
    if not todo:
        print('every movie already has a draft (--force redoes them)')
        return
    compute = 'int8' if a.device in ('cpu', 'auto') else 'float16'
    print(f'loading Whisper {a.model} (downloaded the first time)...', flush=True)
    model = WhisperModel(a.model, device=a.device, compute_type=compute, cpu_threads=a.threads)
    made = 0
    for k, (rel, path) in enumerate(todo, 1):
        t0 = time.time()
        sound = movie_sound(path)
        if sound is None:
            print(f'  {k}/{len(todo)} {rel}: no sound stream this tool knows, skipped', flush=True)
            continue
        cues = draft(model, sound)
        took = time.time() - t0
        if not cues:
            print(f'  {k}/{len(todo)} {rel}: {len(sound) / 16000:.0f} s, no speech ({took:.0f} s)', flush=True)
            continue
        subtitles.write(os.path.join(out, rel + '.srt'), cues)
        made += 1
        print(f'  {k}/{len(todo)} {rel}: {len(sound) / 16000:.0f} s, {len(cues)} lines ({took:.0f} s)', flush=True)
    print(f'{made} drafts in {out}')


if __name__ == '__main__':
    main()
