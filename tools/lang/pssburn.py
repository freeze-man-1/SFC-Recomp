#!/usr/bin/env python3
"""Draws subtitles into a movie (.PSS) for the PS2 and emulators, keeping the file the same size.

    python3 tools/lang/pssburn.py MOVIE.PSS SUBS.srt OUT.PSS [--font font.ttf] [--position bottom|top]

A PSS file is an MPEG program stream: MPEG-2 video (stream 0xE0) and the sound (private stream 0xBD), in packs of
about 4 KB. The video is decoded, the subtitles drawn on it (ffmpeg's libass) and encoded again as MPEG-2 at the same
size and frame rate, a little smaller than the original video so it fits; then the new video is poured into the
original video packets in order, each packet keeping its length and its header fields (only its PTS changes), and
every other byte of the file (the packs, the sound, the padding) stays as it was. The new video has no B pictures, so
a picture's decoding and display order are the same and each packet that starts a picture carries its PTS.

Each new picture starts no earlier in the stream than the original picture of the same number, with zero bytes
(stuffing MPEG-2 allows before any start code) filling the gap. Without that, a re-encoded stream's small early
pictures run far ahead of the sound packets: the player's picture queue fills, it stops reading, and the sound it
waits for never arrives (the movie froze after two pictures).

The PS2 cannot switch these subtitles off: make_en_iso.py adds them only when asked (--movie-subtitles).
Needs ffmpeg with libass (the "ass" filter) and the mpeg2video encoder.
"""
import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import subtitles  # noqa: E402

VIDEO, AUDIO = 0xE0, 0xBD
PICTURE = b'\x00\x00\x01\x00'
SEQ_END = b'\x00\x00\x01\xb7'


def packets(d):
    """[(stream id, packet offset, payload offset, end)] of the PES packets, in file order."""
    out = []
    i, n = 0, len(d)
    while i + 4 <= n:
        if d[i:i + 3] != b'\x00\x00\x01':
            raise ValueError('lost the packet structure at %d' % i)
        c = d[i + 3]
        if c == 0xBA:  # pack header (MPEG-2)
            i += 14 + (d[i + 13] & 7)
            continue
        if c == 0xB9:  # program end
            break
        length = struct.unpack('>H', d[i + 4:i + 6])[0]
        payload = i + 6
        if c in (VIDEO, AUDIO):
            if d[i + 6] & 0xC0 != 0x80:
                raise ValueError('packet at %d is not an MPEG-2 PES packet' % i)
            payload = i + 9 + d[i + 8]
        out.append((c, i, payload, i + 6 + length))
        i += 6 + length
    return out


def read_pts(b):
    return ((b[0] >> 1) & 7) << 30 | b[1] << 22 | (b[2] >> 1) << 15 | b[3] << 7 | b[4] >> 1


def put_pts(pts, prefix=0x2):
    return bytes([(prefix << 4) | ((pts >> 29) & 0x0E) | 1, (pts >> 22) & 0xFF, ((pts >> 14) & 0xFE) | 1,
                  (pts >> 7) & 0xFF, ((pts << 1) & 0xFE) | 1])


def pes_header(flags, old, pts):
    """(flags byte, header data) for a video packet: the original's optional fields (ESCR, rate, extension with
    its buffer size...) kept as they were, its PTS/DTS replaced by pts (or dropped when None), stuffing after."""
    has = flags >> 6  # 2 = PTS, 3 = PTS and DTS
    i = 10 if has == 3 else 5 if has == 2 else 0
    j = i
    if flags & 0x20:  # ESCR
        j += 6
    if flags & 0x10:  # ES rate
        j += 3
    if flags & 0x08:  # DSM trick mode
        j += 1
    if flags & 0x04:  # additional copy info
        j += 1
    if flags & 0x02:  # previous PES CRC
        j += 2
    if flags & 0x01:  # extension
        e = old[j]
        j += 1
        if e & 0x80:
            j += 16
        if e & 0x40:
            j += 1 + old[j]
        if e & 0x20:
            j += 2
        if e & 0x10:
            j += 2
        if e & 0x01:
            j += 1 + (old[j] & 0x7F)
    rest = bytes(old[i:j])
    timing = put_pts(pts) if pts is not None and 5 + len(rest) <= len(old) else b''
    new_flags = (flags & 0x3F) | (0x80 if timing else 0)
    body = timing + rest
    return new_flags, body + b'\xff' * (len(old) - len(body))


def access_units(es):
    """Where each picture's data begins: at its picture start code, or at the sequence/GOP headers just before it."""
    out = []
    last_picture_end = 0
    i = es.find(b'\x00\x00\x01')
    head = None  # first header start code since the last picture's slices
    while 0 <= i < len(es) - 3:
        code = es[i + 3]
        if code == 0x00:
            out.append(head if head is not None else i)
            head = None
        elif code in (0xB3, 0xB8) and head is None:
            head = i
        i = es.find(b'\x00\x00\x01', i + 3)
    return out


def lay_out(new, orig_au):
    """The new video with each picture placed no earlier in the stream than the original picture of the same number
    (zero stuffing in between), so the video stays interleaved with the sound as the original was. Returns (bytes,
    [picture start code offsets], largest lateness in bytes)."""
    au = access_units(new) + [len(new)]
    out = bytearray()
    pics = []
    late = 0
    for k in range(len(au) - 1):
        target = orig_au[k] if k < len(orig_au) else len(out)
        if len(out) < target:
            out += b'\x00' * (target - len(out))
        late = max(late, len(out) - target)
        unit = new[au[k]:au[k + 1]]
        pics.append(len(out) + unit.find(PICTURE))
        out += unit
    return bytes(out), pics, late


def starts(es, code):
    out, i = [], es.find(code)
    while i >= 0:
        out.append(i)
        i = es.find(code, i + 1)
    return out


def video_info(d, pk):
    """(elementary stream, first PTS, frame rate as (num, den)) of the original video."""
    es = b''.join(d[p:e] for c, _, p, e in pk if c == VIDEO)
    first = None
    for c, i, p, e in pk:
        if c == VIDEO and d[i + 7] & 0x80:
            pts = read_pts(d[i + 9:i + 14])
            first = pts if first is None else min(first, pts)
    seq = es.find(b'\x00\x00\x01\xb3')
    if seq < 0:
        raise ValueError('no sequence header')
    code = es[seq + 7] & 0x0F
    rates = {1: (24000, 1001), 2: (24, 1), 3: (25, 1), 4: (30000, 1001), 5: (30, 1), 6: (50, 1),
             7: (60000, 1001), 8: (60, 1)}
    return es, first or 0, rates[code]


def ass_text(cues, position, font_name):
    def t(x):
        cs = int(round(x * 100))
        return '%d:%02d:%02d.%02d' % (cs // 360000, cs // 6000 % 60, cs // 100 % 60, cs % 100)
    align = 8 if position == 'top' else 2
    lines = ['[Script Info]', 'ScriptType: v4.00+', 'PlayResX: 320', 'PlayResY: 240', 'WrapStyle: 0',
             'ScaledBorderAndShadow: yes', '',
             '[V4+ Styles]',
             'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, '
             'Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, '
             'Alignment, MarginL, MarginR, MarginV, Encoding',
             'Style: Default,%s,15,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,1.3,0.6,%d,'
             '14,14,10,1' % (font_name, align), '',
             '[Events]', 'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
    for s, e, text in cues:
        lines.append('Dialogue: 0,%s,%s,Default,,0,0,0,,%s' % (t(s), t(e), text.replace('\n', '\\N')))
    return '\n'.join(lines) + '\n'


def font_family(path):
    """The family name in a TrueType file's name table (for libass), else 'DejaVu Sans'."""
    try:
        d = open(path, 'rb').read()
        n = struct.unpack('>H', d[4:6])[0]
        for k in range(n):
            tag, _, off, _ = struct.unpack('>4sIII', d[12 + 16 * k:28 + 16 * k])
            if tag == b'name':
                count, strings = struct.unpack('>HH', d[off + 2:off + 6])
                for r in range(count):
                    pid, eid, lid, nid, ln, so = struct.unpack('>HHHHHH', d[off + 6 + 12 * r:off + 18 + 12 * r])
                    if nid == 1:
                        raw = d[off + strings + so:off + strings + so + ln]
                        return raw.decode('utf-16-be') if pid in (0, 3) else raw.decode('latin-1')
    except (OSError, struct.error, UnicodeDecodeError):
        pass
    return 'DejaVu Sans'


def encode(src, ass, fontsdir, rate, kbps, out, work):
    log = os.path.join(work, 'pass')
    base = ['ffmpeg', '-v', 'error', '-y', '-i', src, '-map', '0:v:0',
            '-vf', "ass=%s:fontsdir=%s" % (ass.replace(':', r'\:'), fontsdir.replace(':', r'\:')),
            '-fps_mode', 'passthrough', '-c:v', 'mpeg2video', '-profile:v', '4', '-level:v', '8',
            '-pix_fmt', 'yuv420p', '-aspect', '4:3', '-bf', '0', '-g', '15', '-b:v', '%dk' % kbps,
            '-maxrate', '%dk' % int(kbps * 1.6), '-bufsize', '1835k', '-dc', '9', '-qmin', '1',
            '-passlogfile', log]
    subprocess.run(base + ['-pass', '1', '-f', 'null', os.devnull], check=True, cwd=work)
    subprocess.run(base + ['-pass', '2', '-f', 'mpeg2video', out], check=True, cwd=work)
    return open(out, 'rb').read()


def burn(src, srt, out, font=None, position='bottom', work=None):
    d = open(src, 'rb').read()
    pk = packets(d)
    es, first_pts, rate = video_info(d, pk)
    slots = [(i, p, e) for c, i, p, e in pk if c == VIDEO]
    capacity = sum(e - p for _, p, e in slots)
    frames = len(starts(es, PICTURE))
    seconds = frames * rate[1] / rate[0]
    font = font or subtitles.DEFAULT_FONT
    own_work = work is None
    work = work or tempfile.mkdtemp(prefix='pssburn-')
    try:
        fontsdir = os.path.join(work, 'fonts')
        os.makedirs(fontsdir, exist_ok=True)
        shutil.copyfile(font, os.path.join(fontsdir, os.path.basename(font)))
        ass = os.path.join(work, 'subs.ass')
        with open(ass, 'w', encoding='utf-8') as f:
            f.write(ass_text(subtitles.parse(open(srt, encoding='utf-8').read()), position, font_family(font)))
        room = capacity - len(SEQ_END)
        orig_au = access_units(es)
        kbps = int(capacity * 8 / seconds / 1000 * 0.9)
        for _ in range(6):
            new = encode(src, ass, fontsdir, rate, kbps, os.path.join(work, 'video.m2v'), work)
            if new.endswith(SEQ_END):
                new = new[:-len(SEQ_END)]
            if len(starts(new, PICTURE)) != frames:
                raise RuntimeError('%s: %d pictures, the original has %d' % (src, len(starts(new, PICTURE)), frames))
            laid, pics, late = lay_out(new, orig_au)
            if len(laid) <= room:
                break
            kbps = int(kbps * 0.9)
        else:
            raise RuntimeError('%s: the new video does not fit' % src)
        new = laid + b'\x00' * (room - len(laid)) + SEQ_END
        step = 90000 * rate[1] // rate[0] if (90000 * rate[1]) % rate[0] == 0 else None
        out_d = bytearray(d)
        pos, k = 0, 0
        for i, p, e in slots:
            n = e - p
            hlen = d[i + 8]
            while k < len(pics) and pics[k] < pos:
                k += 1
            pts = None
            if k < len(pics) and pics[k] + 3 < pos + n:  # a picture starts here: its PTS
                pts = (first_pts + (k * step if step else k * 90000 * rate[1] // rate[0])) & 0x1FFFFFFFF
            flags, header = pes_header(d[i + 7], d[i + 9:p], pts)
            out_d[i + 7] = flags
            out_d[i + 9:p] = header
            out_d[p:e] = new[pos:pos + n]
            pos += n
        assert len(out_d) == len(d)
        with open(out, 'wb') as f:
            f.write(out_d)
        return kbps
    finally:
        if own_work:
            shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('pss')
    ap.add_argument('srt')
    ap.add_argument('out')
    ap.add_argument('--font')
    ap.add_argument('--position', choices=('bottom', 'top'), default='bottom')
    a = ap.parse_args()
    kbps = burn(a.pss, a.srt, a.out, a.font, a.position)
    print('%s: video at %d kbit/s' % (a.out, kbps))


if __name__ == '__main__':
    main()
