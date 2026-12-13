#!/usr/bin/env -S python3 -P
"""List functions that read bytes of their own stack frame which some path has not written: the only code that could notice that
clean functions (leaf.py) keep their locals out of the game's stack. Frames whose address is passed on are only checked up to then."""
import collections, csv, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leaf
from leaf import I, REG, ROOT
W = {'sb': 1, 'sh': 2, 'sw': 4, 'swc1': 4, 'sd': 8, 'sq': 16, 'sqc2': 16, 'lb': 1, 'lbu': 1, 'lh': 2, 'lhu': 2, 'lw': 4, 'lwu': 4, 'lwc1': 4, 'ld': 8, 'lq': 16, 'lqc2': 16}
def spans(i, o):
    n = i.n
    if n in W: return [(o, W[n])]
    if n in ('ldl', 'sdl'): return [(o & ~7, (o & 7) + 1)]
    if n in ('ldr', 'sdr'): return [(o, 8 - (o & 7))]
    if n in ('lwl', 'swl'): return [(o & ~3, (o & 3) + 1)]
    if n in ('lwr', 'swr'): return [(o, 4 - (o & 3))]
    return []
def check(a, e):
    ins = [I(p) for p in range(a, e, 4)]; first = 0; frame = None
    for i in ins:
        if i.n in ('addiu', 'daddiu') and i.rs == i.rt == 29 and i.imm < 0: frame = -i.imm; break
        if i.branch or i.n in ('jr', 'jal', 'j', 'jalr'): return None
    if not frame: return None
    esc = []   # lowest address handed out, wherever: those bytes may be written through a pointer
    for i in ins:
        if i.n in ('addiu', 'daddiu') and i.rs == 29 and i.rt != 29: esc.append(i.imm)
        elif i.n in ('daddu', 'addu') and 29 in (i.rs, i.rt) and i.rd not in (29,): esc.append(0)
        elif i.n in ('daddu', 'addu', 'subu') and i.rd == 29: return None
    n = len(ins); IN = [None] * (n + 1); IN[0] = frozenset(); todo = [0]; bad = {}
    def ex(k, S):
        i = ins[k]
        if i.rs == 29 and i.w >> 26 >= 26 and i.n in W or i.n in ('ldl', 'ldr', 'sdl', 'sdr', 'lwl', 'lwr', 'swl', 'swr') and i.rs == 29:
            for o, w in spans(i, i.imm):
                b = set(range(o, o + w))
                if i.n[0] == 's': S = S | b
                else:
                    m = [x for x in b if 0 <= x < frame and x not in S and not any(x >= q for q in esc)]
                    if m: bad[i.a] = (i.n, i.imm, REG[i.rt] if i.n[-2:] != 'c1' else f'f{i.rt}')
        return S
    def push(x, S):
        k = (x - a) // 4
        if not 0 <= k < n: return
        S2 = S if IN[k] is None else IN[k] & S
        if S2 != IN[k]: IN[k] = S2; todo.append(k)
    while todo:
        k = todo.pop(); S = IN[k]; i = ins[k]
        if i.n in ('jr', 'j', 'jal', 'jalr') or i.branch:
            D = ex(k + 1, S) if k + 1 < n else S
            if i.branch:
                if not (i.n == 'beq' and i.rs == i.rt): push(i.a + 8, S if i.likely else D)
                push(i.to, D)
            elif i.n in ('jal', 'jalr'): push(i.a + 8, D)
            elif i.n == 'j': push(i.to, D)
        else: push(i.a + 4, ex(k, S))
    # errors recorded with an early, smaller state stay valid only if they hold at the fixpoint
    bad.clear()
    for k in range(n):
        if IN[k] is not None:
            ex(k, IN[k])
            if (ins[k].n in ('jr', 'j', 'jal', 'jalr') or ins[k].branch) and k + 1 < n: ex(k + 1, IN[k])
    return bad
def main():
    names = {int(r['address'], 16): r for r in csv.DictReader(open(ROOT + '/docs/function-census.csv', encoding="utf-8")) if r['tier'] in ('lifted', 'clean', 'original')}
    fin = {int(r['Start'], 16): int(r['End'], 16) for r in csv.DictReader(open(ROOT + '/config/SLPM_659.67_functions.final.csv', encoding="utf-8"))}
    tot = 0; out = []
    for a, r in sorted(names.items()):
        if a not in fin or r['name'] == 'ps2_default': continue
        try: b = check(a, fin[a])
        except leaf.No: continue
        if b is None: continue
        tot += 1
        if b: out.append((a, r['name'], b))
    for a, n, b in out: print(f'0x{a:06x} {n}: ' + ', '.join(f'0x{p:x} {x[0]} {x[2]} {x[1]}(sp)' for p, x in sorted(b.items())[:6]) + (' ...' if len(b) > 6 else ''))
    print(len(out), 'of', tot, 'functions with a frame')
main()
