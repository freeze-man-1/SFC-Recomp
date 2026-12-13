#!/usr/bin/env python3
"""Write every VU1 program in the game ELF as a 16 KB micro memory image: extract_mpg.py ELF OUTDIR -> OUTDIR/NN.bin"""
import contextlib, io, os, struct, sys
elf, out = sys.argv[1], sys.argv[2]
sys.argv = ["scan_mpg.py", elf]
buf = io.StringIO()
space = {"__name__": "__main__"}
with contextlib.redirect_stdout(buf):
    exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "scan_mpg.py"), encoding="utf-8").read(), space)
blob, mpg = space["blob"], space["mpg"]
for n, (off, pairs, h, ends) in enumerate(space["rows"]):
    code, p = b"", off
    while len(code) < pairs * 8:
        while mpg(p) is None or mpg(p)[0] != len(code) // 8:
            p += 4
        k = mpg(p)[1]
        code += blob[p + 4:p + 4 + k * 8]
        p += 4 + k * 8
    assert space["fnv"](code) == h
    open(os.path.join(out, f"{n:02d}.bin"), "wb").write(code.ljust(0x4000, b"\0"))
