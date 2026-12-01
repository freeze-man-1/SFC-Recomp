"""Read and write the game's RenderWare PS2 texture dictionaries (the .BMP files inside UI/MAP.STR, UI/BG.STR, ...).

A file is a texture dictionary chunk (0x16) holding texture-native chunks (0x15). Each texture native holds:
  struct   platform 'PS2', filter flags
  string   texture name, string mask name
  struct   { struct raster header (64 bytes), struct pixel data [+ palette] }
Raster header (little-endian): width, height, depth, raster format, TEX0 (u64), TEX1 (u64), MIPTBP1/2 (u64 each),
pixel bytes, palette bytes, GS bytes, sky mipmap value. Raster format bit 0x20000 means the pixel and palette data
each start with an 80-byte GIF upload packet; without it the pixels are bare.

Pixel layouts met in the game:
  32 bit  PSMCT32, RGBA with alpha 0..0x80
  16 bit  PSMCT16(S), 5:5:5 with a 1-bit alpha
   8 bit  PSMT8 uploaded as PSMCT32 (so the indices are stored swizzled), with a 256-colour PSMCT16(S) or PSMCT32
          palette in CSM1 order (entries 8..15 and 16..23 of every 32 are swapped)

Images are handed out as numpy RGBA arrays with alpha 0..255 (PS2 alpha 0x80 = 255). Writing back keeps every byte
outside the pixel and palette data, and keeps a pixel's stored value wherever its colour did not change, so a
texture written back unchanged is byte-identical.
"""
import struct

import numpy as np

TEXDICT, TEXNATIVE, STRUCT, STRING = 0x16, 0x15, 0x01, 0x02


def _chunks(d, o, end):
    while o < end:
        t, s, _ = struct.unpack_from('<III', d, o)
        yield t, o + 12, s
        o += 12 + s


class Texture:
    def __init__(self, data, names, hdr_off, px_off):
        self.data = data          # the whole file (bytearray, shared by the dictionary's textures)
        self.name, self.mask = names
        w, h, dep, fmt = struct.unpack_from('<IIII', data, hdr_off)
        self.w, self.h, self.depth, self.fmt = w, h, dep, fmt
        self.tex0, = struct.unpack_from('<Q', data, hdr_off + 16)
        px, pal = struct.unpack_from('<II', data, hdr_off + 48)
        head = 80 if fmt & 0x20000 else 0
        self.px = px_off + head
        self.pal = px_off + px + head
        self.pal_n = (pal - head) // (4 if self.cpsm == 0 else 2) if pal else 0

    @property
    def cpsm(self):
        return (self.tex0 >> 51) & 15

    # --- palette -------------------------------------------------------------------------------------------------
    def _csm1(self):
        i = np.arange(self.pal_n)
        return (i & ~0x18) | ((i & 8) << 1) | ((i & 16) >> 1) if self.pal_n == 256 else i

    def palette(self):
        n = self.pal_n
        if self.cpsm == 0:
            p = np.frombuffer(self.data, np.uint8, n * 4, self.pal).reshape(n, 4).copy()
            p[:, 3] = _a8(p[:, 3])
        else:
            p = _from16(np.frombuffer(self.data, '<u2', n, self.pal))
        return p[self._csm1()]

    # --- pixels --------------------------------------------------------------------------------------------------
    def _swz8(self):
        w, h = self.w, self.h
        y, x = np.mgrid[0:h, 0:w]
        block = (y & ~0xf) * w + (x & ~0xf) * 2
        swap = (((y + 2) >> 2) & 1) * 4
        py = (((y & ~3) >> 1) + (y & 1)) & 7
        col = py * w * 2 + ((x + swap) & 7) * 4
        byte = ((y >> 1) & 1) + ((x >> 2) & 2)
        return (block + col + byte).ravel()

    def indices(self):
        raw = np.frombuffer(self.data, np.uint8, self.w * self.h, self.px)
        return raw[self._swz8()].reshape(self.h, self.w)

    def rgba(self):
        w, h = self.w, self.h
        if self.depth == 32:
            a = np.frombuffer(self.data, np.uint8, w * h * 4, self.px).reshape(h, w, 4).copy()
            a[..., 3] = _a8(a[..., 3])
            return a
        if self.depth == 16:
            return _from16(np.frombuffer(self.data, '<u2', w * h, self.px)).reshape(h, w, 4)
        if self.depth == 8:
            return self.palette()[self.indices()]
        raise ValueError('%s: %d-bit textures are not handled' % (self.name, self.depth))

    def set_rgba(self, img):
        """Store img (h x w x 4, alpha 0..255). Unchanged pixels keep their stored value; changed pixels of a
        paletted texture take the nearest palette colour."""
        old = self.rgba()
        img = np.asarray(img, np.uint8)
        changed = (img != old).any(2)
        if not changed.any():
            return
        w, h = self.w, self.h
        if self.depth == 32:
            raw = np.frombuffer(self.data, np.uint8, w * h * 4, self.px).reshape(h, w, 4).copy()
            new = img.copy()
            new[..., 3] = _a7(new[..., 3])
            raw[changed] = new[changed]
            self.data[self.px:self.px + raw.size] = raw.tobytes()
        elif self.depth == 16:
            raw = np.frombuffer(self.data, '<u2', w * h, self.px).reshape(h, w).copy()
            raw[changed] = _to16(img[changed])
            self.data[self.px:self.px + raw.size * 2] = raw.astype('<u2').tobytes()
        elif self.depth == 8:
            pal = self.palette().astype(int)
            idx = self.indices().copy()
            want = img[changed].astype(int)
            dist = ((want[:, None, :] - pal[None, :, :]) ** 2).sum(2)
            idx[changed] = dist.argmin(1)
            raw = np.empty(w * h, np.uint8)
            raw[self._swz8()] = idx.ravel()
            self.data[self.px:self.px + raw.size] = raw.tobytes()


def _a8(a):
    """PS2 alpha (0..0x80) to 0..255."""
    return np.minimum(255, a.astype(int) * 2).astype(np.uint8)


def _a7(a):
    a = a.astype(int)
    return np.where(a == 255, 128, a >> 1).astype(np.uint8)


def _from16(v):
    v = v.astype(int)
    return np.stack([(v & 31) << 3, ((v >> 5) & 31) << 3, ((v >> 10) & 31) << 3,
                     np.where(v >> 15, 255, 0)], -1).astype(np.uint8)


def _to16(c):
    c = c.astype(int)
    return ((c[:, 0] >> 3) | ((c[:, 1] >> 3) << 5) | ((c[:, 2] >> 3) << 10) | ((c[:, 3] >= 128) << 15)).astype(
        np.uint16)


class Dictionary:
    def __init__(self, data):
        self.data = bytearray(data)
        self.textures = []
        d = self.data
        for t, o, s in _chunks(d, 0, len(d)):
            if t != TEXDICT:
                continue
            for t2, o2, s2 in _chunks(d, o, o + s):
                if t2 != TEXNATIVE:
                    continue
                sub = list(_chunks(d, o2, o2 + s2))
                names = [bytes(d[x:x + n]).split(b'\0')[0].decode('ascii') for tt, x, n in sub if tt == STRING]
                raster = [c for c in sub if c[0] == STRUCT][1]
                inner = list(_chunks(d, raster[1], raster[1] + raster[2]))
                self.textures.append(Texture(d, (names + ['', ''])[:2], inner[0][1], inner[1][1]))

    def get(self, name):
        for t in self.textures:
            if t.name.upper() == name.upper():
                return t
        raise KeyError(name)

    def bytes(self):
        return bytes(self.data)
