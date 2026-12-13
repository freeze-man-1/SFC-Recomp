#!/usr/bin/env -S python3 -P
"""Write config/function_splits.csv: functions the disassembler merged into the one before.

A start needs all of: something refers to it (its address is built in code, or it is the target of a jal from another
function), it is 8-aligned, the code before it has ended (jr ra, or a jump out, with its delay slot before it, so a start is never a delay slot; or an unwind record ends there), and no branch crosses it.
An address only found in data does not count (such words are often coincidences), unless it is the start of a DWARF unwind
record or sits in a table of three or more code addresses, two of them known starts.
fill_gaps.py reads the file. Rerun by hand only: rows are kept once written."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from leaves import *
OUTF = ROOT + '/config/function_splits.csv'
old = {int(r['Start'], 16): r for r in csv.DictReader(open(OUTF, encoding="utf-8"))} if os.path.exists(OUTF) else {}
new = dict(old); tally = collections.Counter(); left = []
for r in rows:
    a = int(r['address'], 16)
    if r['tier'] not in ('lifted', 'clean') or a not in graphs: continue
    g, e = graphs[a], F[a]
    for x in range(a + 8, e, 4):
        ev = set()
        if 'built' in pointed.get(x, ()): ev.add('built')
        if any(f != a and n == 'jal' for f, n in targets.get(x, ())): ev.add('jal')
        if 'unwind' in pointed.get(x, ()): ev.add('unwind')   # a DWARF unwind record starts a function here
        if x in TABLE: ev.add('table')   # listed in a table of functions
        if not ev: continue
        y = x - 4
        while y > a and word(y) == 0: y -= 4
        # the jump that ends the code before: at y - 4 with y its delay slot, or at y itself when its delay slot was a nop (skipped above);
        # never at x - 4, which would make x the delay slot (0x30e918 was split off that way: the frame pop of jr ra lost, sp drifted)
        k = y if (word(y) == 0x03e00008 or (word(y) >> 26) == 2) and y < x - 4 else y - 4
        ended = word(k) == 0x03e00008 or ((word(k) >> 26) == 2 and not a <= I(k).to < e)
        ended = ended or x in UNWIND_END   # an unwind record says the function before ends exactly here (e.g. after a call that never returns)
        cross = [i.a for i in g.ins if i.to and (i.branch or i.n == 'j') and a <= i.to < e and (i.a < x) != (i.to < x)]
        why = 'unaligned' if x & 7 else 'no end before it' if not ended else 'a branch crosses' if cross else 'padding' if word(x) == 0 else ''
        if why: left.append((hex(a), hex(x), sorted(ev), why)); tally[why] += 1; continue
        tally[' '.join(sorted(ev))] += 1
        new.setdefault(x, {'Start': f'0x{x:08X}', 'Inside': f'0x{a:08X}', 'Evidence': ' '.join(sorted(ev))})
with open(OUTF, 'w', newline='', encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=['Start', 'Inside', 'Evidence']); w.writeheader(); w.writerows(new[k] for k in sorted(new))
print(len(new), 'splits', dict(tally))
for l in left:
    if '-v' in sys.argv: print(*l)
