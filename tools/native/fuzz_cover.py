#!/usr/bin/env python3
"""Share of the original functions' basic blocks that the fuzz inputs reached (fuzz_auto.sh with COVER=1)."""
import re, subprocess, sys
out = sys.argv[1]
seen = {int(l, 16) for k in __import__('glob').glob(out + '/cover[0-9]*.txt') for l in open(k, encoding="utf-8")}
want = {l.strip() for k in __import__('glob').glob(out + '/part.??') for l in open(k, encoding="utf-8")}
fn, per, call, miss, span = None, {}, False, {}, {}
for l in subprocess.Popen(['objdump', '-d', '--no-show-raw-insn', out + '/fuzz'], stdout=subprocess.PIPE, text=True).stdout:
    m = re.match(r'([0-9a-f]+) <(.*)>:', l)
    if m:
        n = re.match(r'_Z\d+(\w+?_0x[0-9a-f]+?)PhP12R5900Context', m[2])
        fn = n[1] if n and n[1] in want else None; call = False; continue
    if fn is None: continue
    if call:
        a = int(l.split(':')[0], 16); t = per.setdefault(fn, [0, 0]); t[1] += 1; t[0] += a in seen
        if a not in seen: miss.setdefault(fn, []).append(a)
    span.setdefault(fn, []).append(int(l.split(':')[0], 16)) if ':' in l else None
    call = 'call' in l and '__sanitizer_cov_trace_pc' in l
rows = sorted(per.items(), key=lambda x: x[1][0] / x[1][1])
open(out + '/cover_by_function.txt', 'w', encoding="utf-8").writelines(f'{100 * a // b:3d}% {a}/{b} {n}\n' for n, (a, b) in rows)
print(f"reached {sum(a for _, (a, b) in rows)} of {sum(b for _, (a, b) in rows)} blocks ({100 * sum(a for _, (a, b) in rows) / sum(b for _, (a, b) in rows):.1f}%); "
      f"{sum(a == b for _, (a, b) in rows)} of {len(rows)} functions completely, {sum(2 * a < b for _, (a, b) in rows)} less than half")
with open(out + '/missing.txt', 'w', encoding="utf-8") as f: # for the guided search: guest address, first and last host address, blocks not reached
    for n, m in miss.items(): f.write(f"{n.rsplit('_0x', 1)[1]} {min(span[n]):x} {max(span[n]):x} {len(m)} {' '.join(f'{x:x}' for x in m)}\n")
