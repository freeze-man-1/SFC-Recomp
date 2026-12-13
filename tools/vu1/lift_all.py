#!/usr/bin/env python3
"""Translate every VU1 program of the game: lift_all.py ELF OUTDIR. Writes OUTDIR/vu1_<name>.cpp and OUTDIR/program_list.inc."""
import os, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
here = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, here)
from program_names import NAMES
elf, out = sys.argv[1], sys.argv[2]
with tempfile.TemporaryDirectory() as tmp:
    subprocess.run([sys.executable, os.path.join(here, "extract_mpg.py"), elf, tmp], check=True)
    def lift(n):
        cpp = os.path.join(out, f"vu1_{NAMES[n]}.cpp")
        new = os.path.join(tmp, f"{n}.cpp")
        r = subprocess.run([sys.executable, os.path.join(here, "lift_vu1.py"), NAMES[n], os.path.join(tmp, f"{n:02d}.bin"), "0x0", new],
                           check=True, capture_output=True, text=True, encoding="utf-8").stdout
        assert "bad {}" in r, r
        text = open(new, encoding="utf-8").read()
        if not os.path.exists(cpp) or open(cpp, encoding="utf-8").read() != text: open(cpp, "w", encoding="utf-8").write(text)
    with ThreadPoolExecutor(8) as pool: list(pool.map(lift, sorted(NAMES)))
open(os.path.join(out, "program_list.inc"), "w", encoding="utf-8").write("".join(f"X({NAMES[n]})\n" for n in sorted(NAMES)))
