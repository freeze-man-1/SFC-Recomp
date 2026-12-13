#!/usr/bin/env -S python3 -P
"""Write overrides/clean: every leaf leaf.py can express, with the proof that no caller reads what it drops."""
import bisect, collections, csv, os, re, struct, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leaf
from leaf import I, REG, SCRATCH, No, ROOT, OUT, SEG, ELF, word
rows = list(csv.DictReader(open(ROOT + '/docs/function-census.csv', encoding="utf-8")))
fin = {int(r['Start'], 16): int(r['End'], 16) for r in csv.DictReader(open(ROOT + '/config/SLPM_659.67_functions.final.csv', encoding="utf-8"))}
F = {a: e for a, e in fin.items() if a < 0x310000}   # all guest functions
BR3 = {'beq', 'bne', 'beql', 'bnel'}
LOADS = {'lb', 'lh', 'lw', 'lbu', 'lhu', 'lwu', 'ld', 'lq'}; PART = {'ldl', 'ldr', 'lwl', 'lwr'}; STORES = {'sb', 'sh', 'sw', 'sd', 'sq', 'sdl', 'sdr', 'swl', 'swr'}
IMM = {'addi', 'addiu', 'slti', 'sltiu', 'andi', 'ori', 'xori', 'daddi', 'daddiu'}
SH = {'sll', 'srl', 'sra', 'dsll', 'dsrl', 'dsra', 'dsll32', 'dsrl32', 'dsra32'}
R3 = {'sllv', 'srlv', 'srav', 'dsllv', 'dsrlv', 'dsrav', 'add', 'addu', 'sub', 'subu', 'and', 'or', 'xor', 'nor', 'slt', 'sltu', 'dadd', 'daddu', 'dsub', 'dsubu'}
def usedef(i):
    """Registers read and surely written (unknown instructions: reads everything named, writes nothing for sure)."""
    n = i.n; rs, rt, rd = REG[i.rs], REG[i.rt], REG[i.rd]; fs, ft, fd = f'f{i.rd}', f'f{i.rt}', f'f{i.sa}'
    if i.w == 0 or n in ('sync', 'pref', 'cache', 'break', 'j', 'jal'): return (set() if n not in ('cache', 'pref') else {rs}), set()
    if n == 'syscall': return {'v1', 'a0', 'a1', 'a2', 'a3', 't0'}, set()
    if n == 'lui': return set(), {rt}
    if n in IMM: return {rs}, {rt}
    if n in SH: return {rt}, {rd}
    if n in R3: return ({rs, rt} if not (n in ('xor', 'subu', 'dsubu') and rs == rt) else set()), {rd}
    if n in ('movz', 'movn'): return {rs, rt, rd}, {rd}
    if n in ('mult', 'multu'): return {rs, rt}, {'hi', 'lo', rd}
    if n in ('div', 'divu'): return {rs, rt}, {'hi', 'lo'}
    if n == 'mfhi': return {'hi'}, {rd}
    if n == 'mflo': return {'lo'}, {rd}
    if n == 'mthi': return {rs}, {'hi'}
    if n == 'mtlo': return {rs}, {'lo'}
    if n in LOADS: return {rs}, {rt}
    if n in PART: return {rs, rt} if n not in ('ldr', 'lwr') else {rs, rt}, {rt}
    if n in STORES: return {rs, rt}, set()
    if n == 'lwc1': return {rs}, {ft}
    if n == 'swc1': return {rs, ft}, set()
    if n in ('lqc2', 'sqc2'): return {rs}, set()
    if n == 'mtc1': return {rt}, {fs}
    if n == 'mfc1': return {fs}, {rt}
    if n in ('cfc1', 'ctc1'): return {rt, 'fcc'}, ({rt} if n == 'cfc1' else set())
    if n in ('add.s', 'sub.s', 'mul.s', 'div.s', 'min.s', 'max.s'): return {fs, ft}, {fd}
    if n in ('mov.s', 'neg.s', 'abs.s', 'cvt.s.w', 'cvt.w.s'): return {fs}, {fd}
    if n == 'sqrt.s': return {ft}, {fd}
    if n[:2] == 'c.': return {fs, ft}, {'fcc'}
    if n.startswith('bc1'): return {'fcc'}, set()
    if n in BR3: return {rs, rt}, set()
    if i.branch or n in ('jr', 'jalr'): return {rs}, set()
    if n.startswith('fpu') or n == 'cop1?': return {fs, ft, fd}, set()
    return {rs, rt, rd, 'hi', 'lo'}, set()   # MMI, COP0, COP2
CALLER = frozenset(SCRATCH)
# EE kernel calls (number in v1) and how many of a0..a3 they read, from the kernel's C signatures; any other
# system call reads v1, a0-a3 and t0. Only used when the instruction just before the syscall loads v1.
SYSCALL_ARGS = {
    20: 1, 21: 1, 22: 1, 23: 1, -26: 1, -27: 1, -28: 1, -29: 1,    # (i)EnableIntc/DisableIntc/EnableDmac/DisableDmac(cause)
    16: 3, 17: 2, 18: 3, 19: 2,                                     # AddIntcHandler(cause, fn, next), RemoveIntcHandler(cause, id), Dmac likewise
    32: 1, 33: 1, 34: 2, 35: 0, 36: 0, 37: 1,                       # CreateThread(param), DeleteThread(id), StartThread(id, arg), ExitThread(), ExitDeleteThread(), TerminateThread(id)
    41: 2, 43: 1, 47: 0, 48: 2, 50: 0, 51: 1, 55: 1, 57: 1,         # ChangeThreadPriority(id, prio), RotateThreadReadyQueue(prio), GetThreadId(), ReferThreadStatus(id, info), SleepThread(), WakeupThread/SuspendThread/ResumeThread(id)
    62: 0, 64: 1, 65: 1, 66: 1, 68: 1, 69: 1, -67: 1, -70: 1, -72: 2,   # EndOfHeap(), CreateSema(param), DeleteSema/SignalSema/WaitSema/PollSema(id), iSignalSema/iPollSema(id), iReferSemaStatus(id, info)
}
class G:
    """One function's flow graph: per instruction (uses, defs, successors, call target)."""
    def __init__(s, a, e):
        s.a, s.e = a, e; s.ins = [I(x) for x in range(a, e, 4)]; s.ok = True; s.calls = set(); s.tails = set(); s.maywrite = set(); s.indirect = False
        s.nodes = []   # (use, def, kill-call, succ offsets, call)
        for k, i in enumerate(s.ins):
            u, d = usedef(i); s.maywrite |= d
            if i.n == 'syscall' and k and s.ins[k - 1].n == 'addiu' and s.ins[k - 1].rs == 0 and REG[s.ins[k - 1].rt] == 'v1' and s.ins[k - 1].imm in SYSCALL_ARGS:
                u = {'v1'} | {f'a{j}' for j in range(SYSCALL_ARGS[s.ins[k - 1].imm])}
            s.nodes.append((u - {'zero'}, d - {'zero'}))
    def inside(s, x): return s.a <= x < s.e
graphs, targets, taken = {}, collections.defaultdict(set), set()
for a, e in F.items():
    try: graphs[a] = G(a, e)
    except No: pass
# function addresses found as data, or built by lui + addiu/ori
starts = set(F); pointed = collections.defaultdict(set)  # every code address found as data or built in code, and where it was found
owner = sorted(F.items()); owner_at = [a for a, _ in owner]
def in_function(x):
    k = bisect.bisect(owner_at, x) - 1
    return k >= 0 and x < owner[k][1] and owner[k][0] in graphs
EXCEPT = range(0x3f3300, 0x3f34d0)  # .gcc_except_table: where exceptions are caught
def dword(at):
    for s in SEG:
        if s[2] <= at and at + 4 <= s[2] + s[4]: return struct.unpack_from('<I', ELF, s[1] + at - s[2])[0]
    return None
# DWARF unwind records (.eh_frame, kept in .data): length, distance back to its CIE (a record whose second word is 0), pc_begin, pc_range.
# pc_begin is where a compiled function starts; every other word of a record is unwind data, not a pointer.
UNWIND_START, UNWIND_DATA, UNWIND_END = {}, set(), set()   # UNWIND_END: where a described function ends
for p in range(0x313300, 0x3e2af0, 4):
    n, d = dword(p), dword(p + 4)
    if not n or n & 3 or not 12 <= n <= 0x400 or not d or d & 3 or d > 0x10000: continue
    c = p + 4 - d; cl = dword(c)
    if c < 0x313300 or dword(c + 4) != 0 or not cl or cl & 3 or cl > 0x100: continue
    pc, rng = dword(p + 8), dword(p + 12)
    if not (0x100000 <= pc < 0x30f6c0 and 0 < rng < 0x20000): continue
    UNWIND_START[pc] = p + 8; UNWIND_END.add(pc + rng); UNWIND_DATA |= set(range(p, p + 4 + n, 4)) | set(range(c, c + 4 + cl, 4))
NOT_POINTERS = {   # data words that only look like code addresses, with the proof
    0x3e3804: 'end of the string "FrameWork OneTimeInit!!": bytes "t!!\\0" of a string',
    0x3e3878: 'end of the string "Button State Init!!": bytes "t!!\\0" of a string',
    0x3e1a00: 'MIPS code kept in .data (lw a0,0x4778(v0); lui s1,0x8007; lw a1,4(sp); here sll v1,s0,2; lw s0... ): an instruction, not an address',
}
# a run of three or more code addresses in data, two of them known function starts: a table of functions
TABLE = set()
def _tables():
    for s in SEG:
        run = []
        for o in range(max(0, 0x313300 - s[2]), s[4] - 3, 4):   # data after the code
            at = s[2] + o; w = struct.unpack_from('<I', ELF, s[1] + o)[0]
            if 0x100000 <= w < 0x30f6c0 and not w & 3 and at not in UNWIND_DATA: run.append(w); continue
            if len(run) >= 3 and sum(x in starts for x in run) >= 2: TABLE.update(run)
            run = []
_tables()
SWITCH = set(leaf.switch_tables(F))   # jump-table entries leaf.switch() proves only their own computed jump reads
for s in SEG:
    for o in range(0, s[4] - 3, 4):
        w = struct.unpack_from('<I', ELF, s[1] + o)[0]; at = s[2] + o
        if w in starts: taken.add(w)
        if not 0x100000 <= w < 0x310000 or w & 3: continue
        kind = ('code' if at < 0x30f6c0 and in_function(at) else 'vu' if 0x30f6c0 <= at < 0x3132d0 or 0x3e2af0 <= at < 0x3e2bb0 else 'except' if at in EXCEPT
                else 'unwind' if UNWIND_START.get(w) == at else 'cfa' if at in UNWIND_DATA else 'known' if at in NOT_POINTERS else 'switch' if at in SWITCH else 'data')
        pointed[w].add(kind)
ARGS = {REG[k] for k in (0, 4, 5, 6, 7, 8, 9, 10, 11, 28, 29, 31)} | {f'f{k}' for k in range(12, 20)}
KEEP = {REG[k] for k in (*range(16, 24), 30)} | {f'f{k}' for k in range(20, 32)}
def no_entry(a, e, v):
    """Why nothing can start running at v, in the middle of this function: from there it gives back a frame it never took, or reads a register nobody has set (None: it might)."""
    work = [(v, frozenset(ARGS), 0)]; seen = set(); budget = 4000
    def step(i, d, sp):
        u, w = usedef(i)
        if i.n in ('sd', 'sq', 'swc1', 'sw') and i.rs == 29: u = u - KEEP   # saving it
        if i.n in ('sdl', 'sdr', 'swl', 'swr', 'lwl', 'lwr', 'ldl', 'ldr', 'movz', 'movn', 'sync', 'cache', 'pref', 'syscall', 'cfc1', 'ctc1') or (u >= {'hi', 'lo'}) or i.n == 'cop1?' or i.n.startswith('fpu'): u = set() # not sure: no evidence
        miss = u - d - {'zero', 'fcc'}
        if miss: raise No('reads ' + sorted(miss)[0])
        if i.n in ('addiu', 'daddiu') and i.rs == i.rt == 29: sp += i.imm
        elif 'sp' in w: return None
        return d | w, sp
    try:
        while work:
            x, d, sp = work.pop()
            if (x, d, sp) in seen: continue
            seen.add((x, d, sp)); budget -= 1
            if budget < 0: return None
            if not a <= x < e: continue
            i = I(x); r = step(i, d, sp)
            if r is None: continue
            d, sp = r
            if i.branch or i.n in ('j', 'jal', 'jr', 'jalr'):
                if x + 4 >= e: continue
                r = step(I(x + 4), d, sp)
                if r is None: continue
                d2, sp2 = r
                if i.n == 'jr':
                    if i.rs == 31 and sp2: raise No('gives back a frame')
                elif i.n == 'j': work.append((i.to, d2, sp2))
                elif i.n in ('jal', 'jalr'): work.append((x + 8, frozenset(set(d2) | {r for r in CALLER}), sp2))
                else:
                    work.append((i.to, d2, sp2)); likely = i.n.endswith('l') and i.n not in ('bltzal', 'bgezal')
                    work.append((x + 8, *((d, sp) if likely else (d2, sp2))))
            else: work.append((x + 4, d, sp))
    except No as w: return str(w)
    return None
THROWERS = {0x1d8f88, 0x1d85b0, 0x1d9168}   # __throw, __sjthrow, __rethrow
def _no_catch():
    """Exception landing pads can be ignored when no catch exists: then every throw ends in terminate, on the console too,
    and a clean function entered at a landing pad aborts (sfcBadResume), which is just as final. Proof, checked every run:
    the table holds only separators and code addresses inside C++ runtime functions (cleanups; a catch would add a typeinfo
    pointer), and only those runtime functions call a thrower."""
    rt = range(0x1d2350, 0x1fb650)   # C++ runtime and stream library
    words = [dword(x) for x in EXCEPT[::4]]
    if not all(w == 0xffffffff or (w in rt and in_function(w)) for w in words): return False
    callers = {f for t in THROWERS for f, n in targets.get(t, ())}
    return all(f in rt for f in callers)
NO_CATCH = None
def pointed_inside(a, e):
    global NO_CATCH
    if NO_CATCH is None: NO_CATCH = _no_catch()
    out = []
    for x in range(a + 4, e, 4):
        k = pointed.get(x, set()) - {'code', 'vu', 'cfa', 'known', 'switch'} - ({'except'} if NO_CATCH else set())   # instructions, vector unit code, unwind data and proven non-pointers are not pointers; nor landing pads when nothing catches
        if k and ('except' in k or no_entry(a, e, x) is None): out.append((x, k))
    return out
# Functions whose lui + ori/addiu values are proven numbers, not addresses.
NUMBERS = {
    0x124eb8: 'builds 33 values, all multiples of 100 (3,100,100 .. 3,206,100); next to 0x125430 and the same kind of table',
    0x125430: 'returns one of 79 values from a switch, all multiples of 100 (3,102,500 .. 3,320,400; 0x30e0e4 = 3,203,300); callers 0x125c80 and 0x1259d8 store them in a table',
}
REGNO = {r: k for k, r in enumerate(REG)}
def built(g):
    """Every (instruction, value) where lui + addiu/daddiu/ori may build value.
    The lui values a register may hold are followed along the flow (merged where paths meet, forgotten when it is
    written again or by a call); instructions the flow does not reach (jump-table targets) use the old straight-line rule."""
    def adds(i, h):
        if i.n in ('addiu', 'daddiu', 'ori'):
            for u in h.get(i.rs, ()): yield (u + (i.imm if i.n != 'ori' else i.uimm)) & 0xffffffff
    def after(i, h):
        h = dict(h)
        for r in usedef(i)[1]: h.pop(REGNO.get(r), None)
        if i.n == 'lui': h[i.rt] = frozenset({i.uimm << 16})
        return h
    def merge(m, y, h):   # True when m[y] grew
        old = m.get(y)
        if old is None: m[y] = h; return True
        new = dict(old)
        for r, v in h.items(): new[r] = old.get(r, frozenset()) | v
        if new == old: return False
        m[y] = new; return True
    ins = {i.a: i for i in g.ins}; work = [g.a]; at = {g.a: {}}; slots = {}   # state before an instruction; before a delay slot
    while work:
        x = work.pop(); i = ins.get(x)
        if i is None: continue
        h = after(i, at[x])
        if not (i.branch or i.n in ('j', 'jal', 'jalr', 'jr')):
            if x + 4 in ins and merge(at, x + 4, h): work.append(x + 4)
            continue
        if x + 4 not in ins: continue
        merge(slots, x + 4, h); h2 = after(ins[x + 4], h)   # the delay slot runs before the jump
        if i.n in ('jal', 'jalr'):   # the callee may change every scratch register
            h2 = {r: v for r, v in h2.items() if REG[r] not in SCRATCH}
        nxt = []
        if i.n in ('j',) or i.branch: nxt.append((i.to, h2))
        if i.n in ('jal', 'jalr') or (i.branch and not (i.n == 'beq' and i.rs == i.rt)): nxt.append((x + 8, h if i.likely else h2))
        for y, s in nxt:
            if y in ins and merge(at, y, s): work.append(y)
    for x, h in slots.items(): merge(at, x, h)
    hi = {}
    for i in g.ins:
        if i.a in at: yield from ((i, v) for v in adds(i, at[i.a]))
        elif i.n in ('addiu', 'daddiu', 'ori') and i.rs in hi: yield i, (hi[i.rs] + (i.imm if i.n != 'ori' else i.uimm)) & 0xffffffff
        if i.n == 'lui': hi[i.rt] = i.uimm << 16
for a, g in graphs.items():
    if a not in NUMBERS:
        for i, v in built(g):
            if v in starts: taken.add(v)
            if 0x100000 <= v < 0x310000: pointed[v].add('built')
    for i in g.ins:
        if i.n in ('jal', 'j') or i.branch:
            t = i.to
            if not g.inside(t): (g.calls if i.n == 'jal' else g.tails).add(t)
            targets[t].add((a, i.n))
        if i.n == 'jal' and g.inside(i.to): g.calls.add(i.to)
taken |= {0x1000a0}
hard = {int(r['address'], 16) for r in rows if r['tier'] not in ('lifted', 'clean')}

def ends(g):
    k = [i for i in g.ins]
    while k and k[-1].w == 0: k.pop()
    return any(i.n in ('jr', 'j') or (i.n == 'beq' and i.rs == i.rt) for i in (k + [None])[-3:-1] if i) or (k and k[-1].n in ('syscall', 'break', 'eret'))
def analyse():
    """livein(function) and, for every call site, what is read afterwards."""
    livein = {a: set() for a in graphs}; need = {a: set() for a in graphs}
    for a in graphs:
        if a in taken or a in hard: need[a] = {'v0', 'f0'}
    may = {a: set(g.maywrite) & CALLER for a, g in graphs.items()}
    ch = True
    while ch:
        ch = False
        for a, g in graphs.items():
            m = set(may[a])
            for t in g.calls | g.tails: m |= may.get(t, CALLER)
            if any(i.n == 'jalr' for i in g.ins): m |= CALLER
            if m != may[a]: may[a] = m; ch = True
    after = collections.defaultdict(set)   # callee -> registers read after a call to it (and who)
    who = collections.defaultdict(set)
    def flow(a):
        g = graphs[a]; n = len(g.ins); live = [set() for _ in range(n + 1)]; work = list(range(n - 1, -1, -1)); changed = True
        out_need = need[a]
        def tgt(x):   # live-in at a branch target
            if g.inside(x): return live[(x - g.a) // 4]
            t = x
            return (livein.get(t, set()) if t in graphs else set()) | (out_need - may.get(t, CALLER))
        table = any(i.n == 'jr' and i.rs != 31 for i in g.ins)
        alltargets = [(i.to - g.a) // 4 for i in g.ins if i.to and i.branch and g.inside(i.to)]
        while changed:
            changed = False
            for k in range(n - 1, -1, -1):
                i = g.ins[k]; u, d = g.nodes[k]
                if i.n in ('jr', 'jal', 'jalr', 'j') or i.branch:
                    ds = k + 1; du, dd = g.nodes[ds] if ds < n else (set(), set())
                    nxt = live[k + 2] if k + 2 <= n else set()
                    if i.n == 'jr' and i.rs == 31: o = set(out_need)
                    elif i.n == 'jr': o = set().union(*live)           # a jump table: anything live anywhere
                    elif i.n == 'jal' or (i.branch and 'al' in i.n and i.n.startswith(('bltz', 'bgez'))):
                        t = i.to; o = (livein.get(t, set())) | (nxt - may.get(t, CALLER))
                        for r in nxt & CALLER:
                            if r not in after[t]: after[t].add(r)
                            who[t, r].add(i.a)
                        if t in graphs:
                            x = nxt & {'v0', 'f0'}
                            if not x <= need[t]: need[t] |= x; flow.again = True
                    elif i.n == 'jalr': o = nxt - CALLER
                    elif i.n == 'j':
                        o = set(tgt(i.to))
                        if not g.inside(i.to) and i.to in graphs and not out_need <= need[i.to]: need[i.to] |= out_need; flow.again = True
                    else:
                        o = set(tgt(i.to))
                        if not g.inside(i.to) and i.to in graphs and not out_need <= need[i.to]: need[i.to] |= out_need; flow.again = True
                        if i.likely:
                            t = (o - dd) | du; o = t | nxt; v = o | u
                            if v - live[k]: live[k] |= v; changed = True
                            continue
                        o = o | nxt if not (i.n == 'beq' and i.rs == i.rt) else o
                    v = ((o - dd) | du)
                    v = (v - d) | u
                else:
                    nx = live[k + 1] if k + 1 < n else set().union(livein.get(g.e, set()), out_need)
                    v = (nx - d) | u
                if v - live[k]: live[k] |= v; changed = True
        return live[0]
    while True:
        flow.again = False; moved = False
        for a in graphs:
            l = flow(a)
            if l - livein[a]: livein[a] |= l; moved = True
        if not moved and not flow.again: break
    # a function that ends by jumping (or running on) into another one: what is read after it is read after the other one too
    jumps = {a: set(g.tails) | ({g.e} if not ends(g) else set()) for a, g in graphs.items()}
    moved = True
    while moved:
        moved = False
        for a, ts in jumps.items():
            for t in ts:
                if after[a] - after[t]: after[t] |= after[a]; moved = True
    return livein, need, after, who

AREAS = [(0x100000, 'game'), (0x1d2350, 'cpplib'), (0x1fb650, 'audio'), (0x1ff200, 'files'), (0x20da58, 'sdk'), (0x210e80, 'library_a'), (0x264e80, 'renderware'), (0x2bb024, 'library_b'), (0x2e0000, 'sdk'), (0x2ea560, 'movie'), (0x2ef008, 'cpplib'), (0x2f43a8, 'sdk')]
KEY = set('abs min max sqrt and or not xor'.split())
def main():
    livein, need, after, who = analyse()
    why, done, names = collections.Counter(), [], collections.Counter()
    # Hand ports in overrides/sfc_native.cpp match their originals (memory, result, cycles) and fall back to them, so clean callers may run a
    # clean version of the original instead (the game itself keeps the port: lift.py never installs these). Not the ones hand.h already has,
    # nor memmove, whose port charges a byte loop 4 cycles where generated code charges 32.
    port = {int(x, 16) for x in re.findall(r'^\s*\{0x([0-9A-F]{6,8})u, &native', open(ROOT + '/overrides/sfc_native.cpp', encoding="utf-8").read(), re.M)}
    port -= {int(h['address'], 16) for h in csv.DictReader(open(OUT + '/hand.tsv', encoding="utf-8"), delimiter='\t')} | {0x1dc174}
    L = [r for r in rows if (r['tier'] in ('lifted', 'clean') or (r['tier'] == 'hand' and int(r['address'], 16) in port)) and r['shape'][:1] in tuple('0123')]
    for r in L:
        a = int(r['address'], 16)
        n = re.sub(r'\W', '_', r['name']); n = f'Fn_{a:06x}' if re.match('FUN_|thunk_FUN', n) else n
        n = re.sub('__+', '_', n).strip('_'); names[n] += 1
        if names[n] > 1 or n in KEY or not n[0].isalpha(): n += f'_{a:06x}'
        r['clean'] = n
    def one(r):
        a = int(r['address'], 16)
        n = r['clean']
        want = need[a] if a in need else {'v0', 'f0'}
        try:
            inside = [t for t in targets if a < t < F[a] and any(x[0] != a for x in targets[t])]
            if inside: raise No('entered in the middle')
            if pointed_inside(a, F[a]): raise No('an address inside it is used as a pointer')
            probe, body = leaf.execute(a, F[a]); wr = probe.wrote
            if probe.partial: raise No('half an unaligned access')
            if any(word(x) for x in range(a, F[a], 4) if x not in probe.ins): raise No('another function follows inside it')
            w = want & wr
            public = a in taken
            rs = list(leaf.rets(body)); good = {x for x in w if all(z[1 if x == 'v0' else 2] is not None and z[1 if x == 'v0' else 2].kind != 'undef' for z in rs)}
            if probe.calls: w = {x for x in w if x in good or x in after.get(a, set())}   # what a call leaves behind is no result
            if len(w) == 2:   # reachable through a pointer and writes both: which is the result cannot be known here
                w2 = after.get(a, set()) & w
                if public or len(w2) != 1: raise No('v0 and f0 both possible results')
                w = w2
            ret = next(iter(w), None)
            d = leaf.clean(a, F[a], n, ret)
            dead = lambda d: len(re.findall(r'^\s*(?:g\.(?:s|u|f)\d+\(|if \(.*\) g\.[suf]\d+\(|unused)', d['text'], re.M))
            if ret is None: # nobody is seen using a result, but a value computed for nothing is one
                for r2 in ('v0', 'f0'):
                    if r2 not in wr: continue
                    try: d2 = leaf.clean(a, F[a], n, r2)
                    except No: continue
                    if dead(d2) < dead(d) or (not d['text'] and d2['text']): d, ret = d2, r2; break
            dropped = wr - ({ret} if ret else set())
            bad = dropped & after.get(a, set())
            if bad: raise No('a caller reads ' + ' '.join(sorted(bad)))
            d['dropped'] = dropped; d['want'] = ret; return d
        except No as x: r['why'] = str(x)
        except RecursionError: r['why'] = 'too deep'
    for h in csv.DictReader(open(OUT + '/hand.tsv', encoding="utf-8"), delimiter='\t'):   # hand-written clean functions (overrides/clean/hand.h) callers may use
        leaf.CALLEES[int(h['address'], 16)] = dict(name=h['name'], args=[tuple(x.split(':')) for x in h['args'].split(',')], ret=h['ret'], rt=h['rt'], mem=True, gp=False, wrote=set(h['wrote'].split(',')))
    todo = L; level = 0; gone = []
    while True:
        new = [(r, one(r)) for r in todo]; got = [d for r, d in new if d]
        for d in got: d['level'] = level; leaf.CALLEES[d['a']] = dict(name=d['name'], args=d['args'], ret=d['ret'], rt=d['rt'], mem=d['mem'], gp=d['gp'], wrote=d['dropped'] | ({d['ret']} - {'-'}))
        done += got; gone += [r for r, d in new if not d and 'not clean' not in r['why']]; todo = [r for r, d in new if not d and 'not clean' in r['why']]; level += 1
        if not got: break
        print('level', level - 1, len(got))
    todo += gone
    why = collections.Counter(r['why'] for r in todo if r['shape'][0] in '01'); why2 = collections.Counter(r['why'] for r in todo if r['shape'][0] == '2' and 'not clean' not in r['why'])
    print('callers not clean:', why2.most_common(25))
    print('with pointer calls or jump tables:', collections.Counter(r['why'] for r in todo if r['shape'][0] == '3').most_common(12))
    os.makedirs(OUT, exist_ok=True)
    by = collections.defaultdict(list)
    for d in done: by[AREAS[bisect.bisect([x[0] for x in AREAS], d['a']) - 1][1] + (f"_{d['a'] >> 16:02x}" if d['a'] < 0x1d2350 else '')].append(d)
    idx = []
    wrote = {'memory.h', 'index.tsv', 'hand.h', 'hand.tsv'}
    head = {d['a']: area + '.h' for area, ds in by.items() for d in ds if not d['level']}
    up = [d for d in done if d['level']]
    if up:
        wrote.add('decl.h'); t = '// Generated by tools/native/leaves.py: clean functions that call others (calls_*.cpp).\n#pragma once\n#include "memory.h"\nnamespace sfc {\n' + ''.join(d['sig'] + ';\n' for d in sorted(up, key=lambda d: d['a'])) + '}\n'
        p = OUT + '/decl.h'
        if not os.path.exists(p) or open(p, encoding="utf-8").read() != t: open(p, 'w', encoding="utf-8").write(t)
    for area, ds in list(by.items()):
        ds[:] = sorted(ds, key=lambda d: d['a']); ups = [d for d in ds if d['level']]
        if not ups: continue
        ds[:] = [d for d in ds if not d['level']]
        o = ['// Generated by tools/native/leaves.py from the game executable: edit the generator or the names (config/function_labels.csv).', '#include "decl.h"'] + sorted({f'#include "{head[t]}"' for d in ups for t in d['calls'] if t in head}) + ['namespace sfc {']
        for d in ups:
            o += ['', f"// 0x{d['a']:06x}", d['sig'] + ' {' + (('\n' + d['text'] + '\n}') if d['text'] else '}')]
            idx.append('\t'.join([f"{d['a']:x}", d['name'], 'decl.h', d['ret'], d['rt'], '2' if d['gp'] else '1' if d['mem'] else '0', ','.join(f'{r}:{t}' for r, t in d['args']), ','.join(sorted(d['dropped'])), str(d['count'])]))
        wrote.add(f'calls_{area}.cpp'); t = '\n'.join(o) + '\n\n}\n'; p = f'{OUT}/calls_{area}.cpp'
        if not os.path.exists(p) or open(p, encoding="utf-8").read() != t: open(p, 'w', encoding="utf-8").write(t)
    for area, ds in by.items():
        if not ds: continue
        o = ['// Generated by tools/native/leaves.py from the game executable: edit the generator or the names (config/function_labels.csv).', '#pragma once', '#include "memory.h"', 'namespace sfc {']
        for d in ds:
            o += ['', f"// 0x{d['a']:06x}", 'inline ' + d['sig'] + ' {' + (('\n' + d['text'] + '\n}') if d['text'] else '}')]
            idx.append('\t'.join([f"{d['a']:x}", d['name'], area + '.h', d['ret'], d['rt'], '2' if d['gp'] else '1' if d['mem'] else '0', ','.join(f'{r}:{t}' for r, t in d['args']), ','.join(sorted(d['dropped'])), str(d['count'])]))
        wrote.add(area + '.h'); t = '\n'.join(o) + '\n\n}\n'; p = f'{OUT}/{area}.h'
        if not os.path.exists(p) or open(p, encoding="utf-8").read() != t: open(p, 'w', encoding="utf-8").write(t)
    open(OUT + '/index.tsv', 'w', encoding="utf-8").write('\n'.join(sorted(idx)) + '\n')
    for p in os.listdir(OUT):
        if p not in wrote: os.remove(f'{OUT}/{p}')
    print(len(done), 'of', len(L), 'clean;', sum(d['count'] for d in done), 'instructions;', why.most_common(40))
    return done
if __name__ == '__main__': main()
