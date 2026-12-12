#!/usr/bin/env python3
"""Puts a translation's game files into a copy of the original disc image, for a PS2 or a PS2 emulator.

    python3 tools/make_en_iso.py ORIGINAL.iso [--lang en] [--out OUT.iso] [--bps PATCH.bps] [--movie-subtitles]
    python3 tools/make_en_iso.py --apply PATCH.bps ORIGINAL.iso OUT.iso
    python3 tools/make_en_iso.py --unpack [--lang en]

The first form checks the image (Spectral Force Chronicle, SLPM-65967) by its SHA-1, copies it, and replaces every
disc file that `lang/<code>/build` has (made by tools/lang/build.py). With --bps it also writes a BPS patch from the
original image to the new one, which players apply with this script's --apply, Floating IPS (Flips) or any other
BPS patcher; the patch copies the game's own bytes from the player's image and carries only the changed ones.

How the image is rebuilt (docs/english-iso.md has more):
- Every unchanged file keeps its place, so the image differs from the original only where it has to.
- A changed file that still fits in its sectors is written where it was; a larger one moves to the end of the image.
- The image is an ISO 9660 + UDF 1.02 bridge (as Sony's CDVDGEN makes them). The PS2 and PCSX2 read the ISO 9660
  directory; 7-Zip and most PC tools read UDF. Both are updated: directory records, UDF file entries, the volume
  size, the UDF partition size, the integrity descriptor's size table and the closing anchor.
- The game finds its files by name only (RenderWare's file server RTFSSIOP asks the CD driver; movies use
  sceCdSearchFile), so no sector numbers inside the game need changing.
- Files in the build folder that are not on the disc (HDFONT.BIN: sharp glyphs for the PC renderer) are left out.
- Movie subtitles (lang/<code>/build/SUBTITLES, from tools/lang/subtitles.py) are left out unless
  --movie-subtitles is given: then each subtitled movie is decoded, the subtitles drawn into its pictures and the
  video encoded again at the same file size (tools/lang/pssburn.py; it needs ffmpeg with libass). A PS2 cannot turn
  such subtitles off, so this is the player's choice. The changed movies make a BPS patch about 1.5 GB bigger.
- A build file stored as NAME.xz (to fit a file host's size limit) is unpacked to NAME first; --unpack does only that,
  for the PC port and Android, which read the build folder as it is.

Only the Python standard library is needed (3.8 or later), and ffmpeg for --movie-subtitles.
"""
import argparse
import hashlib
import json
import lzma
import mmap
import os
import shutil
import struct
import sys
import time
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(ROOT, 'launcher', 'data', 'slpm_65967.sha1')
ISO_SHA1 = 'bcfc52dcab92e9093f381c5009bfe3146e526714'  # launcher/data/slpm_65967.sha1, in case that file is missing
ISO_SIZE = 3138781184
SECTOR = 2048
UDF_MAX_EXTENT = 0x3FFFF800  # largest extent one allocation descriptor holds, a whole number of sectors

# Changes to the game's code (SLPM_659.67), applied to the copy on the image. Each: (virtual address, the original
# bytes there (checked), the new bytes, why). Fixed ones go here; a language's own (its LAYOUT.INI, e.g. where the
# win/lose banner halves sit) come from tools/lang/codepatch.py, which the PC runtime reads as well.
ELF_NAME = 'SLPM_659.67'
ELF_PATCHES = []
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lang'))
import codepatch  # noqa: E402
import pssburn  # noqa: E402
import subtitles  # noqa: E402


def sectors(n):
    return (n + SECTOR - 1) // SECTOR


def say(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------------------------------------------- disc image

def u16(b, o):
    return struct.unpack_from('<H', b, o)[0]


def u32(b, o):
    return struct.unpack_from('<I', b, o)[0]


def u64(b, o):
    return struct.unpack_from('<Q', b, o)[0]


def crc_itu(data):
    """CRC-ITU-T (x^16 + x^12 + x^5 + 1, start 0) as UDF descriptor tags use it."""
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else crc << 1
            crc &= 0xFFFF
    return crc


def udf_retag(desc, location=None):
    """Fixes a UDF descriptor's CRC and tag checksum (and its tag location) after a change. `desc` is a bytearray."""
    if location is not None:
        struct.pack_into('<I', desc, 12, location)
    crc_len = u16(desc, 10)
    struct.pack_into('<H', desc, 8, crc_itu(bytes(desc[16:16 + crc_len])))
    desc[4] = sum(desc[i] for i in range(16) if i != 4) & 0xFF


def udf_tag_ok(desc, tag_id):
    if u16(desc, 0) != tag_id or desc[4] != sum(desc[i] for i in range(16) if i != 4) & 0xFF:
        return False
    crc_len = u16(desc, 10)
    return crc_len <= len(desc) - 16 and u16(desc, 8) == crc_itu(bytes(desc[16:16 + crc_len]))


class Image:
    """The parts of an ISO 9660 + UDF bridge image this tool reads and changes."""

    def __init__(self, path):
        self.path = path
        self.size = os.path.getsize(path)
        self.f = open(path, 'rb')
        self.read_iso9660()
        self.read_udf()

    def sec(self, lba, count=1):
        self.f.seek(lba * SECTOR)
        return self.f.read(count * SECTOR)

    # ISO 9660: path -> {lba, size, rec}: rec is the image offset of the file's directory record.
    def read_iso9660(self):
        pvd = self.sec(16)
        if pvd[0] != 1 or pvd[1:6] != b'CD001':
            raise SystemExit('%s: not an ISO 9660 image' % self.path)
        self.volume_sectors = u32(pvd, 80)
        self.iso = {}
        self.iso_dirs = []

        def walk(lba, size, prefix):
            self.iso_dirs.append((lba, size))
            data = self.sec(lba, sectors(size))
            i = 0
            while i < size:
                n = data[i]
                if n == 0:  # records never cross a sector; the rest of this one is empty
                    i = (i // SECTOR + 1) * SECTOR
                    continue
                r = data[i:i + n]
                name = r[33:33 + r[32]]
                if name not in (b'\0', b'\1'):
                    name = name.decode('ascii')
                    rlba, rsize = u32(r, 2), u32(r, 10)
                    if r[25] & 2:
                        walk(rlba, rsize, prefix + name + '/')
                    else:
                        if r[25] & 0x80:
                            raise SystemExit('%s: multi-extent files are not handled' % name)
                        self.iso[prefix + name.split(';')[0]] = {'lba': rlba, 'size': rsize,
                                                                 'rec': lba * SECTOR + i}
                i += n

        walk(u32(pvd, 156 + 2), u32(pvd, 156 + 10), '')

    # UDF: PATH (upper case, as ISO 9660 has it; UDF keeps some names in lower case) -> {fe: sector of its file entry}; plus the descriptors that hold the volume's size.
    def read_udf(self):
        self.udf = None
        avdp = self.sec(256)
        if not udf_tag_ok(avdp, 2):
            return  # ISO 9660 only
        self.anchors = [256] + [s for s in (self.volume_sectors - 257, self.volume_sectors - 1)
                                if s > 256 and udf_tag_ok(self.sec(s), 2)]
        self.partition_descs, lvd, self.lvid = [], None, None
        for off in (16, 24):  # main and reserve volume descriptor sequences
            length, loc = u32(avdp, off), u32(avdp, off + 4)
            for s in range(loc, loc + sectors(length)):
                d = self.sec(s)
                tag = u16(d, 0)
                if tag == 5:
                    self.partition_descs.append(s)
                    self.partition_start = u32(d, 188)
                    self.partition_length = u32(d, 192)
                elif tag == 6 and lvd is None:
                    lvd = d
                elif tag == 8:
                    break
        if lvd is None or not self.partition_descs or u32(lvd, 212) != SECTOR:
            raise SystemExit('%s: unexpected UDF volume (no partition, or blocks other than 2048 bytes)' % self.path)
        if u32(lvd, 432):
            self.lvid = u32(lvd, 436)
        fsd = self.sec(self.partition_start + u32(lvd, 252))
        if not udf_tag_ok(fsd, 256):
            raise SystemExit('%s: UDF file set descriptor not found' % self.path)
        self.udf = {}

        def entry(lbn):
            s = self.partition_start + lbn
            d = self.sec(s)
            if not udf_tag_ok(d, 261):
                raise SystemExit('%s: sector %d is not a UDF file entry' % (self.path, s))
            return s, d

        def extents(d):
            l_ea, l_ad = u32(d, 168), u32(d, 172)
            kind = u16(d, 34) & 7
            ads = d[176 + l_ea:176 + l_ea + l_ad]
            if kind == 3:
                return None, bytes(ads)
            step = {0: 8, 1: 16}.get(kind)
            if step is None:
                raise SystemExit('unexpected UDF allocation type %d' % kind)
            return [(u32(ads, i) & 0x3FFFFFFF, u32(ads, i + 4)) for i in range(0, l_ad, step)], None

        def walk(lbn, prefix):
            _, d = entry(lbn)
            exts, inline = extents(d)
            data = inline if exts is None else b''.join(
                self.sec(self.partition_start + pos, sectors(n))[:n] for n, pos in exts)
            data = data[:u64(d, 56)]
            i = 0
            while i + 38 <= len(data):
                if u16(data, i) != 257:
                    raise SystemExit('bad UDF directory under %s' % (prefix or '/'))
                chars, l_fi, l_iu = data[i + 18], data[i + 19], u16(data, i + 36)
                icb = u32(data, i + 24)
                raw = data[i + 38 + l_iu:i + 38 + l_iu + l_fi]
                i += (38 + l_iu + l_fi + 3) & ~3
                if chars & 8:  # parent
                    continue
                name = raw[1:].decode('latin-1') if raw[:1] == b'\x08' else raw[1:].decode('utf-16-be')
                if chars & 2:
                    walk(icb, prefix + name + '/')
                else:
                    s, fe = entry(icb)
                    self.udf[(prefix + name).upper()] = {'fe': s, 'size': u64(fe, 56), 'extents': extents(fe)[0]}

        walk(u32(fsd, 400 + 4), '')

    def close(self):
        self.f.close()


# ---------------------------------------------------------------------------------------------------- checks

def file_sha1(path, size=None):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        left = os.path.getsize(path) if size is None else size
        while left:
            b = f.read(min(left, 8 << 20))
            if not b:
                break
            h.update(b)
            left -= len(b)
    return h.hexdigest()


def known_hashes():
    """(iso sha1, iso size, {path: (sha1, size)}) from the launcher's list of the disc."""
    iso_sha1, iso_size, files = ISO_SHA1, ISO_SIZE, {}
    if os.path.exists(MANIFEST):
        for line in open(MANIFEST, encoding='utf-8'):
            line = line.strip()
            if line.startswith('# iso-sha1:'):
                iso_sha1 = line.split(':', 1)[1].strip()
            elif line.startswith('# iso-size:'):
                iso_size = int(line.split(':', 1)[1])
            elif line and not line.startswith('#'):
                sha, size, path = line.split(None, 2)
                files[path] = (sha, int(size))
    return iso_sha1, iso_size, files


def extent_sha1(img, lba, size):
    h = hashlib.sha1()
    img.f.seek(lba * SECTOR)
    left = size
    while left:
        b = img.f.read(min(left, 8 << 20))
        h.update(b)
        left -= len(b)
    return h.hexdigest()


def check_original(path, img, force):
    iso_sha1, iso_size, files = known_hashes()
    say('Checking %s (SHA-1 of %.1f GB)...' % (path, img.size / 1e9))
    got = file_sha1(path)
    if got == iso_sha1:
        say('  SHA-1 %s: Spectral Force Chronicle (SLPM-65967), as expected' % got)
        return True
    say('  SHA-1 %s does not match the known image (%s).' % (got, iso_sha1))
    if not files:
        raise SystemExit('No list of the disc\'s files to check it further (%s); stopping.' % MANIFEST)
    bad = [p for p, (sha, size) in files.items()
           if p not in img.iso or img.iso[p]['size'] != size or extent_sha1(img, img.iso[p]['lba'], size) != sha]
    if bad:
        raise SystemExit('  %d of its files differ from SLPM-65967 (e.g. %s): not this game, or a modified copy.'
                         % (len(bad), ', '.join(bad[:3])))
    say('  Every file matches SLPM-65967, so it is the same game in another layout.')
    if not force:
        raise SystemExit('  The BPS patch would not apply to it; rerun with --force to build from it anyway.')
    return False


# ---------------------------------------------------------------------------------------------------- the build

def elf_patched(data, patches):
    """SLPM_659.67 with patches [(vaddr, old, new, why)] applied (bytes), or None when there are none."""
    if not patches:
        return None
    data = bytearray(data)
    phoff, phentsize, phnum = u32(data, 28), u16(data, 42), u16(data, 44)
    loads = []
    for i in range(phnum):
        p_type, p_offset, p_vaddr, _, p_filesz = struct.unpack_from('<IIIII', data, phoff + i * phentsize)
        if p_type == 1:
            loads.append((p_vaddr, p_offset, p_filesz))
    for addr, old, new, _ in patches:
        off = next((po + addr - pv for pv, po, n in loads if pv <= addr and addr + len(new) <= pv + n), None)
        if off is None or len(old) != len(new):
            raise SystemExit('ELF patch at 0x%x: outside the program, or old and new sizes differ' % addr)
        if data[off:off + len(old)] != old:
            raise SystemExit('ELF patch at 0x%x: the bytes there are not the expected ones' % addr)
        data[off:off + len(new)] = new
    return bytes(data)


def unpack_build(build):
    """Unpacks every NAME.xz in the build folder to NAME (unless NAME is already newer)."""
    for dirpath, _, names in os.walk(build):
        for name in sorted(names):
            if not name.lower().endswith('.xz'):
                continue
            packed = os.path.join(dirpath, name)
            target = packed[:-3]
            if os.path.exists(target) and os.path.getmtime(target) >= os.path.getmtime(packed):
                continue
            say('Unpacking %s...' % os.path.relpath(packed, build))
            part = target + '.part'
            with lzma.open(packed, 'rb') as f, open(part, 'wb') as o:
                shutil.copyfileobj(f, o, 1 << 22)
            os.replace(part, target)


def burn_movies(img, build, work, position):
    """[(disc path, local file)]: the subtitled movies, burned into copies in work (pssburn.py)."""
    sub_dir = os.path.join(build, 'SUBTITLES')
    by_upper = {p.upper(): p for p in img.iso}
    font = os.path.join(sub_dir, 'font.ttf')
    out = []
    names = []
    for dirpath, _, files in os.walk(sub_dir):
        for name in sorted(files):
            if name.lower().endswith('.srt'):
                rel = os.path.relpath(os.path.join(dirpath, name), sub_dir)[:-4].replace(os.sep, '/')
                names.append(rel)
    if not names:
        raise SystemExit('%s has no subtitles; add lang/<code>/movies/*.srt and run tools/lang/build.py' % sub_dir)
    for n, rel in enumerate(sorted(names), 1):
        disc = by_upper.get(('MOVIE/%s.PSS' % rel).upper())
        if disc is None:
            say('  no movie MOVIE/%s.PSS on the disc; its subtitles are left out' % rel)
            continue
        say('  Movie subtitles %d/%d: %s' % (n, len(names), disc))
        rec = img.iso[disc]
        src = os.path.join(work, 'src.PSS')
        dst = os.path.join(work, rel.replace('/', '_') + '.PSS')
        with open(src, 'wb') as f:
            img.f.seek(rec['lba'] * SECTOR)
            left = rec['size']
            while left:
                b = img.f.read(min(left, 1 << 24))
                f.write(b)
                left -= len(b)
        pssburn.burn(src, os.path.join(sub_dir, *(rel + '.srt').split('/')), dst,
                     font if os.path.isfile(font) else None, position, work=os.path.join(work, 'tmp'))
        out.append((disc, dst))
    if os.path.exists(os.path.join(work, 'src.PSS')):
        os.remove(os.path.join(work, 'src.PSS'))
    return out


def gather(img, build):
    """[(disc path, local file or bytes)] to put on the disc, and [paths] in the build that are not disc files."""
    by_upper = {p.upper(): p for p in img.iso}
    changes, skipped = [], []
    for dirpath, _, names in os.walk(build):
        for name in sorted(names):
            if name.lower().endswith('.xz'):  # unpacked by unpack_build()
                continue
            local = os.path.join(dirpath, name)
            rel = os.path.relpath(local, build).replace(os.sep, '/')
            if rel.upper().startswith('SUBTITLES/'):  # the PC's movie subtitles; burn_movies() for the disc
                continue
            disc = by_upper.get(rel.upper())
            if disc is None or disc == ELF_NAME:  # the ELF is changed only by patches, below
                skipped.append(rel)
            else:
                changes.append((disc, local))
    changes.sort()
    if not changes:
        raise SystemExit('%s has no disc files; run tools/lang/build.py first' % build)
    patches = ELF_PATCHES + codepatch.elf_patches(build)
    elf = img.iso.get(ELF_NAME)
    if patches and not elf:
        raise SystemExit('the image has no %s to patch' % ELF_NAME)
    if patches:
        img.f.seek(elf['lba'] * SECTOR)
        changes.append((ELF_NAME, elf_patched(img.f.read(elf['size']), patches)))
        for why in dict.fromkeys(w for *_, w in patches):
            say('  ELF patch: %s (%d words)' % (why, sum(1 for *_, w in patches if w == why)))
    return changes, skipped


def missing_parts(build, lang_dir):
    """Translated files a full build has that this build folder lacks, each with a hint why: [(disc path, why)].
    make_en_iso puts on the disc whatever the folder holds, so a build made from only some catalogs (or none of the
    menu pictures) still makes a working image, just a mostly Japanese one."""
    try:
        import catalog  # tools/lang; only the patch tool's --apply runs without it
    except ImportError:
        return []
    have, newest = set(), 0
    for dirpath, _, names in os.walk(build):
        for name in names:
            newest = max(newest, os.path.getmtime(os.path.join(dirpath, name)))
            have.add(os.path.relpath(os.path.join(dirpath, name), build).replace(os.sep, '/').upper())
    out = []
    for domain, archives in catalog.DOMAINS.items():
        po = os.path.join(lang_dir, domain + '.po')
        for archive in archives:
            if ('JAPPACK/' + archive).upper() not in have:
                why = ('no %s' % po) if not os.path.exists(po) else \
                    ('%s.po is newer than the build; run build.py again' % domain
                     if os.path.getmtime(po) > newest
                     else 'nothing translated in %s.po, or build.py not run since' % domain)
                out.append(('JAPPACK/' + archive, why))
    if os.path.exists(os.path.join(lang_dir, 'images.json')) and 'JAPPACK/UI/MAP.STR' not in have:
        out.append(('JAPPACK/UI/MAP.STR', 'menu pictures not redrawn: build.py needs Pillow and numpy'))
    if have and 'RESOURCE/FONT/JAPFONT.XBF' not in have:
        out.append(('RESOURCE/FONT/JAPFONT.XBF', 'the font build.py writes is missing; run build.py again'))
    return out


def warn_missing(missing):
    if missing:
        say('WARNING: the build folder has only part of the translation; these stay Japanese on the image:')
        for path, why in missing:
            say('  %-28s %s' % (path, why))


def content(src):
    if isinstance(src, bytes):
        return src
    with open(src, 'rb') as f:
        return f.read()


def plan(img, changes):
    """Where each changed file goes: [(path, src, size, new lba, in place?)], first sector after the data, and the
    image's new sector count."""
    # The end of the data: past the last file, directory and UDF descriptor. A UDF anchor in the last sector is
    # rewritten at the new end.
    end = img.volume_sectors
    if img.udf and img.volume_sectors - 1 in img.anchors:
        end = img.volume_sectors - 1
    used = max([f['lba'] + sectors(f['size']) for f in img.iso.values()] +
               [lba + sectors(size) for lba, size in img.iso_dirs])
    if used > end:
        raise SystemExit('a file runs past the end of the volume')
    out, nxt = [], end
    for path, src in changes:
        size = len(src) if isinstance(src, bytes) else os.path.getsize(src)
        old = img.iso[path]
        if sectors(size) <= sectors(old['size']):
            out.append((path, src, size, old['lba'], True))
        else:
            out.append((path, src, size, nxt, False))
            nxt += sectors(size)
    total = nxt + (1 if img.udf and img.volume_sectors - 1 in img.anchors else 0)
    if img.udf and img.volume_sectors - 257 in img.anchors and total != img.volume_sectors:
        raise SystemExit('UDF anchor at N-257 is not handled')
    return out, end, total


def both32(v):
    return struct.pack('<I', v) + struct.pack('>I', v)


def build_image(src_path, out_path, img, layout, total):
    say('Copying the image to %s...' % out_path)
    tmp = out_path + '.part'
    shutil.copyfile(src_path, tmp)
    with open(tmp, 'r+b') as f:
        for path, src, size, lba, in_place in layout:
            old = img.iso[path]
            data = content(src)
            span = sectors(old['size']) if in_place else sectors(size)
            f.seek(lba * SECTOR)
            f.write(data + bytes(span * SECTOR - len(data)))  # zero to the end of its sectors, as on the disc
            say('  %-28s %10d -> %10d bytes  %s' % (path, old['size'], size,
                                                    'in place' if in_place else 'moved to sector %d' % lba))
            # ISO 9660 directory record: extent and size, both byte orders
            f.seek(old['rec'] + 2)
            f.write(both32(lba) + both32(size))
            # UDF file entry
            if img.udf is not None:
                fe_sector = img.udf[path]['fe']
                fe = bytearray(img.sec(fe_sector))
                l_ea, l_ad, kind = u32(fe, 168), u32(fe, 172), u16(fe, 34) & 7
                old_ads = fe[176 + l_ea:176 + l_ea + l_ad]
                ads, left, pos = b'', size, lba - img.partition_start
                while left:
                    n = min(left, UDF_MAX_EXTENT)
                    if kind == 0:
                        ads += struct.pack('<II', n, pos)
                    else:  # long_ad: keep the partition reference of the old one
                        ads += struct.pack('<II', n, pos) + bytes(old_ads[8:16])
                    pos += sectors(n)
                    left -= n
                if 176 + l_ea + len(ads) > SECTOR:
                    raise SystemExit('%s: too many UDF extents' % path)
                fe[176 + l_ea:] = ads + bytes(SECTOR - 176 - l_ea - len(ads))
                struct.pack_into('<I', fe, 172, len(ads))
                struct.pack_into('<Q', fe, 56, size)
                struct.pack_into('<Q', fe, 64, sectors(size))
                struct.pack_into('<H', fe, 10, 176 + l_ea + len(ads) - 16)
                udf_retag(fe)
                f.seek(fe_sector * SECTOR)
                f.write(fe)
        # volume size
        f.seek(16 * SECTOR + 80)
        f.write(both32(total))
        if img.udf is not None:
            new_len = total - 1 - img.partition_start if img.volume_sectors - 1 in img.anchors else \
                img.partition_length + total - img.volume_sectors
            for s in img.partition_descs:
                d = bytearray(img.sec(s))
                struct.pack_into('<I', d, 192, new_len)
                udf_retag(d)
                f.seek(s * SECTOR)
                f.write(d)
            if img.lvid is not None:
                d = bytearray(img.sec(img.lvid))
                if udf_tag_ok(d, 9) and u32(d, 72) >= 1:
                    struct.pack_into('<I', d, 80 + 4 * u32(d, 72), new_len)  # size table, after the free space table
                    udf_retag(d)
                    f.seek(img.lvid * SECTOR)
                    f.write(d)
            if img.volume_sectors - 1 in img.anchors:
                d = bytearray(img.sec(256))
                udf_retag(d, total - 1)
                f.seek((total - 1) * SECTOR)
                f.write(d)
        f.truncate(total * SECTOR)
    os.replace(tmp, out_path)


# ---------------------------------------------------------------------------------------------------- verification

def verify(orig_path, out_path, layout):
    """The new image read back through both file systems: changed files are the new ones, every other file is
    byte-identical to the original."""
    say('Verifying %s...' % out_path)
    a, b = Image(orig_path), Image(out_path)
    changed = {p: (src, size) for p, src, size, _, _ in layout}
    problems = []
    if set(a.iso) != set(b.iso):
        problems.append('the file list changed')
    if b.udf is not None and set(b.udf) != set(b.iso):
        problems.append('UDF and ISO 9660 list different files')
    for path, rec in b.iso.items():
        if b.udf is not None:
            u = b.udf.get(path)
            if not u or u['size'] != rec['size'] or u['extents'][:1] != (
                    [(min(rec['size'], UDF_MAX_EXTENT), rec['lba'] - b.partition_start)] if rec['size'] else []):
                problems.append('%s: UDF entry does not match ISO 9660' % path)
        if (rec['lba'] + sectors(rec['size'])) > b.volume_sectors or b.volume_sectors * SECTOR != b.size:
            problems.append('%s: past the end of the volume' % path)
        got = extent_sha1(b, rec['lba'], rec['size'])
        if path in changed:
            src, size = changed[path]
            want = hashlib.sha1(src).hexdigest() if isinstance(src, bytes) else file_sha1(src)
        else:
            want = extent_sha1(a, a.iso[path]['lba'], a.iso[path]['size'])
        if got != want:
            problems.append('%s: contents differ' % path)
    a.close()
    b.close()
    if problems:
        raise SystemExit('Verification failed:\n  ' + '\n  '.join(problems))
    say('  %d files: %d replaced, %d byte-identical to the original; ISO 9660 and UDF agree'
        % (len(b.iso), len(changed), len(b.iso) - len(changed)))


# ---------------------------------------------------------------------------------------------------- BPS patches
# Format: https://github.com/blakesmith/rombp/blob/master/docs/bps_spec.md ("BPS1", sizes, actions, three CRC-32s).

def varint(n):
    out = bytearray()
    while True:
        x = n & 0x7F
        n >>= 7
        if n == 0:
            out.append(0x80 | x)
            return bytes(out)
        out.append(x)
        n -= 1


class BpsWriter:
    def __init__(self, path, source_size, target_size, metadata):
        self.f = open(path, 'wb')
        self.crc = 0
        self.out = 0          # target bytes so far
        self.src_rel = 0      # BPS sourceRelativeOffset
        self.literal = 0      # target bytes sent as data (not copied from the source)
        self.put(b'BPS1' + varint(source_size) + varint(target_size) + varint(len(metadata)) + metadata)

    def put(self, b):
        self.crc = zlib.crc32(b, self.crc)
        self.f.write(b)

    def source(self, src, n):
        """n bytes copied from source offset src."""
        if n <= 0:
            return
        if src == self.out:
            self.put(varint((n - 1) << 2 | 0))
        else:
            d = src - self.src_rel
            self.put(varint((n - 1) << 2 | 2) + varint(abs(d) << 1 | (d < 0)))
            self.src_rel = src + n
        self.out += n

    def data(self, b):
        if b:
            self.put(varint((len(b) - 1) << 2 | 1) + b)
            self.out += len(b)
            self.literal += len(b)

    def close(self, source_crc, target_crc):
        self.put(struct.pack('<II', source_crc, target_crc))
        self.f.write(struct.pack('<I', self.crc))
        self.f.close()


def common_length(s, a, s_end, t, b, t_end):
    n, k, step = min(s_end - a, t_end - b), 0, 4096
    while k < n:
        m = min(step, n - k)
        if s[a + k:a + k + m] == t[b + k:b + k + m]:
            k += m
            step = min(step * 2, 4 << 20)
        elif m > 64:
            step = m // 2
        else:
            x, y = s[a + k:a + k + m], t[b + k:b + k + m]
            i = 0
            while x[i] == y[i]:
                i += 1
            return k + i
    return k


def diff_region(w, s, s0, s1, t, t0, t1, block=32, min_match=24, window=1 << 20):
    """Encodes target[t0:t1] as copies from source[s0:s1] (its old place) plus new data."""
    a, b, lit = s0, t0, t0
    while b < t1:
        n = common_length(s, a, s1, t, b, t1) if a < s1 else 0
        if n >= min_match:
            w.data(bytes(t[lit:b]))
            w.source(a, n)
            a, b, lit = a + n, b + n, b + n
            continue
        # find the next place where the target continues something in the source, near the current place
        k, step, found = b + n + 1, 8, None
        while k + block <= t1:
            piece = t[k:k + block]
            for p in (a + (k - b), k + (s0 - t0)):  # the same shift as before, or the region's own
                if s0 <= p and p + block <= s1 and s[p:p + block] == piece:
                    found = p
                    break
            else:
                # Search near there, but not for runs of one byte (padding): they match anywhere and would pull
                # the search away from where the data really continues.
                if piece.count(piece[:1]) != block:
                    centre = a + (k - b)
                    p = s.find(piece, max(s0, centre - (window >> 4)), min(s1, centre + window))
                    found = p if p >= 0 else None
            if found is not None:
                break
            k += step
            step = min(step * 2, 512)
        if found is None:
            break
        while k > b and found > s0 and t[k - 1] == s[found - 1]:
            k -= 1
            found -= 1
        a, b = found, k
    w.data(bytes(t[lit:t1]))


def crc_file(m):
    crc, n = 0, len(m)
    for i in range(0, n, 16 << 20):
        crc = zlib.crc32(m[i:i + (16 << 20)], crc)
    return crc


def make_bps(orig_path, out_path, patch_path, img, layout, data_end, total, metadata):
    say('Writing the BPS patch %s...' % patch_path)
    with open(orig_path, 'rb') as fs, open(out_path, 'rb') as ft:
        s = mmap.mmap(fs.fileno(), 0, access=mmap.ACCESS_READ)
        t = mmap.mmap(ft.fileno(), 0, access=mmap.ACCESS_READ)
        w = BpsWriter(patch_path, len(s), len(t), metadata)
        # Up to the old end of the data the image is the original with a few sectors changed; past it come the
        # moved files, each made from its old copy.
        diff_region(w, s, 0, len(s), t, 0, data_end * SECTOR)
        for path, src, size, lba, in_place in sorted(layout, key=lambda x: x[3]):
            if in_place:
                continue
            old = img.iso[path]
            if w.out < lba * SECTOR:
                w.data(bytes(t[w.out:lba * SECTOR]))
            diff_region(w, s, old['lba'] * SECTOR, old['lba'] * SECTOR + old['size'], t, lba * SECTOR,
                        lba * SECTOR + sectors(size) * SECTOR)
        w.data(bytes(t[w.out:]))  # the closing UDF anchor
        if w.out != len(t):
            raise SystemExit('internal error: the patch makes %d bytes, not %d' % (w.out, len(t)))
        w.close(crc_file(s), crc_file(t))
        s.close()
        t.close()
    say('  %d bytes; %d of them new data, the rest copies from the original image'
        % (os.path.getsize(patch_path), w.literal))


def read_varint(b, i):
    n, shift = 0, 1
    while True:
        x = b[i]
        i += 1
        n += (x & 0x7F) * shift
        if x & 0x80:
            return n, i
        shift <<= 7
        n += shift


def apply_bps(patch_path, source_path, target_path):
    p = open(patch_path, 'rb').read()
    if p[:4] != b'BPS1' or zlib.crc32(p[:-4]) != u32(p, len(p) - 4):
        raise SystemExit('%s: not a BPS patch, or damaged' % patch_path)
    i = 4
    src_size, i = read_varint(p, i)
    tgt_size, i = read_varint(p, i)
    meta_size, i = read_varint(p, i)
    meta = p[i:i + meta_size]
    i += meta_size
    src_crc, tgt_crc = struct.unpack_from('<II', p, len(p) - 12)
    if os.path.getsize(source_path) != src_size:
        raise SystemExit('%s is %d bytes; the patch is for an image of %d bytes'
                         % (source_path, os.path.getsize(source_path), src_size))
    if meta:
        try:
            info = json.loads(meta)
            say('Patch: %s' % info.get('title', ''))
        except ValueError:
            pass
    say('Checking %s...' % source_path)
    with open(source_path, 'rb') as fs:
        s = mmap.mmap(fs.fileno(), 0, access=mmap.ACCESS_READ)
        if crc_file(s) != src_crc:
            raise SystemExit('%s is not the image this patch is for (CRC-32 differs)' % source_path)
        say('Writing %s...' % target_path)
        tmp = target_path + '.part'
        out, src_rel, tgt_rel, crc = 0, 0, 0, 0
        with open(tmp, 'w+b') as ft:
            def emit(b):
                nonlocal out, crc
                ft.write(b)
                crc = zlib.crc32(b, crc)
                out += len(b)
            end = len(p) - 12
            while i < end:
                v, i = read_varint(p, i)
                kind, n = v & 3, (v >> 2) + 1
                if kind == 0:
                    start = out  # SourceRead: the source bytes at the same offset
                    for k in range(start, start + n, 16 << 20):
                        emit(s[k:min(k + (16 << 20), start + n)])
                elif kind == 1:
                    emit(p[i:i + n])
                    i += n
                else:
                    d, i = read_varint(p, i)
                    d = -(d >> 1) if d & 1 else d >> 1
                    if kind == 2:
                        src_rel += d
                        for k in range(0, n, 16 << 20):
                            emit(s[src_rel + k:src_rel + min(n, k + (16 << 20))])
                        src_rel += n
                    else:
                        tgt_rel += d
                        left = n
                        while left:  # may overlap what it writes (runs), so in pieces no longer than the distance
                            m = min(left, out - tgt_rel, 16 << 20)
                            ft.flush()
                            ft.seek(tgt_rel)
                            piece = ft.read(m)
                            ft.seek(0, 2)
                            emit(piece)
                            tgt_rel += m
                            left -= m
        s.close()
    if out != tgt_size or crc != tgt_crc:
        os.remove(tmp)
        raise SystemExit('The patched image is wrong (size or CRC-32); nothing written')
    os.replace(tmp, target_path)
    say('Done: %s' % target_path)


# ---------------------------------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('iso', nargs='*', help='the original image (with --apply: PATCH ORIGINAL OUT)')
    ap.add_argument('--apply', action='store_true', help='apply a BPS patch: PATCH.bps ORIGINAL.iso OUT.iso')
    ap.add_argument('--lang', default='en', help='language code under lang/ (default en)')
    ap.add_argument('--build', help='folder with the changed files (default lang/<code>/build)')
    ap.add_argument('--out', help='new image (default: next to the original, "... [<code>].iso")')
    ap.add_argument('--bps', help='also write a BPS patch from the original to the new image')
    ap.add_argument('--force', action='store_true', help='build even if the image is not the known dump '
                                                         '(every file must still match SLPM-65967)')
    ap.add_argument('--movie-subtitles', action='store_true',
                    help='draw the translation\'s movie subtitles into the movies (needs ffmpeg; cannot be turned '
                         'off on the PS2)')
    ap.add_argument('--subtitle-position', choices=('bottom', 'top'), default='bottom',
                    help='where --movie-subtitles puts the text (default bottom)')
    ap.add_argument('--no-verify', action='store_true', help='skip reading the new image back')
    ap.add_argument('--unpack', action='store_true', help='only unpack the build folder\'s .xz files (for the PC port '
                                                          'and Android) and stop')
    args = ap.parse_args()
    build = args.build or os.path.join(ROOT, 'lang', args.lang, 'build')

    if args.unpack:
        if not os.path.isdir(build):
            raise SystemExit('no folder %s' % build)
        unpack_build(build)
        say('Unpacked: %s is ready' % build)
        return

    if args.apply:
        if len(args.iso) != 3:
            ap.error('--apply takes PATCH.bps ORIGINAL.iso OUT.iso')
        apply_bps(*args.iso)
        return
    if len(args.iso) != 1:
        ap.error('one image')
    src = args.iso[0]
    unpack_build(build)
    out = args.out or os.path.join(os.path.dirname(os.path.abspath(src)),
                                   os.path.splitext(os.path.basename(src))[0] + ' [%s].iso' % args.lang)
    if os.path.abspath(out) == os.path.abspath(src):
        raise SystemExit('the new image must not replace the original')
    started = time.time()
    img = Image(src)
    if img.size != img.volume_sectors * SECTOR:
        raise SystemExit('%s: %d bytes, but its volume is %d sectors' % (src, img.size, img.volume_sectors))
    known = check_original(src, img, args.force)
    untranslated = missing_parts(build, os.path.join(ROOT, 'lang', args.lang))
    warn_missing(untranslated)
    changes, skipped = gather(img, build)
    for rel in skipped:
        say('  not a disc file, left out: %s%s' % (rel, ' (read for ELF patches)' if rel == codepatch.NAME else ''))
    work = None
    if args.movie_subtitles:
        work = os.path.splitext(os.path.abspath(out))[0] + '.movies'
        os.makedirs(work, exist_ok=True)
        changes = sorted(changes + burn_movies(img, build, work, args.subtitle_position),
                         key=lambda c: c[0])
    if img.udf is not None:
        missing = [p for p, _ in changes if p not in img.udf]
        if missing:
            raise SystemExit('UDF has no entry for %s' % ', '.join(missing))
    layout, data_end, total = plan(img, changes)
    build_image(src, out, img, layout, total)
    say('  %d sectors (%.2f GB), was %d' % (total, total * SECTOR / 1e9, img.volume_sectors))
    if not args.no_verify:
        verify(src, out, layout)
    say('  SHA-1 of the new image: %s' % file_sha1(out))
    if args.bps:
        if not known:
            say('Not writing a patch: it is made only from the known image.')
        else:
            meta = json.dumps({'title': 'Spectral Force Chronicle (SLPM-65967) translation: %s' % args.lang,
                               'source_sha1': ISO_SHA1,
                               'files': [p for p, *_ in layout]}, separators=(',', ':')).encode()
            make_bps(src, out, args.bps, img, layout, data_end, total, meta)
    img.close()
    if work:
        shutil.rmtree(work, ignore_errors=True)
    warn_missing(untranslated)
    say('Done in %.0f s: %s' % (time.time() - started, out))


if __name__ == '__main__':
    main()
