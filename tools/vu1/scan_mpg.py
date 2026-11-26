#!/usr/bin/env python3
"""List VU1 microprograms embedded in the game ELF as VIF MPG chains.

Usage: tools/vu1/scan_mpg.py [disc/SLPM_659.67]   -> Markdown table on stdout
A chain starts with an MPG whose load address is 0 and continues while the following
MPG (allowing for VIF NOPs) loads where the previous one ended. Hash = FNV-1a 64 of the
concatenated code, the same hash the runtime uses.
"""
import struct
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "disc/SLPM_659.67"
blob = open(path, "rb").read()


def fnv(data):
    h = 0xCBF29CE484222325
    for b in data:
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def mpg(at):
    if at + 4 > len(blob):
        return None
    code = struct.unpack_from("<I", blob, at)[0]
    if (code >> 24) & 0x7F != 0x4A or (code & 0xFFFF) >= 0x800:
        return None
    n = ((code >> 16) & 0xFF) or 256
    if at + 4 + n * 8 > len(blob):
        return None
    return code & 0xFFFF, n


rows, at, end_of_last = [], 0, 0
while at < len(blob) - 8:
    m = mpg(at)
    if not m or m[0] != 0:
        at += 4
        continue
    n = m[1]
    nops = sum((struct.unpack_from("<I", blob, at + 8 + i * 8)[0] & 0x07FFFFFF) == 0x2FF
               or struct.unpack_from("<I", blob, at + 4 + i * 8)[0] == 0x8000033C for i in range(n))
    ret = at >= 12 and struct.unpack_from("<3I", blob, at - 12)  # a called DMA chain: RET tag, then the MPG
    if nops < max(1, n // 5) and not (ret and ret[0] >> 28 == 6 and ret[0] & 0xFFFF and ret[1:] == (0, 0)):
        at += 4
        continue
    code, pairs, p = b"", 0, at
    while True:
        dest, n = mpg(p)
        code += blob[p + 4:p + 4 + n * 8]
        pairs += n
        p += 4 + n * 8
        for skip in range(0, 16, 4):  # VIF NOP padding
            nxt = mpg(p + skip)
            if nxt and nxt[0] == pairs and not any(blob[p:p + skip]):
                p += skip
                break
        else:
            break
    ends = sum((struct.unpack_from("<I", code, i * 8 + 4)[0] >> 30) & 1 and
               not struct.unpack_from("<I", code, i * 8 + 4)[0] >> 31 for i in range(pairs))
    rows.append((at, pairs, fnv(code), ends))
    at = p

print("| # | ELF file offset | Pairs | Bytes | Hash (FNV-1a 64) | E-bit pairs |")
print("|---|---|---|---|---|---|")
for i, (off, pairs, h, ends) in enumerate(rows):
    print(f"| {i} | 0x{off:06x} | {pairs} | {pairs * 8} | `{h:016x}` | {ends} |")
