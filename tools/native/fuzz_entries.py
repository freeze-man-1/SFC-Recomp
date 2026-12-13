#!/usr/bin/env python3
"""Test variants that can be entered at every instruction: fuzz_entries.py <missing.txt> <new dir>.
A copy (links) of recomp/output in which the functions listed in missing.txt have a label and a switch case at each instruction
that is not in a delay slot. Lifting and comparing the copy covers code that no input of the whole function can reach."""
import os, re, sys
src = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'recomp', 'output'); src = os.path.realpath(src)
want = {int(l.split()[0], 16) for l in open(sys.argv[1], encoding="utf-8")}; new = sys.argv[2]; os.makedirs(new); n = k = 0
for f in os.listdir(src):
    m = re.search(r'_0x([0-9a-f]+)\.cpp$', f)
    if not m or f.startswith('entry_') or int(m[1], 16) not in want: os.symlink(f'{src}/{f}', f'{new}/{f}'); continue
    out, add, t = [], [], open(f'{src}/{f}', encoding="utf-8").read(); have = set(re.findall(r'^label_([0-9a-f]+):', t, re.M)); inside = False
    for l in t.split('\n'):
        x = re.match(r'    // 0x([0-9a-f]+): ', l)
        if x and inside and '(Delay Slot)' not in l and x[1] not in have: have.add(x[1]); add.append(x[1]); out.append(f'label_{x[1]}:')
        if re.match(r'    ctx->pc = 0x', l): inside = True
        out.append(l)
    t = '\n'.join(out); cases = ''.join(f'        case 0x{a}u: goto label_{a};\n' for a in add)
    if re.search(r'^    switch \(ctx->pc\) \{\n', t, re.M): t = re.sub(r'^    switch \(ctx->pc\) \{\n', lambda q: q[0] + cases, t, count=1, flags=re.M)
    else: t = re.sub(r'^(    ctx->pc = 0x[0-9a-f]+u;\n)', lambda q: '    switch (ctx->pc) {\n' + cases + '        default: break;\n    }\n\n' + q[0], t, count=1, flags=re.M)
    open(f'{new}/{f}', 'w', encoding="utf-8").write(t); n += 1; k += len(add)
print(n, 'functions,', k, 'entries added')
