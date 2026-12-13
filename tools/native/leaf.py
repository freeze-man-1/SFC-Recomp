#!/usr/bin/env -S python3 -P
"""Turn leaf functions (no calls) into plain C++: overrides/clean/*.h and index.tsv (read by lift.py).

Each function is decoded from the game's executable and executed symbolically. What comes out has real parameters, types
and a return value, and keeps every memory access in order. Scratch registers the original leaves behind are dropped;
callers.py's whole-program pass (liveness() below) proves nobody reads them. tools/native/fuzz_auto.sh compares the result with the original.
"""
import bisect, collections, csv, os, re, struct, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')); OUT = os.environ.get('SFC_CLEAN_OUT') or ROOT + '/overrides/clean'
REG = 'zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 s0 s1 s2 s3 s4 s5 s6 s7 t8 t9 k0 k1 gp sp fp ra'.split()
INTARGS = [f'a{i}' for i in range(4)] + [f't{i}' for i in range(4)]; FLTARGS = [f'f{i}' for i in range(12, 20)]
SCRATCH = {'at', 'v0', 'v1', 't8', 't9', *(f'a{i}' for i in range(4)), *(f't{i}' for i in range(8)), *(f'f{i}' for i in range(20)), 'hi', 'lo', 'fcc'}
SAVED = {*(f's{i}' for i in range(8)), 'fp', 'ra', *(f'f{i}' for i in range(20, 32))}
CALLEES = {}  # clean functions so far: address -> index entry (functions that call only these can be clean too)
class No(Exception): pass
class Retry(Exception): pass

ELF = open(ROOT + '/iso/SLPM_659.67', 'rb').read()
_ph, _n = struct.unpack_from('<I', ELF, 28)[0], struct.unpack_from('<H', ELF, 44)[0]
SEG = [s for s in (struct.unpack_from('<8I', ELF, _ph + 32 * i) for i in range(_n)) if s[0] == 1]
def word(a):
    for s in SEG:
        if s[2] <= a < s[2] + s[4]: return struct.unpack_from('<I', ELF, s[1] + a - s[2])[0]
    raise No('outside the program')
def sx(v, n): return (v & ((1 << n) - 1)) - ((v >> (n - 1) & 1) << n)

# ---------------------------------------------------------------- decoding
SPECIAL = {0: 'sll', 2: 'srl', 3: 'sra', 4: 'sllv', 6: 'srlv', 7: 'srav', 8: 'jr', 9: 'jalr', 10: 'movz', 11: 'movn', 12: 'syscall', 13: 'break', 15: 'sync', 16: 'mfhi', 17: 'mthi', 18: 'mflo', 19: 'mtlo',
           20: 'dsllv', 22: 'dsrlv', 23: 'dsrav', 24: 'mult', 25: 'multu', 26: 'div', 27: 'divu', 32: 'add', 33: 'addu', 34: 'sub', 35: 'subu', 36: 'and', 37: 'or', 38: 'xor', 39: 'nor', 42: 'slt', 43: 'sltu', 44: 'dadd',
           45: 'daddu', 46: 'dsub', 47: 'dsubu', 56: 'dsll', 58: 'dsrl', 59: 'dsra', 60: 'dsll32', 62: 'dsrl32', 63: 'dsra32'}
OPS = {4: 'beq', 5: 'bne', 6: 'blez', 7: 'bgtz', 8: 'addi', 9: 'addiu', 10: 'slti', 11: 'sltiu', 12: 'andi', 13: 'ori', 14: 'xori', 15: 'lui', 20: 'beql', 21: 'bnel', 22: 'blezl', 23: 'bgtzl', 24: 'daddi', 25: 'daddiu',
       26: 'ldl', 27: 'ldr', 30: 'lq', 31: 'sq', 32: 'lb', 33: 'lh', 34: 'lwl', 35: 'lw', 36: 'lbu', 37: 'lhu', 38: 'lwr', 39: 'lwu', 40: 'sb', 41: 'sh', 42: 'swl', 43: 'sw', 44: 'sdl', 45: 'sdr', 46: 'swr', 47: 'cache',
       49: 'lwc1', 51: 'pref', 54: 'lqc2', 55: 'ld', 57: 'swc1', 62: 'sqc2', 63: 'sd'}
REGIMM = {0: 'bltz', 1: 'bgez', 2: 'bltzl', 3: 'bgezl', 16: 'bltzal', 17: 'bgezal', 18: 'bltzall', 19: 'bgezall'}
FPU = {0: 'add.s', 1: 'sub.s', 2: 'mul.s', 3: 'div.s', 4: 'sqrt.s', 5: 'abs.s', 6: 'mov.s', 7: 'neg.s', 36: 'cvt.w.s', 40: 'max.s', 41: 'min.s', 50: 'c.eq.s', 52: 'c.lt.s', 54: 'c.le.s', 48: 'c.f.s'}
class I:
    def __init__(s, a):
        w = s.w = word(a); s.a = a; s.rs, s.rt, s.rd, s.sa = w >> 21 & 31, w >> 16 & 31, w >> 11 & 31, w >> 6 & 31
        s.imm = sx(w, 16); s.uimm = w & 0xffff; op = w >> 26; s.to = None
        if op == 0: s.n = SPECIAL.get(w & 63, 'special%d' % (w & 63))
        elif op == 1: s.n = REGIMM.get(s.rt, 'regimm%d' % s.rt)
        elif op in (2, 3): s.n = 'j' if op == 2 else 'jal'; s.to = (a + 4 & 0xF0000000) | (w & 0x3FFFFFF) << 2
        elif op == 17:
            f = s.rs
            s.n = {0: 'mfc1', 2: 'cfc1', 4: 'mtc1', 6: 'ctc1'}.get(f) or (['bc1f', 'bc1t', 'bc1fl', 'bc1tl'][s.rt & 3] if f == 8 else FPU.get(w & 63, 'fpu%d' % (w & 63)) if f == 16 else 'cvt.s.w' if f == 20 and w & 63 == 32 else 'cop1?')
        else: s.n = OPS.get(op, 'op%d' % op)
        if s.n[0] == 'b' and s.n != 'break': s.to = a + 4 + s.imm * 4
        s.branch = s.n[0] == 'b' and s.n != 'break'; s.likely = s.branch and s.n[-1] == 'l' and s.n not in ('bltzal', 'bgezal')

def dest(i):
    """The integer register an instruction writes (0: none)."""
    if i.w >> 26 == 0: return i.rd if i.n not in ('jr', 'mult', 'multu', 'div', 'divu', 'mthi', 'mtlo', 'sync', 'syscall', 'break') else 0
    if i.n in ('jal',): return 31
    if i.branch or i.n in ('j', 'sb', 'sh', 'sw', 'sd', 'sq', 'sdl', 'sdr', 'swl', 'swr', 'swc1', 'sqc2', 'cache', 'pref', 'lwc1', 'lqc2'): return 0
    if i.w >> 26 == 17: return i.rt if i.n in ('mfc1', 'cfc1') else 0
    return i.rt
def switch(a):
    """The jump table a computed jump at a reads, as the compiler writes it:
         sltiu g, x, N; ...; beq g, zero, default; [delay]; lui b, hi; sll q, x, 2; addiu b, b, lo; addu t, q, b; lw r, 0(t); jr r
    Returns (sltiu address, sll address, lw address, table address, N), or raises No."""
    try: lw, ad, lo, sl, hi = (I(a - k) for k in (4, 8, 12, 16, 20))
    except No: raise No('computed jump')
    j = I(a)
    if not (lw.n == 'lw' and lw.rt == j.rs and lw.imm == 0 and ad.n == 'addu' and ad.rd == lw.rs and lo.n == 'addiu' and lo.rs == lo.rt
            and sl.n == 'sll' and sl.sa == 2 and hi.n == 'lui' and hi.rt == lo.rt and {ad.rs, ad.rt} == {sl.rd, lo.rt} and sl.rd != lo.rt and sl.rt != lo.rt):
        raise No('computed jump')
    x = sl.rt; base = (hi.uimm << 16) + lo.imm & 0xffffffff
    g = next((b for b in (I(a - 24), I(a - 28)) if b.n == 'beq' and b.rt == 0), None)
    if g is None: raise No('computed jump without a bound')
    for k in range(g.a - 4, g.a - 48, -4):   # the bound: the last write of g before the beq, with x unchanged since
        i = I(k)
        if i.branch or i.n in ('j', 'jal', 'jr', 'jalr'): break
        if dest(i) == g.rs:
            if i.n == 'sltiu' and i.rs == x and i.rt == g.rs != x and 0 < i.imm <= 1024:
                if any(dest(I(m)) == x for m in range(k + 4, sl.a, 4) if m != g.a): break
                return (k, sl.a, lw.a, base, i.imm)
            break
    raise No('computed jump without a bound')

def switch_tables(F):
    """Every jump-table word switch() proves, for functions F (start -> end): address -> the code address it holds."""
    out = {}
    for f, e in F.items():
        for x in range(f, e, 4):
            i = I(x)
            if i.n == 'jr' and i.rs != 31:
                try: _, _, _, tab, k = switch(x)
                except No: continue
                w = [word(tab + 4 * j) for j in range(k)]
                if all(f <= y < e for y in w): out.update({tab + 4 * j: y for j, y in enumerate(w)})
    return out

# ---------------------------------------------------------------- expressions
INTLIKE = {'i32', 'u8', 'u16', 'i8', 'i16', 'bool'}
CPP = {'i32': 'int', 'u32': 'uint32_t', 'i64': 'int64_t', 'f32': 'Real', 'bool': 'bool', 'u8': 'int', 'u16': 'int', 'i8': 'int', 'i16': 'int'}
class N:
    """kind: arg const undef un bin sel call load phi"""
    made = 0; seen = False; callee = None
    def __init__(s, kind, t, args=(), **k): s.kind, s.t, s.args, s.refs, s.name = kind, t, list(args), 0, None; s.__dict__.update(k); N.made += 1; s.id = N.made
def const(v): v = sx(v, 64); return N('const', 'i32' if -2**31 <= v < 2**31 else 'i64', v=v)
def iscon(n, v=None): return n.kind == 'const' and (v is None or n.v == v)
def as32(n):
    if n.kind == 'const': return const(sx(n.v, 32))
    if n.t in INTLIKE: return n
    if n.kind == 'un' and n.op in ('(int64_t)',) and n.args[0].t in INTLIKE: return n.args[0]
    return N('un', 'i32', [n], op='(int)')
def as64(n): return n if n.t == 'i64' else N('un', 'i64', [n], op='(int64_t)')
def asu32(n): return n if n.t == 'u32' else N('un', 'u32', [n], op='(uint32_t)')
def binop(op, a, b, t): return N('bin', t, [a, b], op=op)
def add32(a, b):
    a, b = as32(a), as32(b)
    if iscon(a) and iscon(b): return const(sx(a.v + b.v, 32))
    if iscon(a): a, b = b, a
    if iscon(b, 0): return a
    if iscon(b) and a.kind == 'bin' and a.op == '+' and a.t == 'i32' and iscon(a.args[1]): return add32(a.args[0], const(a.args[1].v + b.v))
    return binop('+', a, b, 'i32')
def logic(op, a, b):
    f = {'&': lambda x, y: x & y, '|': lambda x, y: x | y, '^': lambda x, y: x ^ y}[op]
    if iscon(a) and iscon(b): return const(f(a.v, b.v))
    if op in '|^' and iscon(b, 0): return a
    if op in '|^' and iscon(a, 0): return b
    if op == '&' and (iscon(b, 0) or iscon(a, 0)): return const(0)
    if op == '&' and iscon(b) and 0 <= b.v < 2**31: return binop('&', as32(a), b, 'i32')
    if op == '^' and iscon(b, 1) and a.t == 'bool': return notb(a)
    if op in '&|^' and a.t == 'bool' and b.t == 'bool': return binop(op, a, b, 'bool' if op != '^' else 'i32')
    if a.t in INTLIKE and b.t in INTLIKE: return binop(op, a, b, 'i32')
    return binop(op, as64(a), as64(b), 'i64')
NEG = {'==': '!=', '!=': '==', '<': '>=', '>=': '<', '>': '<=', '<=': '>'}
def notb(n):
    if iscon(n): return const(int(not n.v))
    if n.kind == 'bin' and n.op in NEG and n.args[0].t != 'f32': return binop(NEG[n.op], *n.args, 'bool')
    if n.kind == 'un' and n.op == '!': return n.args[0]
    return N('un', 'bool', [n], op='!')
def test(n): return n if n.t == 'bool' else notz(n)
def notz(n): return const(int(n.v != 0)) if iscon(n) else binop('!=', n, const(0), 'bool')
def cmp(op, a, b):
    if iscon(a) and iscon(b): return const(int({'==': a.v == b.v, '!=': a.v != b.v, '<': a.v < b.v, '>=': a.v >= b.v, '>': a.v > b.v, '<=': a.v <= b.v}[op]))
    if iscon(a) and not iscon(b): a, b, op = b, a, {'<': '>', '>': '<', '<=': '>=', '>=': '<='}.get(op, op)
    if iscon(b, 0) and op in ('==', '!='):
        if a.t == 'bool': return a if op == '!=' else notb(a)
    if a.t == 'u32' or b.t == 'u32':
        if a.t != b.t: a, b = as64(a), as64(b)
    return binop(op, a, b, 'bool')
def ucmp(a, b): # 64-bit unsigned a < b
    if iscon(a) and iscon(b): return const(int(a.v % 2**64 < b.v % 2**64))
    if iscon(a, 0): return cmp('!=', b, const(0))
    if iscon(b, 1): return cmp('==', a, const(0))
    if a.t in INTLIKE | {'u32'} and b.t in INTLIKE and not iscon(b) and 'u32' not in (a.t, b.t): return binop('<', asu32(a), asu32(b), 'bool')
    if a.t in INTLIKE and iscon(b) and b.t == 'i32': return binop('<', asu32(a), N('un', 'u32', [b], op='(uint32_t)'), 'bool')
    u = lambda n: N('un', 'i64', [n], op='(uint64_t)' if n.t != 'x' else '')
    return binop('<', u(as64(a)), u(as64(b)), 'bool')
def unify(a, b):
    if 'stk' in (a.t, b.t): raise No('stack addresses merge')
    if a.t == b.t and a.t not in ('u8', 'u16', 'i8', 'i16'): return a.t
    if a.t in INTLIKE and b.t in INTLIKE: return 'i32'
    if 'f32' in (a.t, b.t): raise No('float and integer merge')
    return 'i64'
def constbits(n): return (n.v, None) if n.v is not None else ('f', struct.pack('<f', n.f)) # a float constant has no v
def same(a, b):
    if a.kind == b.kind and a.kind in ('stk', 'saved'): return a.off == b.off if a.kind == 'stk' else a.reg == b.reg
    return a is b or (a.kind == b.kind == 'const' and constbits(a) == constbits(b)) or (a.kind == b.kind == 'undef') or (a.kind == b.kind and a.kind in ('un', 'bin') and a.op == b.op and a.t == b.t and all(map(same, a.args, b.args)))
def select(c, a, b):
    if same(a, b): return a
    if iscon(c): return a if c.v else b
    if iscon(a, 1) and iscon(b, 0): return c
    if iscon(a, 0) and iscon(b, 1): return notb(c)
    if c.kind == 'un' and c.op == '!': return select(c.args[0], b, a)
    return N('sel', unify(a, b), [c, a, b])
def flt(n): return n
def bits_to_float(n):
    if n.kind == 'call' and n.op == 'asBits': return n.args[0]
    if iscon(n):
        f = struct.unpack('<f', struct.pack('<I', n.v & 0xffffffff))[0]
        if f == f and abs(f) < 3e38: return N('const', 'f32', f=f, v=None)
        return N('call', 'f32', [const(sx(n.v, 32))], op='asFloat')
    return N('call', 'f32', [as32(n)], op='asFloat')
def float_to_bits(n):
    if n.kind == 'call' and n.op == 'asFloat': return n.args[0]
    if n.kind == 'const': return const(sx(struct.unpack('<I', struct.pack('<f', n.f))[0], 32))
    return N('call', 'i32', [n], op='asBits')

# ---------------------------------------------------------------- symbolic execution
class Fn:
    def __init__(s, a, end): s.a, s.end = a, end; s.budget = 0; s.partial = {}; s.ins = {}; s.wrote = set(); s.args = {}; s.ptypes = {}; s.jumps = []; s.loops = {}; s.calls = set(); s.switches = {}; s.swidx = {}; s.swsll = {}; s.swlw = set()
    def at(s, a):
        if not s.a <= a < s.end: raise No('leaves the function')
        if a not in s.ins: s.ins[a] = I(a)
        return s.ins[a]
    def graph(s):
        """Successors per instruction (delay slots folded into their branch), and immediate postdominators."""
        succ, todo = {}, [s.a]
        while todo:
            a = todo.pop()
            if a in succ: continue
            i = s.at(a)
            if i.n == 'jr' and i.rs != 31:
                lo, sl, lw, tab, n = switch(a); to = [word(tab + 4 * k) for k in range(n)]
                if not all(s.a <= x < s.end and not x & 3 for x in to): raise No('jump table leaves the function')
                if len(set(to)) > 48: raise No('switch too wide')   # each target nests one if deeper
                s.switches[a] = (lo, sl, lw, to); s.swsll[sl] = a; s.swlw.add(lw); s.at(a + 4); succ[a] = sorted(set(to))
            elif i.n == 'jr': succ[a] = ['end']
            elif i.n == 'jal':
                if i.to not in CALLEES: raise No('calls something not clean')
                s.at(a + 4); succ[a] = [a + 8]
            elif i.n == 'j' and s.a <= i.to < s.end: s.at(a + 4); succ[a] = [i.to]
            elif i.n == 'j':   # a tail call: the callee returns for this function
                if i.to not in CALLEES: raise No('calls something not clean')
                s.at(a + 4); succ[a] = ['end']
            elif i.n == 'jalr': raise No('calls')
            elif i.branch:
                if i.n.startswith(('bltza', 'bgeza')): raise No('calls')
                t = [i.to] if i.n == 'beq' and i.rs == i.rt else [i.to, a + 8]
                succ[a] = t
            else: succ[a] = [a + 4]
            todo += [x for x in succ[a] if x != 'end']
        order = sorted(succ, reverse=True); every = frozenset(succ) | {'end'}
        def fix(nodes, start, edges):  # (post)dominators
            D = {a: every for a in nodes}; D[start] = frozenset([start]); moved = True
            while moved:
                moved = False
                for a in nodes:
                    if a == start: continue
                    v = frozenset([a]).union(frozenset.intersection(*(D[x] for x in edges[a])))
                    if v != D[a]: D[a] = v; moved = True
            return D
        pred = collections.defaultdict(list)
        for a in succ:
            for x in succ[a]: pred[x].append(a)
        ok, todo = set(), ['end']  # what can end at all
        while todo:
            for a in pred[todo.pop()]:
                if a not in ok: ok.add(a); todo.append(a)
        if len(ok) != len(succ): raise No('never ends')
        for j, (lo, sl, lw, to) in s.switches.items():   # the bound holds at the jump: nothing enters between the test and it
            for x in range(lo + 4, j + 4, 4):
                if x in succ and not (len(pred[x]) == 1 and pred[x][0] in (x - 4, x - 8)): raise No('jumped into a switch')
        pd = fix(order + ['end'], 'end', succ); s.ipd = {a: max(pd[a] - {a}, key=lambda x: len(pd[x])) for a in succ}
        dom = fix(sorted(succ), s.a, pred) if not pred[s.a] else fix(sorted(succ), s.a, pred)
        s.loops = {}
        seen, stack = set(), [(s.a, iter(succ[s.a]))]; on = {s.a}; seen.add(s.a)
        while stack:  # every edge that closes a cycle must go to a block that dominates its source
            a, it = stack[-1]; x = next(it, None)
            if x is None: stack.pop(); on.discard(a); continue
            if x in on and x not in dom[a]: raise No('tangled loop')
            if x in on:
                B = s.loops.setdefault(x, {x}); todo = [a]
                while todo:
                    b = todo.pop()
                    if b not in B: B.add(b); todo += pred[b]
            elif x != 'end' and x not in seen: seen.add(x); on.add(x); stack.append((x, iter(succ[x])))
        s.follow = {}
        for h, B in s.loops.items():
            f = s.ipd[h]
            while f in B: f = s.ipd[f]
            if f == 'end':  # every way out returns somewhere else: carry on at the exit that is not a shortcut
                outs = sorted({x for b in B for x in succ[b] if x not in B and x != 'end'}); f = outs[-1] if outs else None
            s.follow[h] = f
        s.size = len(succ)
    def get(s, R, r):
        if r == 'zero': return const(0)
        if r == 'gp': return s.args.setdefault('gp', N('arg', 'i32', reg='gp'))
        if r in R: return R[r]
        if r == 'sp': return N('stk', 'stk', off=0)
        if r in SAVED: return N('saved', 'f32' if r[0] == 'f' and r != 'fp' else 'i64', reg=r)
        if r in INTARGS: n = N('arg', 'i64', reg=r)
        elif r in FLTARGS: n = N('arg', 'f32', reg=r)
        else: return N('undef', 'f32' if r[0] == 'f' and r[1:].isdigit() else 'i64', reg=r)
        n = s.args.setdefault(r, n); return n
    def stack(s, i, R, node, put, fput):
        """Frame set-up, and loads and stores of the function's own stack slots: they become plain values."""
        n, b = i.n, s.get(R, REG[i.rs]); t = s.get(R, REG[i.rt])
        if n in ('daddu', 'addu') and 'stk' in (b.kind, t.kind):
            x, y = (b, t) if b.kind == 'stk' else (t, b)
            if not iscon(y): raise No('stack address used as a value')
            if REG[i.rd] not in SAVED | SCRATCH | {'sp'}: raise No('writes ' + REG[i.rd])
            R[REG[i.rd]] = N('stk', 'stk', off=x.off + y.v)
            if REG[i.rd] in SCRATCH: s.wrote.add(REG[i.rd])
            return True
        if b.kind != 'stk': 
            if n not in ('addiu', 'daddiu') and REG[i.rt] == 'sp' and n not in ('sd', 'sw', 'sq'): raise No('uses sp')
            return False
        if n in ('addiu', 'daddiu'):
            R[REG[i.rt]] = N('stk', 'stk', off=b.off + i.imm)
            if REG[i.rt] in SCRATCH: s.wrote.add(REG[i.rt])
            elif REG[i.rt] not in SAVED | {'sp'}: raise No('writes ' + REG[i.rt])
            return True
        o = b.off + i.imm; W = {'sb': 1, 'sh': 2, 'sw': 4, 'swc1': 4, 'sd': 8, 'sq': 16, 'lb': 1, 'lbu': 1, 'lh': 2, 'lhu': 2, 'lw': 4, 'lwu': 4, 'lwc1': 4, 'ld': 8, 'lq': 16}
        # sp is always a multiple of 16: the halves of an unaligned access to an aligned slot each do all of it
        if n in ('ldl', 'sdl') and o & 7 == 7: n, o = n[0] + 'd', o - 7
        elif n in ('ldr', 'sdr') and o & 7 == 0: n = n[0] + 'd'
        elif n in ('lwl', 'swl') and o & 3 == 3: n, o = n[0] + 'w', o - 3
        elif n in ('lwr', 'swr') and o & 3 == 0: n = n[0] + 'w'
        if n not in W: raise No('stack address used as a value')
        bits = lambda x: float_to_bits(x) if x.t == 'f32' else as32(x)
        def halves(x): return (x.args[0], x.args[1]) if x.kind == 'call' and x.op == 'pack' else (as32(x), as32(const(x.v >> 32)) if iscon(x) else as32(binop('>>', as64(x), const(32), 'i64')))
        w = W[n]
        if o >= 0: raise No("reads the caller's frame")
        if n[0] == 's':
            if n == 'swc1': v = s.get(R, f'f{i.rt}')
            elif t.kind == 'stk': raise No('stack address used as a value')
            else: v = t if w >= 8 else as32(t)
            if n == 'sq' and v.kind != 'saved': raise No('128-bit value on the stack')
            for k in [k for k in R if k[0] == '@']:  # what it overlaps is gone
                q, z = map(int, k[1:].split(':'))
                if w == 4 and z == 8 and o in (q, q + 4) and R[k].kind != 'undef' and R[k].t != 'f32': # the other half stays
                    x = halves(R[k]); R.pop(k); R[f'@{q}:4'], R[f'@{q + 4}:4'] = map(node, x); continue
                if q < o + w and o < q + z: R[k] = N('undef', 'i64', reg='stack')
            if v is not t: v = node(v)
            R[f'@{o}:{w}'] = v; return True
        k = f'@{o}:{w}'; v = R.get(k); bigger = [R[f'@{o}:{z}'] for z in (2, 4, 8) if z > w and f'@{o}:{z}' in R and R[f'@{o}:{z}'].kind != 'undef']
        if v is None or v.kind == 'undef':
            get = lambda q, z: R[f'@{q}:{z}'] if f'@{q}:{z}' in R and R[f'@{q}:{z}'].kind != 'undef' else None
            if w == 8 and get(o, 4) and get(o + 4, 4): v = node(N('call', 'i64', [bits(get(o, 4)), bits(get(o + 4, 4))], op='pack'))
            elif w == 4 and get(o, 8): v = node(halves(get(o, 8))[0])
            elif w == 4 and get(o - 4, 8): v = node(halves(get(o - 4, 8))[1])
            elif bigger and w < 4 and bigger[0].t != 'f32': v = as32(bigger[0])
            elif bigger and n == 'lw' and bigger[0].t != 'f32': v = as32(bigger[0])
            else: raise No('reads stack it has not written')
        if n == 'lwc1': fput(i.rt, v if v.t == 'f32' else bits_to_float(v)); return True
        if v.t == 'f32': v = float_to_bits(v)
        if n == 'lq' and v.kind != 'saved': raise No('128-bit value on the stack')
        if n in ('lb', 'lh'): v = v if v.t == ('i8' if w == 1 else 'i16') else N('un', f'i{w*8}', [v], op=f'(int{w*8}_t)')
        elif n in ('lbu', 'lhu'): v = v if v.t == ('u8' if w == 1 else 'u16') else N('un', f'u{w*8}', [v], op=f'(uint{w*8}_t)')
        elif n == 'lwu': raise No('lwu of a stack slot')
        elif n == 'lw': v = as32(v)
        put(i.rt, v); return True
    def call(s, t, R, out, tail=False):
        """tail: reached by a plain jump, which costs nothing more than the callee itself."""
        c = CALLEES[t]; v = []
        for r, ty in c['args']:
            x = s.get(R, r)
            if x.kind == 'stk': raise No('passes a stack address')
            if x.kind == 'undef': raise No('uses a leftover register')
            if (ty == 'Real') != (x.t == 'f32'): raise No('argument kind')
            v.append(as32(x) if ty == 'int' else x)
        if c['mem'] and c['gp']: s.get(R, 'gp')
        if not c['mem'] and not tail: out.append(('charge',))
        n = N('load', {'Real': 'f32', 'bool': 'bool', 'int': 'i32', 'uint32_t': 'u32', 'int64_t': 'i64', 'void': 'i32'}[c['rt']], v, op=c['name'], callee=c, tail=tail)
        for r in c['wrote'] | {'ra'}: R[r] = N('undef', 'f32' if r[0] == 'f' and r[1:].isdigit() else 'i64', reg=r)
        s.wrote |= c['wrote']; s.calls.add(t)
        if c['gp']: s.usesgp = True
        n.seen = True; out.append(('node', n))
        if c['ret'] != '-': R[c['ret']] = n
    calls = None; usesgp = False
    def restored(s, R):
        if s.get(R, 'sp').kind != 'stk' or s.get(R, 'sp').off: raise No('sp not restored')
        for r in R:
            if r in SAVED and not (R[r].kind == 'saved' and R[r].reg == r): raise No('does not restore ' + r)
    def step(s, i, R, out):
        def g(k):
            x = s.get(R, REG[k])
            if x.kind == 'stk': raise No('stack address used as a value')
            return x
        f = lambda k: s.get(R, f'f{k}'); n = i.n
        def node(x):
            if x.kind in ('un', 'bin', 'sel', 'call', 'load') and not (x.kind == 'load' and x.seen): out.append(('node', x)); x.seen = True
            return x
        def put(k, v):
            if k == 0: return
            if REG[k] not in SCRATCH | SAVED: raise No('writes ' + REG[k])
            if REG[k] in SCRATCH: s.wrote.add(REG[k])
            R[REG[k]] = node(v)
        def fput(k, v):
            if k < 20: s.wrote.add(f'f{k}')
            R[f'f{k}'] = node(v)
        for k in [i.rs] + ([i.rt] if n in ('sw', 'sd', 'sb', 'sh', 'addu', 'daddu', 'sdl', 'sdr') else []):
            if REG[k] in ('k0', 'k1') and not (i.w >> 26 == 17) and i.w and n not in ('lui', 'sll', 'mfhi', 'mflo'): raise No('uses ' + REG[k])
        if i.w >> 26 != 17 and i.w and n != 'lui' and s.stack(i, R, node, put, fput): return
        addr = lambda: add32(g(i.rs), const(i.imm))
        sh = i.sa
        if i.w == 0 or n in ('pref',): return
        if n in ('addiu',): put(i.rt, add32(g(i.rs), const(i.imm)))
        elif n == 'addu': put(i.rd, add32(g(i.rs), g(i.rt)))
        elif n == 'subu':
            a, b = as32(g(i.rs)), as32(g(i.rt))
            put(i.rd, const(sx(a.v - b.v, 32)) if iscon(a) and iscon(b) else N('un', 'i32', [b], op='-') if iscon(a, 0) else binop('-', a, b, 'i32'))
        elif n in ('daddu', 'daddiu'):
            a, b = g(i.rs), g(i.rt) if n == 'daddu' else const(i.imm)
            put(i.rd if n == 'daddu' else i.rt, a if iscon(b, 0) else b if iscon(a, 0) else const(a.v + b.v) if iscon(a) and iscon(b) else binop('+', as64(a), as64(b), 'i64'))
        elif n == 'dsubu': put(i.rd, binop('-', as64(g(i.rs)), as64(g(i.rt)), 'i64'))
        elif n == 'lui': put(i.rt, const(sx(i.uimm << 16, 32)))
        elif n in ('and', 'or', 'xor'): put(i.rd, logic({'and': '&', 'or': '|', 'xor': '^'}[n], g(i.rs), g(i.rt)))
        elif n in ('andi', 'ori', 'xori'): put(i.rt, logic({'a': '&', 'o': '|', 'x': '^'}[n[0]], g(i.rs), const(i.uimm)))
        elif n == 'nor':
            x = logic('|', g(i.rs), g(i.rt)); put(i.rd, const(~x.v) if iscon(x) else N('un', 'i32' if x.t in INTLIKE else 'i64', [x], op='~'))
        elif n in ('slt', 'slti'): a, b = g(i.rs), g(i.rt) if n == 'slt' else const(i.imm); put(i.rd if n == 'slt' else i.rt, cmp('<', a, b))
        elif n in ('sltu', 'sltiu'): a, b = g(i.rs), g(i.rt) if n == 'sltu' else const(i.imm); put(i.rd if n == 'sltu' else i.rt, ucmp(a, b))
        elif n in ('sll', 'sra', 'srl'):
            a = as32(g(i.rt))
            if iscon(a): put(i.rd, const(sx(a.v << sh if n == 'sll' else a.v >> sh if n == 'sra' else (a.v & 0xffffffff) >> sh, 32)))
            elif sh == 0: put(i.rd, a)
            elif n == 'sll': put(i.rd, binop('<<', a, const(sh), 'i32'))
            elif n == 'sra':
                if sh in (16, 24) and a.kind == 'bin' and a.op == '<<' and iscon(a.args[1], sh): put(i.rd, N('un', 'i16' if sh == 16 else 'i8', [a.args[0]], op=f'(int{32-sh}_t)'))
                else: put(i.rd, binop('>>', a, const(sh), 'i32'))
            else:
                if sh in (16, 24) and a.kind == 'bin' and a.op == '<<' and iscon(a.args[1], sh): put(i.rd, N('un', 'u16' if sh == 16 else 'u8', [a.args[0]], op=f'(uint{32-sh}_t)'))
                else: put(i.rd, N('un', 'i32', [binop('>>', asu32(a), const(sh), 'u32')], op='(int)'))
        elif n in ('sllv', 'srav'): put(i.rd, binop('<<' if n == 'sllv' else '>>', as32(g(i.rt)), logic('&', g(i.rs), const(31)), 'i32'))
        elif n == 'srlv': put(i.rd, N('un', 'i32', [binop('>>', asu32(as32(g(i.rt))), logic('&', g(i.rs), const(31)), 'u32')], op='(int)'))
        elif n in ('dsllv', 'dsrav'): put(i.rd, binop('<<' if n == 'dsllv' else '>>', as64(g(i.rt)), logic('&', g(i.rs), const(63)), 'i64'))
        elif n == 'dsrlv': put(i.rd, N('un', 'i64', [binop('>>', N('un', 'i64', [as64(g(i.rt))], op='(uint64_t)'), logic('&', g(i.rs), const(63)), 'i64')], op='(int64_t)'))
        elif n in ('dsll', 'dsll32', 'dsrl', 'dsrl32', 'dsra', 'dsra32'):
            k = sh + 32 * n.endswith('32'); a = g(i.rt)
            if iscon(a): put(i.rd, const(a.v << k if 'sll' in n else a.v >> k if 'sra' in n else (a.v % 2**64) >> k))
            elif 'sll' in n: put(i.rd, N('bin', 'i64', [as64(a), const(k)], op='<<'))
            elif a.kind == 'bin' and a.op == '<<' and a.t == 'i64' and iscon(a.args[1], k) and k in (32, 48, 56):
                x = a.args[0]; x = x.args[0] if x.kind == 'un' and x.op == '(int64_t)' else x; w = 64 - k
                if 'sra' in n: put(i.rd, as32(x) if w == 32 else N('un', f'i{w}', [x], op=f'(int{w}_t)'))
                else: put(i.rd, N('un', f'u{w}', [x], op=f'(uint{w}_t)'))
            elif 'sra' in n: put(i.rd, binop('>>', as64(a), const(k), 'i64'))
            else: put(i.rd, N('un', 'i64', [binop('>>', N('un', 'i64', [as64(a)], op='(uint64_t)'), const(k), 'i64')], op='(int64_t)'))
        elif n == 'mult':
            v = node(binop('*', as32(g(i.rs)), as32(g(i.rt)), 'i32')); s.wrote |= {'hi', 'lo'}; R['lo'] = v; put(i.rd, v)
            R['hi'] = node(N('call', 'i32', [as32(g(i.rs)) if i.rd != i.rs else v.args[0], v.args[1]], op='mulHigh'))
        elif n == 'multu':
            a, b = as32(g(i.rs)), as32(g(i.rt)); v = node(binop('*', a, b, 'i32')); s.wrote |= {'hi', 'lo'}; R['lo'] = v; R['hi'] = node(N('call', 'i32', [a, b], op='mulHighUnsigned')); put(i.rd, v)
        elif n in ('div', 'divu'):
            a, b = as32(g(i.rs)), as32(g(i.rt)); u = 'Unsigned' if n == 'divu' else ''; s.wrote |= {'hi', 'lo'}
            R['lo'], R['hi'] = node(N('call', 'i32', [a, b], op='quotient' + u)), node(N('call', 'i32', [a, b], op='remainder' + u))
        elif n == 'mflo': put(i.rd, s.get(R, 'lo'))
        elif n == 'mfhi': put(i.rd, s.get(R, 'hi'))
        elif n in ('movz', 'movn'):
            c = cmp('==' if n == 'movz' else '!=', g(i.rt), const(0)); put(i.rd, select(c, g(i.rs), g(i.rd)))
        elif n in ('lb', 'lbu', 'lh', 'lhu', 'lw', 'lwu', 'ld'):
            t = {'lb': 'i8', 'lbu': 'u8', 'lh': 'i16', 'lhu': 'u16', 'lw': 'i32', 'lwu': 'u32', 'ld': 'i64'}[n]
            x = N('load', t, [addr()], op={'i8': 's8', 'u8': 'u8', 'i16': 's16', 'u16': 'u16', 'i32': 's32', 'u32': 'u32', 'i64': 's64'}[t])
            if i.rt == 0: node(x)
            else: put(i.rt, x)
        elif n == 'lwc1': fput(i.rt, N('load', 'f32', [addr()], op='f32'))
        elif n in ('sb', 'sh', 'sw'): out.append(('store', {'sb': 'set8', 'sh': 'set16', 'sw': 'set32'}[n], addr(), as32(g(i.rt))))
        elif n == 'sd': out.append(('store', 'set64', addr(), g(i.rt)))
        elif n == 'swc1': out.append(('store', 'setF32', addr(), f(i.rt)))
        elif n in ('ldl', 'sdl'): # first half of an unaligned access
            s.partial[n, i.rt] = (i.rs, i.imm, g(i.rs), len([x for x in out if x[0] == 'store' or (x[0] == 'node' and x[1].kind == 'load')]), id(out), g(i.rt))
        elif n in ('ldr', 'sdr'):
            p = s.partial.pop((n[:2] + 'l', i.rt), None)
            if not p or p[1] != i.imm + 7 or not same(p[2], g(i.rs)) or p[4] != id(out) or p[3] != len([x for x in out if x[0] == 'store' or (x[0] == 'node' and x[1].kind == 'load')]): raise No('unaligned access in an odd order')
            if n == 'ldr': put(i.rt, N('load', 'i64', [addr()], op='unaligned64'))
            elif not same(p[5], g(i.rt)): raise No('unaligned access in an odd order')
            else: out.append(('store', 'setUnaligned64', addr(), g(i.rt)))
        elif n == 'mtc1': fput(i.rd, bits_to_float(as32(g(i.rt))))
        elif n == 'mfc1': put(i.rt, float_to_bits(f(i.rd)))
        elif n == 'mov.s': fput(i.sa, f(i.rd))
        elif n in ('add.s', 'sub.s', 'mul.s', 'div.s'):
            if n == 'div.s': s.wrote.add('fcc')
            fput(i.sa, binop({'a': '+', 's': '-', 'm': '*', 'd': '/'}[n[0]], f(i.rd), f(i.rt), 'f32'))
        elif n in ('min.s', 'max.s'): fput(i.sa, N('call', 'f32', [f(i.rd), f(i.rt)], op=n[:3]))
        elif n == 'neg.s': fput(i.sa, N('un', 'f32', [f(i.rd)], op='-'))
        elif n == 'abs.s': fput(i.sa, N('call', 'f32', [f(i.rd)], op='abs'))
        elif n == 'sqrt.s': fput(i.sa, N('call', 'f32', [f(i.rt)], op='sqrt'))
        elif n == 'cvt.s.w': fput(i.sa, N('call', 'f32', [float_to_bits(f(i.rd))], op='toFloat'))
        elif n == 'cvt.w.s': fput(i.sa, bits_to_float(node(N('call', 'i32', [f(i.rd)], op='toInt'))))
        elif n in ('c.eq.s', 'c.lt.s', 'c.le.s'): s.wrote.add('fcc'); R['fcc'] = node(binop({'e': '==', 'l': '<'}[n[2]] if n != 'c.le.s' else '<=', f(i.rd), f(i.rt), 'bool'))
        else: raise No('instruction ' + n)
        if s.partial and n not in ('ldl', 'sdl', 'ldr', 'sdr') and any(x[0] == 'ldl' and REG[x[1]] in R and R[REG[x[1]]] is None for x in s.partial): raise No('x')
    def cond(s, i, R):
        g = lambda k: s.get(R, REG[k]); n = i.n.rstrip('l') if i.n not in ('bgezal',) else i.n
        n = {'beq': 'beq', 'bne': 'bne', 'bnel': 'bne'}.get(i.n, i.n[:-1] if i.likely else i.n)
        if i.w >> 26 != 17 and any(s.get(R, REG[k]).kind == 'stk' for k in ((i.rs, i.rt) if n in ('beq', 'bne') else (i.rs,))): raise No('stack address used as a value')
        if n == 'beq': return const(1) if i.rs == i.rt else cmp('==', g(i.rs), g(i.rt))
        if n == 'bne': return cmp('!=', g(i.rs), g(i.rt))
        if n == 'bc1t': return test(s.get(R, 'fcc'))
        if n == 'bc1f': return notb(test(s.get(R, 'fcc')))
        return cmp({'blez': '<=', 'bgtz': '>', 'bltz': '<', 'bgez': '>='}[n], g(i.rs), const(0))
    def loop(s, h, R, out):
        """The loop at h: registers that change in it become variables (which ones and their types: found by trying again)."""
        mark = N.made; f = s.follow[h]; P = {}
        for (a, r), t in sorted(s.ptypes.items()):
            if a != h: continue
            x = s.get(R, r)
            if t == 'bad' or x.kind == 'undef': R[r] = N('undef', x.t, reg=r); continue
            P[r] = R[r] = N('lphi', t, [x], reg=r)
        L = dict(phis=P, entry=dict(R), h=h, conts=[], brks=[], xphi={}, mark=mark, body=[]); entry = dict(R)
        s.jumps = s.jumps + [({h: 'cont', **({f: 'brk'} if f is not None else {})}, L)]
        jumps, body = s.jumps, L['body']; saved = s.loops; s.loops = {k: v for k, v in saved.items() if k != h}
        s.body(h, dict(R), body, jumps)
        s.jumps, s.loops = jumps[:-1], saved
        def walk(K):
            for st in K:
                if st[0] == 'if': walk(st[2]); walk(st[3])
                elif st[0] in ('cont', 'brk') and st[1] is L: L['conts' if st[0] == 'cont' else 'brks'].append(st)
        walk(body); again = False
        for st in L['conts']:
            for r in sorted(set(st[2]) | set(entry)):
                x, y = entry.get(r) or s.get({}, r), st[2].get(r) or s.get({}, r)
                if x is y or same(x, y): continue
                if r not in P:
                    if (h, r) in s.ptypes: continue  # known to be useless
                    s.ptypes[h, r] = 'bad' if x.kind == 'undef' else x.t if x.t in ('f32', 'i64') else 'i32' if x.t in INTLIKE else 'i64'; again = True; continue
                p = P[r]
                if y.kind == 'undef': n = 'bad'
                else:
                    try: n = unify(p, y); n = 'i32' if n in INTLIKE else n if n in ('f32', 'i64') else 'i64'
                    except No: n = 'bad'
                if n != p.t: s.ptypes[h, r] = n; again = True
        if again: raise Retry
        for r, p in P.items(): p.args += [st[2].get(r) or s.get({}, r) for st in L['conts']]
        out.append(['loop', L, body, None])
        if not L['brks']: return None
        S = [st[2] for st in L['brks']]; R.clear()
        for r in sorted(set().union(*S)):
            v = [x.get(r) or s.get({}, r) for x in S]
            if any(x.kind == 'undef' for x in v): R[r] = N('undef', v[0].t, reg=r); continue
            if all(same(x, v[0]) for x in v) and (v[0].id <= mark or v[0] is P.get(r) or v[0].kind in ('const', 'arg') or any(v[0] is q for q in P.values())): R[r] = v[0]; continue
            try:
                t = v[0].t
                for x in v[1:]:
                    q = N('const', t); t = unify(q, x)
                R[r] = L['xphi'][r] = N('xphi', 'i32' if t in INTLIKE else 'i64' if t == 'u32' else t, v, reg=r)
            except No: R[r] = N('undef', 'i64', reg=r)
        return f
    def body(s, h, R, out, jumps):
        """Run the loop's first instruction without taking its address for the next turn."""
        s.skip = h; s.jumps = jumps
        s.run(h, R, None, out)
    skip = None
    def run(s, a, R, stop, out):
        """Execute from a to stop; True when it got there, False when every path returned."""
        while a != stop:
            if s.skip == a: s.skip = None
            elif s.jumps and a in s.jumps[-1][0]: # the next turn of the loop, or out of it
                out.append([s.jumps[-1][0][a], s.jumps[-1][1], dict(R)]); return False
            elif any(a in x[0] for x in s.jumps): raise No('jump out of two loops')
            elif a in s.loops:
                a = s.loop(a, R, out)
                if a is None: return False
                continue
            s.budget += 1
            if s.budget > 60 + 3 * s.size: raise No('too much shared code')
            i = s.at(a)
            if a in s.switches:   # a jump table: a chain of two-way branches on the index, one per target
                lo, sl, lw, to = s.switches[a]; x = s.swidx.get(a)
                if x is None: raise No('switch index unknown')
                s.step(s.at(a + 4), R, out)
                ks = collections.defaultdict(list)
                for k, y in enumerate(to): ks[y].append(k)
                arms = sorted(ks.items(), key=lambda z: (len(z[1]), z[0]))   # the target most cases share goes last, as the else
                j = s.ipd[a]; stopAt = None if j == 'end' else j
                def go(y, R2, o):   # the original charges nothing for a table jump, even backwards
                    return s.run(y, R2, stopAt, o)
                def chain(R2, o, arms):
                    if len(arms) == 1: return go(arms[0][0], R2, o)
                    y, K = arms[0]; c = None
                    for k in K: e = cmp('==', x, const(k)); c = e if c is None else binop('|', c, e, 'bool')
                    if c.kind in ('bin', 'un'): o.append(('node', c))
                    T, F = dict(R2), dict(R2); mark = N.made
                    return s.fork(c, T, F, [], [], lambda T, o2: go(y, T, o2), lambda F, o2: chain(F, o2, arms[1:]), mark, R2, o)
                if not chain(R, out, arms): return False
                a = j; continue
            if a in s.swlw:
                if REG[i.rt] not in SCRATCH: raise No('writes ' + REG[i.rt])
                s.wrote.add(REG[i.rt]); R[REG[i.rt]] = N('undef', 'i64', reg=REG[i.rt]); a += 4; continue   # the table entry: only the jump uses it
            if a in s.swsll: s.swidx[s.swsll[a]] = s.get(R, REG[i.rt])
            if i.n == 'jr':
                Rj = dict(R); s.step(s.at(a + 4), R, out); s.restored(R)
                if not (s.get(Rj, 'ra').kind == 'saved'): raise No('ra')
                out.append(['ret', R.get('v0'), R.get('f0')]); return False
            if i.n == 'jal': s.step(s.at(a + 4), R, out); s.call(i.to, R, out); a += 8; continue
            if i.n == 'j' and not s.a <= i.to < s.end:
                Rj = dict(R); s.step(s.at(a + 4), R, out); s.restored(R)
                if not (s.get(Rj, 'ra').kind == 'saved' and s.get(R, 'ra').kind == 'saved'): raise No('ra')
                s.call(i.to, R, out, tail=True)
                out.append(['ret', R.get('v0'), R.get('f0')]); return False
            if i.n == 'j':
                s.step(s.at(a + 4), R, out)
                if i.to <= a: out.append(('tick',))
                a = i.to; continue
            if not i.branch: s.step(i, R, out); a += 4; continue
            c = s.cond(i, R); T, F = dict(R), dict(R); mark = N.made
            if not (iscon(c)) and c.kind in ('bin', 'un', 'call', 'sel', 'load'): out.append(('node', c))
            if i.likely: to, fo = [], []; s.step(s.at(a + 4), T, to)
            else: s.step(s.at(a + 4), R, out); T, F = dict(R), dict(R); to, fo = [], []
            if s.at(a + 4).branch or s.at(a + 4).n in ('jr', 'j'): raise No('branch in delay slot')
            if iscon(c):
                out += to if c.v else []; R.clear(); R.update(T if c.v else F)
                if c.v and i.to <= a: out.append(('tick',))
                a = i.to if c.v else a + 8; continue
            if i.to <= a: to.append(('tick',))
            j = s.ipd[a]; stopAt = None if j == 'end' else j
            if not s.fork(c, T, F, to, fo, lambda T, o: s.run(i.to, T, stopAt, o), lambda F, o: s.run(a + 8, F, stopAt, o), mark, R, out): return False
            a = j
        return True
    def fork(s, c, T, F, to, fo, gt, gf, mark, R, out):
        """Both arms of a two-way branch on c, merged into R; False when every path returned."""
        t, f = gt(T, to), gf(F, fo)
        pure = lambda L: all(x[0] == 'node' and x[1].kind != 'load' for x in L)
        if not t and not f:
            if to[-1][0] == fo[-1][0] == 'ret' and pure(to[:-1]) and pure(fo[:-1]):
                out += to[:-1] + fo[:-1]; r = ['ret', None, None]
                for k in (1, 2):
                    x, y = to[-1][k], fo[-1][k]
                    if x is not None or y is not None:
                        x = x or N('undef', y.t, reg='v0'); y = y or N('undef', x.t, reg='v0'); r[k] = select(c, x, y)
                        if r[k].kind in ('sel', 'un', 'bin'): out.append(('node', r[k]))
                if len(out) and any(isinstance(z, list) for z in to[:-1] + fo[:-1]): raise No('odd return')
                if r[1] is not None and r[2] is not None and r[1].kind == r[2].kind == 'sel': out[:] = out # both stay; the unused one is dropped later
                out.append(r); return False
            out.append(['if', c, to, fo, []]); return False
        phis = []; again = []  # again: the same value computed in both arms
        if t and f:
            R.clear()
            for r in sorted(set(T) | set(F)):
                x, y = T.get(r) or s.get({}, r), F.get(r) or s.get({}, r)
                if same(x, y):
                    R[r] = x
                    if x is not y and x.id > mark and x.kind in ('un', 'bin') and not (pure(to) and pure(fo)):
                        done = next((z for z in again if same(z, x)), None)
                        if done: R[r] = done; continue
                        if all(z.id <= mark or z.kind in ('arg', 'const') for z in x.args):
                            R[r] = N(x.kind, x.t, x.args, op=x.op); again.append(R[r]); continue
                        R[r] = N('phi', x.t, [x, y]); phis.append(('phi', R[r]))
                    continue
                if 'undef' in (x.kind, y.kind): R[r] = N('undef', x.t, reg=r); continue
                try:
                    if pure(to) and pure(fo): R[r] = select(c, x, y); phis.append(('sel', R[r])); continue
                    R[r] = N('phi', unify(x, y), [x, y]); phis.append(('phi', R[r]))
                except No: R[r] = N('undef', 'i64', reg=r)
            if pure(to) and pure(fo):
                out += to + fo + [('node', p[1]) for p in phis if p[1].kind in ('sel', 'un', 'bin')]
            else: out.append(['if', c, to, fo, [p[1] for p in phis]]); out += [('node', z) for z in again]
        else:
            R.clear(); R.update(T if t else F); out.append(['if', c, to, fo, []])
        return True

# ---------------------------------------------------------------- printing
PREC = {'*': 12, '/': 12, '%': 12, '+': 11, '-': 11, '<<': 10, '>>': 10, '<': 9, '>': 9, '<=': 9, '>=': 9, '==': 8, '!=': 8, '&': 7, '^': 6, '|': 5}
def lit(v):
    if v == -2**31: return '(int)0x80000000'
    if not -2**31 <= v < 2**31: return f'{v}ll' if v != -2**63 else '(int64_t)0x8000000000000000ll'
    if abs(v) < 1024: return str(v)
    return f'0x{v:X}' if v >= 0 else f'(int)0x{v & 0xffffffff:X}' if v < -65536 else str(v)
class Printer:
    def __init__(s, fn, ret): s.fn, s.ret = fn, ret; s.names = iter('v%d' % k for k in range(1, 999))
    def refs(s, body):
        seen = set(); s.loads = set()
        def use(n):
            n.refs += 1
            if n.kind == 'undef': raise No('uses a leftover register')
            if id(n) in seen: return
            seen.add(id(n))
            for x in n.args: use(x)
        s.phis = []
        def phi_live(L):
            for st in L:
                if st[0] == 'if':
                    phi_live(st[2]); phi_live(st[3])
        def walk(L):
            for st in L:
                if st[0] == 'store': use(st[2]); use(st[3])
                elif st[0] == 'if': use(st[1]); walk(st[2]); walk(st[3])
                elif st[0] == 'loop': walk(st[2])
                elif st[0] == 'ret' and s.ret:
                    v = st[1 if s.ret == 'v0' else 2]
                    if v is None: raise No('return value not always set')
                    use(v)
                elif st[0] == 'node' and st[1].kind == 'load':
                    if id(st[1]) not in seen: st[1].refs += 0; seen.add(id(st[1])); [use(x) for x in st[1].args]
        walk(body); s.seen = seen
    def text(s, n, p=0):
        """p: precedence of the surrounding operator"""
        if n.name: return n.name
        k = n.kind
        if k == 'const':
            if n.v is None: r = repr(n.f); r = shortest(n.f); return r
            return lit(n.v)
        if k == 'arg': return 'g.gp' if n.reg == 'gp' else n.reg
        if k == 'un':
            if n.op == '(int)' and (n.args[0].kind == 'arg' and n.args[0].reg in s.narrow or id(n.args[0]) in s.low): return s.text(n.args[0], p)
            t = n.op + s.text(n.args[0], 14); return f'({t})' if p > 14 else t.replace('--', '- -')
        if k == 'bin':
            a, b, op = n.args[0], n.args[1], n.op
            if op == '+' and b.kind == 'const' and b.v is not None and b.v < 0 and b.v > -2**31: op, bt = '-', lit(-b.v)
            else: bt = s.text(b, PREC[op] + 1)
            q = PREC[op]; t = f'{s.text(a, q if op not in ("&", "|", "^", "<<", ">>", "==", "!=") else 13)} {op} {bt}'
            return f'({t})' if p > q or (p in (5, 6, 7) and q != p) else t
        if k == 'sel':
            t = f'{s.text(n.args[0], 4)} ? {s.arm(n, 1)} : {s.arm(n, 2)}'; return f'({t})' if p > 0 else t
        if k == 'call': return f"{n.op}({', '.join(s.text(x) for x in n.args)})"
        if k == 'load' and n.callee: return f"{n.op}({', '.join(([('g.tail()' if getattr(n, 'tail', False) else 'g.call()')] if n.callee['mem'] else []) + [s.text(x) if x.t != 'f32' or x.kind != 'const' else s.text(x) for x in n.args])})"
        if k == 'load': return f'g.{n.op}({s.text(n.args[0])})'
        raise No('cannot print ' + k)
    def arm(s, n, k):
        x = n.args[k]; t = s.text(x, 4)
        if n.t == 'i64' and x.t != 'i64': t = '(int64_t)' + s.text(x, 14)
        if n.t == 'f32' and x.kind == 'const': t = f'Real({t})'
        if n.t == 'i32' and x.t == 'bool' : t = '(int)' + s.text(x, 14)
        return t
    def block(s, L):
        """Statements as lines or ['if', cond, then, else]."""
        out, eff = [], []  # eff: statements with an effect or a name, to decide what can be folded into the next one
        for q, st in enumerate(L):
            if st[0] == 'node':
                n = st[1]
                if n.kind != 'load' and id(n) not in s.seen: continue
                if n.kind == 'load' or (n.refs > 1 and not s.trivial(n)): eff.append(st)
            else: eff.append(st)
        ctype = lambda n: 'int' if id(n) in s.low else CPP[n.t]
        for k, st in enumerate(eff):
            if st[0] == 'node':
                n = st[1]
                if n.name: continue
                if n.kind == 'load' and n.refs == 0: out.append(s.text(n) + ';'); continue
                if n.kind == 'load' and n.refs == 1 and k + 1 < len(eff) and s.direct(eff[k + 1], n): continue
                t = s.text(n); n2 = next(s.names); out.append(f"const {ctype(n)} {n2} = {t};"); n.name = n2
            elif st[0] == 'store':
                v = s.text(st[3]); out.append(f'g.{st[1]}({s.text(st[2])}, {v});')
            elif st[0] == 'ret':
                v = st[1 if s.ret == 'v0' else 2] if s.ret else None
                out.append('return;' if v is None else f'return {s.text(v)};')
            elif st[0] == 'charge': out.append('g.call();')
            elif st[0] == 'tick': out.append('g.tick();')
            elif st[0] == 'loop':
                L = st[1]; ph = [p for p in L['phis'].values() if id(p) in s.seen]; xp = [p for p in L['xphi'].values() if id(p) in s.seen]
                inits = [s.text(p.args[0]) for p in ph]
                for p, x in zip(ph, inits): p.name = next(s.names); out.append(f'{ctype(p)} {p.name} = {x};')
                for p in xp: p.name = next(s.names); out.append(f'{ctype(p)} {p.name};')
                out.append(['loop', s.block(st[2])])
            elif st[0] in ('cont', 'brk'):
                L = st[1]; want = []
                for r, p in L['phis' if st[0] == 'cont' else 'xphi'].items():
                    if id(p) in s.seen:
                        x = st[2].get(r) or s.fn.get({}, r)
                        if x is not p: want.append((p.name, s.text(x)))
                out += parallel(want, s, {p.name: ctype(p) for p in L['phis'].values() if p.name}); out.append('continue;' if st[0] == 'cont' else 'break;')
            else:
                c = s.text(st[1])
                if st[1].kind == 'bin' and not st[1].name and st[1].op in NEG and st[1].args[0].t != 'f32':
                    NEGS[c] = s.text(notb(st[1])); NEGS[NEGS[c]] = c
                live = [p for p in st[4] if id(p) in s.seen]
                for p in live:
                    p.name = next(s.names); out.append(f'{ctype(p)} {p.name};')
                names = [(p, p.name) for p in live]
                t, f = s.block(st[2]), s.block(st[3])
                for p, nm in names:
                    t.append(f'{nm} = {s.text(p.args[0])};'); f.append(f'{nm} = {s.text(p.args[1])};')
                out.append(['if', c, t, f])
        return out
    def trivial(s, n): return n.kind in ('arg', 'const', 'undef', 'phi', 'lphi', 'xphi') or (n.kind == 'un' and n.op.startswith('(int)') and s.trivial(n.args[0])) or (n.kind == 'bin' and n.op == '+' and n.args[0].kind == 'arg' and n.args[1].kind == 'const' and n.refs < 99)
    def direct(s, st, n):
        """Does statement st print load n itself (not through a named value)?"""
        def has(x):
            if x is n: return True
            if x.name or x.kind in ('arg', 'const', 'phi', 'lphi', 'xphi'): return False
            if x.kind == 'load' and x is not n and False: return False
            if x.kind in ('sel',): return has(x.args[0])  # an arm is not always evaluated
            if x.refs > 1 and not s.trivial(x) and x.kind != 'load' and not (st[0] == 'node' and st[1] is x): return False
            return any(map(has, x.args))
        if st[0] == 'node' and st[1].callee: return False
        if st[0] == 'node': return any(map(has, st[1].args)) if st[1].kind != 'sel' else has(st[1].args[0])
        if st[0] == 'store': return has(st[2]) or has(st[3])
        if st[0] == 'if': return has(st[1])
        if st[0] != 'ret': return False
        return bool(s.ret) and has(st[1 if s.ret == 'v0' else 2])
def shortest(f):
    for p in range(1, 12):
        t = f'{f:.{p}g}'
        if struct.pack('<f', float(t)) == struct.pack('<f', f): break
    if 'e' in t and 1e-4 < abs(f) < 1e8: t = f'{float(t):f}'.rstrip('0') if 'e-' not in t else f'{float(t):.9f}'.rstrip('0'); t = t + '0' if t.endswith('.') else t
    if 'e' not in t and '.' not in t: t += '.0'
    return t + 'f'
NEGS = {}
def negate(c):
    if c in NEGS: return NEGS[c]
    m = re.fullmatch(r'([^&|?!]+?) (==|!=|<=|>=|<|>) ([^&|?!<>=]+)', c)
    if m and not re.search(r'\.f32|Real|\d\.\d|\d+f\b', c) and m[2] in ('==', '!='): return f'{m[1]} {NEG[m[2]]} {m[3]}'
    return c[1:] if re.fullmatch(r'![\w.]+(\([^()]*\))?', c) else f'!({c})'
def wrap(c): return f'({c})' if ' && ' in c or ' || ' in c or '?' in c else c
def parallel(want, s, types):
    """Assignments that happen at once, in an order that reads every old value before it is replaced."""
    out, want = [], [w for w in want if w[0] != w[1]]
    uses = lambda t, n: re.search(rf'(?<![\w.]){n}\b', t)
    while want:
        for k, (n, t) in enumerate(want):
            if not any(uses(t2, n) for j, (_, t2) in enumerate(want) if j != k): out.append(f'{n} = {t};'); want.pop(k); break
        else:
            n = want[0][0]; old = next(s.names); out.append(f'const {types[n]} {old} = {n};'); want = [want[0]] + [(a, re.sub(rf'(?<![\w.]){n}\b', old, b)) for a, b in want[1:]]
    return out
def flat(X):
    for st in X:
        if isinstance(st, str): yield st
        elif st[0] == 'if': yield st[1]; yield from flat(st[2]); yield from flat(st[3])
        else: yield from flat(st[1]); yield from st[2:]
def uses(X, n): return any(re.search(rf'(?<![\w.]){n}\b', l) for l in flat(X))
def shape_loops(L, after=()):
    """Readable loops: update variables in place, leave out a last 'continue', and use while / do while where they say the same."""
    out = []
    for k, st in enumerate(L):
        rest = L[k + 1:]
        if isinstance(st, str): out.append(st); continue
        if st[0] == 'if': out.append(['if', st[1], shape_loops(st[2], list(rest) + list(after)), shape_loops(st[3], list(rest) + list(after))]); continue
        b = shape_loops(st[1], ['@'])   # inner loops first
        if b and b[-1] == 'continue;': b = b[:-1]
        later = list(rest) + list(after)
        moved = True
        while moved:  # const int n = i + 1; ... i = n;  ->  i += 1
            moved = False
            for x, l in enumerate(b):
                m = isinstance(l, str) and re.fullmatch(r'const \w+ (\w+) = (.*);', l)
                if not m: continue
                for y in range(x + 1, len(b)):
                    a = isinstance(b[y], str) and re.fullmatch(rf'(\w+) = {m[1]};', b[y])
                    if a and not uses(b[x + 1:y] + b[y + 1:], a[1]) and not uses(later, a[1]) and '@' not in later:
                        b = b[:x] + [f'{a[1]} = {m[2]};'] + rename(b[x + 1:y] + b[y + 1:], m[1], a[1]); moved = True; break
                if moved: break
        has = lambda X, w: any((isinstance(z, str) and z == w) or (not isinstance(z, str) and z[0] == 'if' and (has(z[2], w) or has(z[3], w))) for z in X)
        isb = lambda z: not isinstance(z, str) and z[0] == 'if' and z[2] == ['break;'] and not z[3]
        decl = {m[1] for l in b if isinstance(l, str) for m in [re.match(r'(?:const )?\w+ (\w+)(?: =|;)', l)] if m}
        if len(b) >= 2 and b[-1] == 'g.tick();' and isb(b[-2]) and not has(b, 'continue;') and not any(uses([b[-2][1]], n) for n in decl): out.append(['do', b[:-2], f'g.again({negate(b[-2][1])})'])
        elif b and isb(b[0]): out.append(['while', b[1:], negate(b[0][1])])
        else: out.append(['loop', b])
    return out
def rename(X, a, b):
    r = lambda l: re.sub(rf'(?<![\w.]){a}\b', b, l)
    for k, v in list(NEGS.items()): NEGS[r(k)] = r(v)
    return [r(z) if isinstance(z, str) else ['if', r(z[1]), rename(z[2], a, b), rename(z[3], a, b)] if z[0] == 'if' else [z[0], rename(z[1], a, b), *map(r, z[2:])] for z in X]
def plus(X):
    o = []
    for z in X:
        if isinstance(z, str):
            m = re.fullmatch(r'(\w+) = \1 ([+-]) ([\w.]+);', z)
            o.append(f'{m[1]}{m[2]*2};'.replace(m[1] + m[2]*2, m[2]*2 + m[1]) if m and m[3] == '1' else f'{m[1]} {m[2]}= {m[3]};' if m else z)
        elif z[0] == 'if': o.append(['if', z[1], plus(z[2]), plus(z[3])])
        else: o.append([z[0], plus(z[1]), *z[2:]])
    return o
def fold(X, total=None):
    """const int v = load; x = v;  ->  x = load"""
    total = total if total is not None else list(flat(X)); o = []
    for z in X:
        if isinstance(z, str):
            m = re.fullmatch(r'(\w+) = (v\d+);', z); d = o and isinstance(o[-1], str) and m and re.fullmatch(rf'const \w+ {m[2]} = (.*);', o[-1])
            if d and sum(len(re.findall(rf'\b{m[2]}\b', l)) for l in total) == 2: o[-1] = f'{m[1]} = {d[1]};'; continue
            o.append(z)
        elif z[0] == 'if': o.append(['if', z[1], fold(z[2], total), fold(z[3], total)])
        else: o.append([z[0], fold(z[1], total), *z[2:]])
    return o
def ends(X): return bool(X) and (X[-1].startswith(('return', 'continue;', 'break;')) if isinstance(X[-1], str) else X[-1][0] == 'if' and ends(X[-1][2]) and ends(X[-1][3]))
def tidy(L):
    """Join nested ifs that share a branch, drop empty branches, return early instead of nesting."""
    out = []
    for k, st in enumerate(L):
        if isinstance(st, str): out.append(st); continue
        if st[0] == 'loop': out.append(['loop', tidy(st[1])]); continue
        _, c, t, f = st; t, f = tidy(t), tidy(f)
        while True:
            if any(len(X) == 1 and isinstance(X[0], list) and X[0][0] != 'if' for X in (t, f)): break
            if len(t) == 1 and isinstance(t[0], list) and f and t[0][3] == f: c, t, f = f'{wrap(c)} && {wrap(t[0][1])}', t[0][2], f
            elif len(t) == 1 and isinstance(t[0], list) and not f and not t[0][3]: c, t = f'{wrap(c)} && {wrap(t[0][1])}', t[0][2]
            elif len(t) == 1 and isinstance(t[0], list) and f and t[0][2] == f: c, t, f = f'{wrap(c)} && {wrap(negate(t[0][1]))}', t[0][3], f
            elif len(f) == 1 and isinstance(f[0], list) and t and f[0][2] == t: c, t, f = f'{wrap(c)} || {wrap(f[0][1])}', t, f[0][3]
            else: break
        if not t and f: c, t, f = negate(c), f, []
        goes = lambda X: ends(X) and X[-1] == 'continue;'
        if t and f and goes(t) and ends(f): out.append(['if', negate(c), f, []]); out += t
        elif t and f and ends(t): out.append(['if', c, t, []]); out += f
        elif t and f and ends(f): out.append(['if', negate(c), f, []]); out += t
        elif t or f: out.append(['if', c, t, f])
        else: out.append(f'(void)({c});')
    for k, st in enumerate(out):  # what goes round again comes last
        if not isinstance(st, str) and st[0] == 'if' and not st[3] and st[2] and st[2][-1] == 'continue;' and ends(out[k + 1:]): return out[:k] + [['if', negate(st[1]), out[k + 1:], []]] + st[2]
    return out
def lines(L, d=1):
    o = []
    for st in L:
        if isinstance(st, str): o.append('    ' * d + st)
        else:
            one = lambda X: len(X) == 1 and isinstance(X[0], str)
            if st[0] != 'if':
                o += ['    ' * d + {'loop': 'for (;;) {', 'do': 'do {', 'while': f'while ({st[-1]}) {{'}[st[0]]] + lines(st[1], d + 1) + ['    ' * d + (f'}} while ({st[2]});' if st[0] == 'do' else '}')]; continue
            _, c, t, f = st
            if one(t) and not f: o.append('    ' * d + f'if ({c}) {t[0]}'); continue
            o += ['    ' * d + f'if ({c}) {{'] + lines(t, d + 1)
            while len(f) == 1 and isinstance(f[0], list) and f[0][0] == 'if':
                o.append('    ' * d + f'}} else if ({f[0][1]}) {{'); o += lines(f[0][2], d + 1); f = f[0][3]
            if f: o += ['    ' * d + '} else {'] + lines(f, d + 1)
            o.append('    ' * d + '}')
    return o

def execute(a, end):
    types = {}
    for _ in range(60):
        fn = Fn(a, end); fn.ptypes = types; fn.graph(); body = []
        try: fn.run(a, {}, None, body)
        except Retry: continue
        check(body); return fn, body
    raise No('loop variables do not settle')
def depends(n, f, seen=None):
    seen = set() if seen is None else seen
    if id(n) in seen: return False
    seen.add(id(n)); return f(n) or any(depends(x, f, seen) for x in n.args)
def check(body):
    """A clean loop cannot be left for another thread, so it must not wait for one: what ends it has to change by itself."""
    def outs(L, K):
        return any(st[0] == 'ret' or (st[0] in ('brk', 'cont') and st[1] is K) or (st[0] == 'if' and (outs(st[2], K) or outs(st[3], K))) or (st[0] == 'loop' and any(x[0] == 'ret' for x in every(st[2]))) for st in L)
    def every(L):
        for st in L:
            yield st
            if st[0] == 'if': yield from every(st[2]); yield from every(st[3])
            elif st[0] == 'loop': yield from every(st[2])
    def conds(L, K):
        for st in L:
            if st[0] == 'if':
                if outs([st], K): yield st[1]
                yield from conds(st[2], K); yield from conds(st[3], K)
            elif st[0] == 'loop' and outs([st], K): yield from conds(st[2], K)
    for st in every(body):
        if st[0] != 'loop': continue
        mine = {id(p) for p in st[1]['phis'].values()}; moving = lambda n: id(n) in mine
        cs = list(conds(st[2], st[1]))
        if not any(depends(c, moving) for c in cs): raise No('loop waits for something')
        if any(depends(c, lambda n: n.kind == 'load') and not depends(c, lambda n: n.kind == 'lphi') for c in cs): raise No('loop watches a fixed address')
def clean(a, end, name, ret):
    NEGS.clear()
    fn, body = execute(a, end)
    for x in fn.args.values(): x.refs = 0
    p = Printer(fn, ret); p.narrow = set(); p.low = set(); p.refs(body)
    live = set()
    # which parameters are needed, and which only for their low 32 bits
    full, low = set(), set()
    done = set()
    PH = ('lphi', 'xphi')
    fullp, edges = set(), []  # loop variables that need all 64 bits; (variable or argument value, variable it is copied to)
    def scan(n, par=None):
        short = par is not None and par.kind == 'un' and par.op == '(int)'
        if n.kind == 'arg' or n.kind in PH:
            if par is not None and par.kind in PH: edges.append((n, par))
            elif n.kind == 'arg': (low if short else full).add(n.reg)
            elif not short: fullp.add(id(n))
            if n.kind == 'arg': return
        if id(n) in done: return
        done.add(id(n)); [scan(x, n) for x in n.args]
    def walk(L):
        for st in L:
            if st[0] == 'store': scan(st[2]); scan(st[3])
            elif st[0] == 'if': scan(st[1]); walk(st[2]); walk(st[3])
            elif st[0] == 'loop': walk(st[2])
            elif st[0] == 'ret' and ret: scan(st[1 if ret == 'v0' else 2])
            elif st[0] == 'node' and st[1].kind == 'load': scan(st[1])
    walk(body)
    moved = True
    while moved:
        moved = False
        for n, q in edges:
            if n.kind != 'arg' and q.t == 'i64' and id(q) in fullp and id(n) not in fullp: fullp.add(id(n)); moved = True
    for n, q in edges:
        if n.kind == 'arg': (full if q.t == 'i64' and id(q) in fullp or q.t == 'f32' else low).add(n.reg)
        if q.t == 'i64' and id(q) not in fullp: p.low.add(id(q))
        if n.kind != 'arg' and n.t == 'i64' and id(n) not in fullp: p.low.add(id(n))
    p.low |= {id(x) for x in PHIS(body) if x.t == 'i64' and id(x) in p.seen and id(x) not in fullp}
    p.narrow = {r for r in low - full if r in INTARGS}
    usesgp = 'gp' in low | full or fn.usesgp; args = [r for r in INTARGS + FLTARGS if r in low | full]
    types = {r: 'Real' if r[0] == 'f' else 'int' if r in p.narrow else 'int64_t' for r in args}
    # a first argument that is only used as an address is the object
    b = plus(fold(shape_loops(fold(tidy(p.block(body))))))
    if b and b[-1] == 'return;': b.pop()
    ts = [st[1 if ret == 'v0' else 2] for st in rets(body)] if ret else []
    rt = 'void'
    if ret:
        k = {t.t for t in ts}
        rt = 'Real' if k == {'f32'} else 'bool' if k == {'bool'} else 'int' if k <= INTLIKE else 'uint32_t' if k == {'u32'} else 'int64_t'
        if rt == 'int64_t' and any(t.t == 'u32' for t in ts) is False and all(t.t in INTLIKE | {'i64'} for t in ts):
            if all(t.t in INTLIKE or (t.kind == 'arg' and t.reg in p.narrow) for t in ts): rt = 'int'
    text = '\n'.join(lines(b))
    m = {}
    ints, fl = [r for r in args if r in INTARGS], [r for r in args if r in FLTARGS]
    for r in ints: m[r] = 'self' if r == 'a0' and re.search(r'g\.\w+\(a0( [+] [\w]+)?[,)]', text) else {'a0': 'a', 'a1': 'b', 'a2': 'c', 'a3': 'd', 't0': 'e', 't1': 'f', 't2': 'h', 't3': 'k'}[r]
    for k, r in enumerate(fl): m[r] = 'xyzwrstu'[k]
    text = re.sub(r'\b(a[0-3]|t[0-3]|f1[2-9])\b', lambda x: m.get(x[1], x[1]), text)
    sig = f"{rt} {name}(" + ', '.join((['const Memory &g'] if 'g.' in text else []) + [f'{types[r]} {m[r]}' for r in args]) + ')'
    return dict(a=a, name=name, sig=sig, text=text, args=[(r, types[r]) for r in args], ret=ret or '-', rt=rt, mem='g.' in text, gp=usesgp, wrote=fn.wrote, calls=fn.calls, end=max(fn.ins) + 4, count=len(fn.ins))
def PHIS(L):
    for st in L:
        if st[0] == 'if': yield from PHIS(st[2]); yield from PHIS(st[3])
        elif st[0] == 'loop': yield from [*st[1]['phis'].values(), *st[1]['xphi'].values()]; yield from PHIS(st[2])
def rets(L):
    for st in L:
        if st[0] == 'ret': yield st
        elif st[0] == 'if': yield from rets(st[2]); yield from rets(st[3])
        elif st[0] == 'loop': yield from rets(st[2])

if __name__ == '__main__' and sys.argv[1:] == ['--switch-tables']:   # for the fuzz: the table words, which the game never writes
    fin = {int(r['Start'], 16): int(r['End'], 16) for r in csv.DictReader(open(ROOT + '/config/SLPM_659.67_functions.final.csv', encoding="utf-8"))}
    for a, w in sorted(switch_tables({a: e for a, e in fin.items() if a < 0x310000}).items()): print(f'{{0x{a:x}u, 0x{w:x}u}},')
