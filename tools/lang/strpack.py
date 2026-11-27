"""Read and write the game's .STR archives (the files under JAPPACK/ and the other <LANG>PACK folders).

Layout (little-endian):
  0x00  24 bytes, zero
  0x18  u32 count
  0x1c  count entries, then the file data back to back. An entry is
          name   0x80 bytes, NUL-padded, Shift-JIS (e.g. \\RESOURCE\\UI\\TEXT\\UIWORD.TXT)
          offset u32, from the end of the entry table
          size   u32
          next   u32, only in the 0x8c-byte form: the next entry on the same lookup chain, -1 at the end
                 (SeekPackEntry follows it). The 0x88-byte form has no chain.
The data need not follow entry order (INGAME.STR, FXPRT.STR). Rewriting an archive keeps the entry order, the chain
values and the data order, so only data offsets and sizes change.
"""
import struct

HEADER = 0x1c
NAME = 0x80


class Pack:
    def __init__(self, stride, entries):
        self.stride = stride      # 0x88 or 0x8c
        self.entries = entries    # [[name, data, next or None, original offset]]

    def names(self):
        return [e[0] for e in self.entries]

    def get(self, name):
        for e in self.entries:
            if e[0].upper() == name.upper():
                return e[1]
        raise KeyError(name)

    def set(self, name, data):
        for e in self.entries:
            if e[0].upper() == name.upper():
                e[1] = data
                return
        raise KeyError(name)


def _stride(d, n):
    for st in (0x88, 0x8c):
        if all(d[HEADER + st * i:HEADER + st * i + 1] == b'\\' for i in range(n)):
            return st
    raise ValueError('unknown entry layout')


def read(path):
    d = open(path, 'rb').read()
    n = struct.unpack_from('<I', d, 0x18)[0]
    st = _stride(d, n)
    base = HEADER + st * n
    entries = []
    for i in range(n):
        p = HEADER + st * i
        name = d[p:p + NAME].split(b'\0')[0].decode('shift_jis')
        off, size = struct.unpack_from('<II', d, p + NAME)
        nxt = struct.unpack_from('<I', d, p + 0x88)[0] if st == 0x8c else None
        entries.append([name, d[base + off:base + off + size], nxt, off])
    return Pack(st, entries)


def write(path, pack):
    out = bytearray(HEADER)
    struct.pack_into('<I', out, 0x18, len(pack.entries))
    order = sorted(range(len(pack.entries)), key=lambda i: (pack.entries[i][3], i))
    offs = {}
    off = 0
    for i in order:
        offs[i] = off
        off += len(pack.entries[i][1])
    for i, (name, data, nxt, _) in enumerate(pack.entries):
        raw = name.encode('shift_jis')
        assert len(raw) < NAME, name
        out += raw.ljust(NAME, b'\0') + struct.pack('<II', offs[i], len(data))
        if pack.stride == 0x8c:
            out += struct.pack('<I', nxt)
    for i in order:
        out += pack.entries[i][1]
    open(path, 'wb').write(bytes(out))
