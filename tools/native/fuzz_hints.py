#!/usr/bin/env python3
"""Constants each function compares with or builds, so that the fuzz inputs take its branches: fuzz_hints.py <part files dir>."""
import glob, os, re, sys
out = sys.argv[1]; src = os.environ.get('RECOMP_DIR') or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'recomp', 'output')
own, calls, entry = {}, {}, set()
for part in [p for p in glob.glob(out + '/part.*') if re.fullmatch(r'part\.(clean\.)?[a-z]{2}', os.path.basename(p))]:   # clean functions are in part.clean.??
    for n in open(part, encoding="utf-8").read().split():
        a = int(n.rsplit('_0x', 1)[1], 16); hi, v = {}, set(); t = open(f'{src}/{n}.cpp', encoding="utf-8").read(); entry |= {(a, int(x, 16)) for x in re.findall(r'^ +case 0x([0-9a-f]+)u: goto label', t, re.M)}
        for op, args in re.findall(r'// 0x[0-9a-f]+: 0x[0-9a-f]+  (\w+)\s+([^\n(]*)', t):
            r = [x.strip() for x in args.split(',')]
            try: imm = int(r[-1], 0)
            except ValueError: continue
            if op == 'lui': hi[r[0]] = imm << 16; v.add(imm << 16)
            elif op in ('addiu', 'ori', 'daddiu') and len(r) == 3:
                if r[1] == '$zero': v |= {imm, imm + 1, imm - 1}
                elif r[1] in hi: v.add(hi[r[1]] | imm if op == 'ori' else hi[r[1]] + imm)
                elif r[1] not in ('$sp',): v |= {imm, -imm}
            elif op in ('slti', 'sltiu', 'andi', 'xori'): v |= {imm, imm - 1, imm + 1}
        own[a] = {x & 0xffffffff for x in v}; calls[a] = {int(x, 16) for x in re.findall(r'ctx, (0x[0-9A-F]+)u, 0x[0-9A-F]+u, 0x[0-9A-F]+u, PS2Runtime::GuestBranchKind::DirectCall', t)}
with open(out + '/hints.txt', 'w', encoding="utf-8") as f:
    for a, v in own.items():
        near = set().union(*[sorted(own.get(c, ()))[:16] for c in calls[a]]) if calls[a] else set()
        for x in sorted(v | set(sorted(near)[:64])): f.write(f'{a:x} {x:x}\n')
# every point a function can be entered at, also those only a thread switch inside it could use
have = {tuple(int(x, 16) for x in l.split()) for l in open(out + '/resume.txt', encoding="utf-8")}
with open(out + '/resume.txt', 'a', encoding="utf-8") as f: f.writelines(f'{a:x} {e:x}\n' for a, e in sorted(entry - have))
