"""Read and write the game's bitmap font (RESOURCE/FONT/JAPFONT.XBF).

Layout (little-endian):
  0x00  "\\0FBX", u16 2, u16 1
  0x08  u32 glyph count
  0x0c  u32 table offset (0x20)
  0x10  u32 table size (count * 12)
  0x14  u32 data offset (table offset + table size)
  0x18  u32 data size
  0x1c  4 bytes kept as they are
  0x20  glyph records, sorted by code: u16 code, u8 advance width, u8 height (21), u8, u8, u16 bitmap size,
        u32 bitmap offset (from the data offset)
  then the bitmaps.
The font holds only the characters the game uses: full ASCII (proportional) and about 1,500 kana and kanji. It has
no accented Latin letters; a language that needs them adds glyphs here.
"""
import struct


class Font:
    def __init__(self, header, glyphs, data):
        self.header = header  # the first 0x20 bytes
        self.glyphs = glyphs  # {code: [width, height, b4, b5, bitmap size, bitmap offset]}
        self.data = bytearray(data)  # the bitmaps, kept in their original layout

    def width(self, ch):
        g = self.glyphs.get(ord(ch))
        return g[0] if g else None

    def add_alias(self, code, like):
        """Adds `code` drawn exactly like the existing character `like` (same bitmap and advance)."""
        self.glyphs[code] = list(self.glyphs[ord(like)])

    def add_bitmap(self, code, width, height, b4, b5, bitmap):
        """Adds a new glyph; its bitmap goes after the existing ones."""
        self.glyphs[code] = [width, height, b4, b5, len(bitmap), len(self.data)]
        self.data += bitmap


def read(path):
    d = open(path, 'rb').read()
    n, toff, tsize, doff, dsize = struct.unpack_from('<5I', d, 8)
    glyphs = {}
    for i in range(n):
        code, w, h, b4, b5, size, off = struct.unpack_from('<HBBBBHI', d, toff + 12 * i)
        glyphs[code] = [w, h, b4, b5, size, off]
    return Font(d[:0x20], glyphs, d[doff:doff + dsize])


def write(path, font):
    table = bytearray()
    for c in sorted(font.glyphs):
        w, h, b4, b5, size, off = font.glyphs[c]
        table += struct.pack('<HBBBBHI', c, w, h, b4, b5, size, off)
    head = bytearray(font.header)
    struct.pack_into('<5I', head, 8, len(font.glyphs), 0x20, len(table), 0x20 + len(table), len(font.data))
    open(path, 'wb').write(bytes(head + table + font.data))
