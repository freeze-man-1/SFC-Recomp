#!/usr/bin/env python3
"""Translate a VU1 micro-memory image (vu1_<hash>.bin, PS2X_VU1_LOG=1) to C++.

    lift_vu1.py name image.bin entryPc[,entryPc...] out.cpp

Pipeline timing (stalls, MAC/clip flag latency, Q/P latency) is resolved here: every basic block is emitted
once per distinct pipeline state it can be entered in. Resume points after an E bit are entries too, JR targets
are the constants the program loads into the jump register. Anything else leaves through `bail`, and the
interpreter continues from there. Cycle counts leave out waiting for an earlier XGKICK.
"""
import sys, struct

name, path, entries, out = sys.argv[1], sys.argv[2], [int(x, 0) for x in sys.argv[3].split(',')], sys.argv[4]
code = open(path, 'rb').read()
PAIRS = len(code) // 8
W = [struct.unpack_from('<II', code, i * 8) for i in range(PAIRS)]  # (lower, upper)
END = 8 * max(i + 1 for i in range(PAIRS) if W[i] != (0, 0))
s11 = lambda x: (x & 0x7FF) - 0x800 if x & 0x400 else x & 0x7FF
lane = lambda c: 8 >> c          # dest-mask bit of component c
class Unsupported(Exception): pass

def lanes(d): return [c for c in range(4) if d & lane(c)]
def imm(d): return sum(1 << c for c in lanes(d))  # blend immediate
def shuf(c): return f'_MM_SHUFFLE({c},{c},{c},{c})'

# ---- decoding: reads/writes used for hazards -------------------------------------------------------------
def upper(u):
    d, t, s, f, op = u >> 21 & 15, u >> 16 & 31, u >> 11 & 31, u >> 6 & 31, u & 63
    r = dict(reads=[], vf=None, acc=0, kind=None, d=d, s=s, t=t, fd=f)
    arith = lambda g: ['ADD', 'SUB', 'MADD', 'MSUB', 'MAX', 'MINI', 'MUL'][g]
    if op <= 0x2F:
        r['reads'].append((s, d)); r['vf'] = (f, d)
        if op <= 0x1B: r['kind'], r['src'] = arith(op >> 2), ('bc', t, op & 3); r['reads'].append((t, lane(op & 3)))
        elif op <= 0x1F: r['kind'], r['src'] = ['MUL', 'MAX', 'MUL', 'MINI'][op & 3], ('q' if op == 0x1C else 'i',)
        elif op <= 0x27: r['kind'], r['src'] = ['ADD', 'MADD', 'ADD', 'MADD', 'SUB', 'MSUB', 'SUB', 'MSUB'][op & 7], ('qi'[op >> 1 & 1],)
        else:
            r['kind'] = ['ADD', 'MADD', 'MUL', 'MAX', 'SUB', 'MSUB', 'OPMSUB', 'MINI'][op & 7]; r['src'] = ('vf', t)
            r['reads'].append((t, 14 if op == 0x2E else d))
        return r
    if op < 0x3C: raise Unsupported(f'upper {u:08x}')
    x = (u & 3) | (u >> 4 & 0x7C)
    if x in (0x2F, 0x30): return r
    if x <= 0x0F or 0x18 <= x <= 0x1C or x == 0x1E or 0x20 <= x <= 0x2A or 0x2C <= x <= 0x2E:
        r['reads'].append((s, d)); r['acc'] = d
        if x <= 0x1B: r['kind'], r['src'] = arith(x >> 2), ('bc', t, x & 3); r['reads'].append((t, lane(x & 3)))
        elif x == 0x1C: r['kind'], r['src'] = 'MUL', ('q',)
        elif x == 0x1E: r['kind'], r['src'] = 'MUL', ('i',)
        elif x <= 0x27: r['kind'], r['src'] = ['ADD', 'MADD', 'ADD', 'MADD', 'SUB', 'MSUB', 'SUB', 'MSUB'][x & 7], ('qi'[x >> 1 & 1],)
        else:
            r['kind'] = {0x28: 'ADD', 0x29: 'MADD', 0x2A: 'MUL', 0x2C: 'SUB', 0x2D: 'MSUB', 0x2E: 'OPMULA'}[x]; r['src'] = ('vf', t)
            r['reads'].append((t, 14 if x == 0x2E else d))
    elif 0x10 <= x <= 0x17 or x == 0x1D:
        r['reads'].append((s, d)); r['vf'] = (t, d)
        r['kind'] = 'ABS' if x == 0x1D else ('ITOF' if x < 0x14 else 'FTOI'); r['sh'] = [0, 4, 12, 15][x & 3]
    elif x == 0x1F: r['reads'] += [(s, 14), (t, 1)]; r['kind'] = 'CLIP'
    else: raise Unsupported(f'upper {u:08x}')
    return r

def lower(l):
    d, t, s, f, op = l >> 21 & 15, l >> 16 & 31, l >> 11 & 31, l >> 6 & 31, l >> 25
    it, is_, id_ = t & 15, s & 15, f & 15
    r = dict(reads=[], vf=None, vir=set(), viw=None, vilat=1, vflat=4, kind=None, d=d, s=s, t=t, it=it, is_=is_, id=id_, imm=s11(l), raw=l, delay=False, br=False)
    def set_(kind, vir=(), viw=None, vf=None, reads=(), **k):
        r.update(kind=kind, vir={v for v in vir if v}, viw=viw or None, vf=vf if vf and vf[0] and vf[1] else None, reads=list(reads), **k); return r
    if l in (0, 0x8000033C): return r
    if op == 0x00: return set_('LQ', [is_], vf=(t, d))
    if op == 0x01: return set_('SQ', [it], reads=[(s, d)])
    if op == 0x04: return set_('ILW', [is_], it, vilat=4)
    if op == 0x05: return set_('ISW', [is_, it])
    if op in (8, 9): return set_('IADDIU' if op == 8 else 'ISUBIU', [is_], it, delay=True, imm=(l & 0x7FF) | (l >> 10 & 0x7800))
    if op in (0x10, 0x12, 0x13): return set_({0x10: 'FCEQ', 0x12: 'FCAND', 0x13: 'FCOR'}[op], viw=1)
    if op == 0x11: return set_('FCSET')
    if op in (0x18, 0x1A, 0x1B): return set_({0x18: 'FMEQ', 0x1A: 'FMAND', 0x1B: 'FMOR'}[op], [is_], it)
    if op == 0x1C: return set_('FCGET', viw=it)
    if op == 0x20: return set_('B', br=True)
    if op == 0x21: return set_('BAL', viw=it, br=True)
    if op == 0x24: return set_('JR', [is_], br=True)
    if op == 0x25: return set_('JALR', [is_], it, br=True)
    if op in (0x28, 0x29): return set_('IBEQ' if op == 0x28 else 'IBNE', [is_, it], br=True)
    if 0x2C <= op <= 0x2F: return set_(['IBLTZ', 'IBGTZ', 'IBLEZ', 'IBGEZ'][op & 3], [is_], br=True)
    if op != 0x40: raise Unsupported(f'lower {l:08x}')
    g = l & 63
    if g in (0x30, 0x31, 0x34, 0x35): return set_({0x30: 'IADD', 0x31: 'ISUB', 0x34: 'IAND', 0x35: 'IOR'}[g], [is_, it], id_, delay=True)
    if g == 0x32: return set_('IADDIU', [is_], it, delay=True, imm=f - 32 if f & 16 else f)
    if g < 0x3C: raise Unsupported(f'lower {l:08x}')
    x = (l & 3) | (l >> 4 & 0x7C); fs, ft = l >> 21 & 3, l >> 23 & 3; r['fsf'], r['ftf'] = fs, ft
    if x == 0x30: return set_('MOVE', vf=(t, d), reads=[(s, d)])
    if x == 0x31: return set_('MR32', vf=(t, d), reads=[(s, 15)])
    if x in (0x34, 0x36): return set_('LQI' if x == 0x34 else 'LQD', [is_], is_, vf=(t, d), delay=True)
    if x in (0x35, 0x37): return set_('SQI' if x == 0x35 else 'SQD', [it], it, reads=[(s, d)], delay=True)
    if x in (0x38, 0x3A): return set_('DIV' if x == 0x38 else 'RSQRT', reads=[(s, lane(fs)), (t, lane(ft))], qlat=7 if x == 0x38 else 13)
    if x == 0x39: return set_('SQRT', reads=[(t, lane(ft))], qlat=7)
    if x == 0x3B: return set_('WAITQ')
    if x == 0x3C: return set_('MTIR', viw=it, reads=[(s, lane(fs))], delay=True)
    if x == 0x3D: return set_('MFIR', [is_], vf=(t, d))
    if x == 0x3E: return set_('ILWR', [is_], it, vilat=4)
    if x == 0x3F: return set_('ISWR', [is_, it])
    if x == 0x64: return set_('MFP', vf=(t, d))
    if x in (0x68, 0x69): return set_('XTOP' if x == 0x68 else 'XITOP', viw=it)
    if x == 0x6C: return set_('XGKICK', [is_])
    if x == 0x7B: return set_('WAITP')
    P = {0x70: ('ESADD', 11, 14), 0x71: ('ERSADD', 18, 14), 0x72: ('ELENG', 18, 14), 0x73: ('ERLENG', 24, 14), 0x76: ('ESUM', 12, 15),
         0x77: ('ERSQRT', 18, 0), 0x78: ('ESQRT', 12, 0), 0x7A: ('ERCPR', 12, 0)}
    if x in P: return set_(P[x][0], reads=[(s, P[x][2] or lane(fs))], plat=P[x][1])
    raise Unsupported(f'lower {l:08x}')

NOFLAG = {None, 'MAX', 'MINI', 'ABS', 'ITOF', 'FTOI', 'CLIP'}
cache = {}
def decode(i):
    if i not in cache:
        lo, up = W[i]
        cache[i] = (upper(up), dict(reads=[], vf=None, vir=set(), viw=None, kind='LOI', delay=False, br=False, val=lo) if up >> 31 else lower(lo), up >> 30 & 1)
    return cache[i]

# ---- one block for one entry pipeline state --------------------------------------------------------------
CLEAN = ((), (), 0, (), 0, (), 0)  # vf ready, vi ready, q left, p left, efu busy, flags pending, vi branch backup
class Block: pass
jumpRegs = set()

def build(pc, st):
    b = Block(); b.pc, b.st, b.code, b.succ, b.end = pc, st, [], [], None
    b.macReads, b.macWrites, b.used = [], [], set()
    vf, vi = {k: v for k, v in st[0]}, {k: v for k, v in st[1]}
    q, efu, flags = st[2] or None, list(st[3]), []
    busy, backup = st[4], st[6]
    n = {'m': 0, 'c': 0}
    for left, k in st[5]:
        flags.append([left, k, f'{k.upper()}{n[k]}', ('slot', n[k]) if k == 'm' else None]); n[k] += 1
    mac = ('mac',)                # where the visible MAC value comes from
    c, e, w, clean = 0, b.code.append, 0, set()
    cycles0 = 0
    branch, ending, i, first = None, False, pc // 8, True
    while True:
        if i >= PAIRS: raise Unsupported('past the end')
        U, L, E = decode(i); b.used.add(i)
        ready = c
        for r in (U, L):
            for reg, d in r['reads']:
                for k in lanes(d): ready = max(ready, vf.get((reg, k), 0))
        for r in L['vir']: ready = max(ready, vi.get(r, 0))
        kind = L['kind']
        if kind in ('DIV', 'SQRT', 'RSQRT', 'WAITQ') and q is not None: ready = max(ready, q)
        if 'plat' in L: ready = max(ready, busy)
        if kind == 'WAITP':
            for x in efu: ready = max(ready, x)
        if 'plat' in L or kind == 'WAITP': ready = max(ready, busy)
        c = ready
        for x in [x for x in flags if x[0] <= c]:
            flags.remove(x)
            if x[1] == 'm': mac = x[3]; e(f'mac = {x[2]};')
            else: e(f'clip = {x[2]};')
        if q is not None and q <= c: e('q = qp;'); q = None
        for x in [x for x in efu if x <= c]:
            efu.remove(x); e('p = pp;' if not efu else 'p = pp0;')
        e(f'// {i*8:04x}: {W[i][1]:08x} {W[i][0]:08x}')
        N = lambda r: f'v[{r}]' if r in clean or r == 0 else f'N(v[{r}])'
        post = []
        # upper
        uk = U['kind']; d = U['d']
        if uk == 'CLIP':
            e(f'wc = ((wc << 6) | clipFlags(v[{U["s"]}], v[{U["t"]}])) & 0xFFFFFFu;')
            e(f'const uint32_t c{w} = wc;'); flags.append([c + 4, 'c', f'c{w}', None, c]); w += 1
        elif uk:
            s = N(U['s']); src = U.get('src')
            if src: o = {'bc': lambda: f'_mm_shuffle_ps({N(src[1])}, {N(src[1])}, {shuf(src[2])})' if src[1] in clean or src[1] == 0 else f'B<{src[2]}>(v[{src[1]}])',
                         'q': lambda: '_mm_set1_ps(q)', 'i': lambda: '_mm_set1_ps(ival)', 'vf': lambda: N(src[1])}[src[0]]()
            if uk in ('ADD', 'SUB', 'MUL'): x = f'_mm_{uk.lower()}_ps({s}, {o})'
            elif uk in ('MADD', 'MSUB'): x = f'_mm_{uk[1:].lower()}_ps(acc, _mm_mul_ps({s}, {o}))'
            elif uk == 'OPMULA': x = f'_mm_mul_ps(R1({s}), R2({o}))'
            elif uk == 'OPMSUB': x = f'_mm_sub_ps(acc, _mm_mul_ps(R1({s}), R2({o})))'
            elif uk in ('MAX', 'MINI'): x = f'_mm_{uk[:3].lower()}_ps(Z({s}), Z({o}))'
            elif uk == 'ABS': x = f'_mm_and_ps(Z({s}), _mm_castsi128_ps(_mm_set1_epi32(0x7FFFFFFF)))'
            elif uk == 'ITOF': x = f'_mm_mul_ps(_mm_cvtepi32_ps(_mm_castps_si128(v[{U["s"]}])), _mm_set1_ps({1.0/(1<<U["sh"])!r}f))'
            else: x = f'ftoi(_mm_mul_ps({s}, _mm_set1_ps({float(1<<U["sh"])!r}f)))'
            e(f'const __m128 u{w} = {"fmac(" + x + ")" if uk not in NOFLAG else x};')
            if uk not in NOFLAG and d:
                b.macWrites.append(w); e(f'@M{w}@const uint32_t m{w} = macFlags<{d}>(u{w});')
                flags.append([c + 4, 'm', f'm{w}', ('w', w), c])
            if U['acc']: post.append(f'acc = u{w};' if d == 15 else f'acc = _mm_blend_ps(acc, u{w}, {imm(d)});')
            elif U['vf'][0] and d:
                r = U['vf'][0]
                post.append((f'v[{r}] = u{w};' if d == 15 else f'v[{r}] = _mm_blend_ps(v[{r}], u{w}, {imm(d)});', r))
            w += 1
        uw = U['vf'] if U['vf'] and U['vf'][0] and U['vf'][1] else None
        # lower: reads the registers as they were before this pair
        lw = L['vf'] if L['vf'] else None
        supp = bool(uw and lw and uw[0] == lw[0])
        vival = None; s, t, is_, it = L.get('s'), L.get('t'), L.get('is_'), L.get('it')
        def branchVi(r): return f'vb{backup}' if backup and backup == r else f'vi[{r}]'
        addr = lambda r, im: f'ADDR(vi[{r}] + {im})'
        def loadv(x):
            if lw and not supp:
                e(f'const __m128 l{i} = {x};'); r, dd = lw
                post.append((f'v[{r}] = l{i};' if dd == 15 else f'v[{r}] = _mm_blend_ps(v[{r}], l{i}, {imm(dd)});', -r))
        storev = lambda a, r, dd: e(f'store({a}, v[{r}], {imm(dd)});' if dd != 15 else f'_mm_storeu_ps(reinterpret_cast<float *>(data + {a}), v[{r}]);') if dd else None
        comp = next((k for k in range(4) if L.get('d', 0) & lane(k)), 3)
        F = lambda r, k: f'lane<{k}>({N(r)})'
        nxt = None
        if kind == 'LOI': post.append(f'ival = {"F(0x%08xu)" % L["val"]};')
        elif kind == 'LQ': loadv(f'load({addr(is_, L["imm"])})') if lw else None
        elif kind == 'SQ': storev(addr(it, L['imm']), s, L['d'])
        elif kind in ('ILW', 'ILWR'): vival = f'int16_t(word(ADDR(vi[{is_}] + {L["imm"] if kind == "ILW" else 0}) + {comp*4}))'
        elif kind in ('ISW', 'ISWR'): e(f'storeInt({addr(is_, L["imm"] if kind == "ISW" else 0)}, uint16_t(vi[{it}]), {imm(L["d"])});')
        elif kind == 'IADDIU': vival = f'int16_t(vi[{is_}] + {L["imm"]})'
        elif kind == 'ISUBIU': vival = f'int16_t(vi[{is_}] - {L["imm"]})'
        elif kind == 'FCEQ': vival = f'clip == 0x{L["raw"] & 0xFFFFFF:x}u'
        elif kind == 'FCAND': vival = f'(clip & 0x{L["raw"] & 0xFFFFFF:x}u) != 0u'
        elif kind == 'FCOR': vival = f'(clip | 0x{L["raw"] & 0xFFFFFF:x}u) == 0xFFFFFFu'
        elif kind == 'FCGET': vival = 'int32_t(clip & 0xFFFu)'
        elif kind == 'FCSET':
            flags[:] = [x for x in flags if not (x[1] == 'c' and len(x) > 4 and x[4] == c)]
            e(f'wc = 0x{L["raw"] & 0xFFFFFF:x}u;'); e(f'const uint32_t c{w} = wc;'); flags.append([c + 4, 'c', f'c{w}', None, c]); w += 1
        elif kind in ('FMEQ', 'FMAND', 'FMOR'):
            b.macReads.append(mac)
            vival = {'FMEQ': f'(mac & 0xFFFFu) == uint32_t(uint16_t(vi[{is_}]))', 'FMAND': f'int32_t(mac & uint32_t(uint16_t(vi[{is_}])))', 'FMOR': f'int32_t(mac | uint32_t(uint16_t(vi[{is_}])))'}[kind]
        elif kind in ('IADD', 'ISUB'): vival = f'int16_t(vi[{is_}] {"+" if kind == "IADD" else "-"} vi[{it}])'
        elif kind in ('IAND', 'IOR'): vival = f'vi[{is_}] {"&" if kind == "IAND" else "|"} vi[{it}]'
        elif kind == 'MOVE': loadv(f'v[{s}]')
        elif kind == 'MR32': loadv(f'_mm_shuffle_ps(v[{s}], v[{s}], _MM_SHUFFLE(0,3,2,1))')
        elif kind == 'LQI': loadv(f'load(ADDR(uint16_t(vi[{is_}])))') if lw else None; vival = f'int16_t(vi[{is_}] + 1)'
        elif kind == 'LQD':
            e(f'const int32_t a{i} = int16_t(vi[{is_}] - {1 if is_ else 0});'); loadv(f'load(ADDR(uint16_t(a{i})))') if lw else None; vival = f'a{i}'
        elif kind == 'SQI': storev(f'ADDR(uint16_t(vi[{it}]))', s, L['d']); vival = f'int16_t(vi[{it}] + 1)'
        elif kind == 'SQD':
            e(f'const int32_t a{i} = int16_t(vi[{it}] - {1 if it else 0});'); storev(f'ADDR(uint16_t(a{i}))', s, L['d']); vival = f'a{i}'
        elif kind == 'DIV': e(f'qp = vuDiv({F(s, L["fsf"])}, {F(t, L["ftf"])});')
        elif kind == 'SQRT': e(f'qp = vuSqrt({F(t, L["ftf"])});')
        elif kind == 'RSQRT': e(f'qp = vuRsqrt({F(s, L["fsf"])}, {F(t, L["ftf"])});')
        elif kind == 'MTIR': vival = f'int16_t(_mm_extract_epi32(_mm_castps_si128(v[{s}]), {L["fsf"]}))'
        elif kind == 'MFIR': loadv(f'_mm_castsi128_ps(_mm_set1_epi32(int16_t(vi[{is_}])))')
        elif kind == 'MFP': loadv('_mm_set1_ps(p)')
        elif kind == 'XTOP': vival = 'int32_t(st.top & 0x3FFu)'
        elif kind == 'XITOP': vival = 'int32_t(st.itop & 0x3FFu)'
        elif kind == 'XGKICK': e(f'if (!KICK(vi[{is_}])) {{ st.pc = 0x{i*8+8:x}u; goto leave; }}')
        elif kind in ('WAITQ', 'WAITP', None): pass
        elif 'plat' in L:
            if efu: e('pp0 = pp;')
            e(f'pp = efu{kind}({N(s)}' + (f', {L["fsf"]});' if kind in ('ERSQRT', 'ESQRT', 'ERCPR') else ');'))
        elif L['br']:
            if branch: raise Unsupported(f'branch in delay slot {i*8:x}')
            tg = (i * 8 + 8 + L['imm'] * 8) & 0x3FFF
            if kind in ('B', 'BAL'): nxt = ('always', tg)
            elif kind in ('JR', 'JALR'): e(f'jump = (uint32_t(uint16_t({branchVi(is_)})) * 8u) & 0x3FFFu;'); nxt = ('jump', is_); jumpRegs.add(is_)
            else:
                a, bb = f'int16_t({branchVi(is_)})', f'int16_t({branchVi(it)})'
                cond = {'IBEQ': f'{a} == {bb}', 'IBNE': f'{a} != {bb}', 'IBLTZ': f'{a} < 0', 'IBGTZ': f'{a} > 0', 'IBLEZ': f'{a} <= 0', 'IBGEZ': f'{a} >= 0'}[kind]
                e(f'taken = {cond};'); nxt = ('cond', tg)
            if kind in ('BAL', 'JALR'): vival = f'{i + 2}'
        else: raise Unsupported(kind)
        # writes
        backup = 0
        viw = L['viw']
        if viw:
            if L['delay']: e(f'vb{viw} = vi[{viw}];'); backup = viw
            if vival is not None: e(f'vi[{viw}] = {vival};')
            vi[viw] = c + L['vilat']
        for x in post:
            e(x if isinstance(x, str) else x[0])
        for x in post:
            if isinstance(x, tuple):
                r = abs(x[1])
                isclean = x[1] > 0 and uk not in ('ITOF', 'FTOI')
                if not isclean: clean.discard(r)
                elif U['d'] == 15: clean.add(r)
        if lw and not supp:
            for k in lanes(lw[1]): vf[(lw[0], k)] = c + L['vflat']
        if uw:
            for k in lanes(uw[1]): vf[(uw[0], k)] = c + 4
        if 'qlat' in L: q = c + L['qlat']
        if 'plat' in L: efu.append(c + L['plat']); busy = c + L['plat'] - 1
        c += 1
        done, i = i, i + 1
        was = branch; branch = nxt
        if ending or was:   # delay slot executed
            break
        if E: ending = True
    if E and not ending: raise Unsupported('E bit in a branch delay slot')
    # commit what is ready at the end of the block, then describe the rest relative to it
    e(f'cycles += {c};')
    if ending:
        last = c
        for x in sorted(flags, key=lambda x: x[0]):
            if x[1] == 'm': mac = x[3]; e(f'mac = {x[2]};')
            else: e(f'clip = {x[2]};')
            last = max(last, x[0])
        if q is not None: e('q = qp;'); last = max(last, q)
        if efu: e('p = pp;'); last = max(last, max(efu))
        for x in list(vf.values()) + list(vi.values()): last = max(last, x)
        if last > c: e(f'cycles += {last - c};')
        b.exitMap = [mac]
        tgt = None
        if was and was[0] == 'jump': e('st.pc = jump;')
        elif was and was[0] == 'cond': e(f'st.pc = taken ? 0x{was[1]:x}u : 0x{i*8 & 0x3FFF:x}u;')
        else:
            tgt = was[1] if was else i * 8 & 0x3FFF; e(f'st.pc = 0x{tgt:x}u;')
        e('goto leave;'); b.end = [tgt] if tgt is not None else ([was[1], i * 8] if was[0] == 'cond' else []); return b
    rel = lambda m: tuple(sorted((k, x - c) for k, x in m.items() if x > c))
    pend, nm, nc, moves = [], 0, 0, []
    b.exitMap = [mac]
    for x in sorted(flags, key=lambda x: x[0]):
        if x[0] <= c:
            if x[1] == 'm': mac = x[3]; e(f'mac = {x[2]};'); b.exitMap[0] = mac
            else: e(f'clip = {x[2]};')
            continue
        k = nm if x[1] == 'm' else nc
        moves.append((f'{x[1].upper()}{k}', x[2]))
        if x[1] == 'm': b.exitMap.append(x[3]); nm += 1
        else: nc += 1
        pend.append((x[0] - c, x[1]))
    for a, x in moves:
        if a != x: e(f'{a} = {x};')
    if q is not None and q <= c: e('q = qp;'); q = None
    for x in [x for x in efu if x <= c]: efu.remove(x); e('p = pp;' if not efu else 'p = pp0;')
    ns = (rel(vf), rel(vi), q - c if q is not None else 0, tuple(x - c for x in efu), max(0, busy - c), tuple(pend), backup)
    if was[0] == 'always': b.succ = [(was[1], ns)]
    elif was[0] == 'cond': b.succ = [(was[1], ns), (i * 8 & 0x3FFF, ns)]
    else: b.succ = [('jump', ns)]
    b.kind = was[0]
    return b

# ---- exploration -----------------------------------------------------------------------------------------
def constants(regs):
    """What a jump register can hold: constants, return addresses (BAL), and copies of other registers holding those."""
    regs, res = set(regs), set()
    while True:
        more = set()
        for i in range(PAIRS):
            lo, up = W[i]
            if up >> 31 or lo in (0, 0x8000033C): continue
            it, is_ = lo >> 16 & 15, lo >> 11 & 15
            if lo >> 25 == 8 and it in regs and is_ == 0:
                k = ((lo & 0x7FF) | (lo >> 10 & 0x7800)) * 8
                if k < END: res.add(k)
            elif lo >> 25 == 0x21 and it in regs: res.add((i + 2) * 8)
            elif lo >> 25 == 0x40 and lo & 63 in (0x30, 0x35) and (lo >> 6 & 15) in regs and 0 in (it, is_): more |= {it, is_} - {0}
        if more <= regs: return sorted(res)
        regs |= more

blocks, work, resume, targets = {}, [(x, CLEAN) for x in entries], set(entries), []
bad = {}
def run():
    while work:
        k = work.pop()
        if k in blocks or k[0] in bad: continue
        try: b = build(*k)
        except Unsupported as x: bad[k[0]] = str(x); continue
        blocks[k] = b
        if b.end:
            for x in b.end:
                if x not in resume: resume.add(x); work.append((x, CLEAN))
        for pc, ns in b.succ:
            for t in (targets if pc == 'jump' else [pc]): work.append((t, ns))
run()
while True:   # jump registers become known while exploring
    t = constants(jumpRegs)
    if t == targets: break
    targets = t
    for b in blocks.values():
        for pc, ns in b.succ:
            if pc == 'jump': work += [(x, ns) for x in targets]
    run()
ids = {k: n for n, k in enumerate(blocks)}
# MAC liveness: entry slots (0 = mac, 1.. = M0..) and in-block writes
live, need, changed = {k: set() for k in blocks}, {k: set() for k in blocks}, True
slot = lambda x: 0 if x == ('mac',) else x[1] + 1 if x[0] == 'slot' else None
while changed:
    changed = False
    for k, b in blocks.items():
        want = set(b.macReads)
        outs = set()
        for pc, ns in b.succ:
            for t in (targets if pc == 'jump' else [pc]): outs |= live.get((t, ns), set())
        if b.end: outs.add(0)
        want |= {b.exitMap[o] for o in outs if o < len(b.exitMap)}
        en = {slot(x) for x in want if slot(x) is not None}; wr = {x[1] for x in want if x[0] == 'w'}
        if en - live[k] or wr - need[k]: live[k] |= en; need[k] |= wr; changed = True
used = sorted(set().union(*(b.used for b in blocks.values())))
ranges, j = [], 0
while j < len(used):
    h = j
    while h + 1 < len(used) and used[h + 1] == used[h] + 1: h += 1
    ranges.append((used[j] * 8, (used[h] - used[j] + 1) * 8)); j = h + 1
h = 0xcbf29ce484222325
for a, n in ranges:
    for x in code[a:a + n]: h = ((h ^ x) * 0x100000001b3) & (1 << 64) - 1
import re
o = []
o.append(f'// Generated by tools/vu1/lift_vu1.py. Do not edit.\n#include "auto_common.h"\n\nnamespace ps2x::vu1\n{{\n    namespace\n    {{')
o.append('        constexpr CodeRange kRanges[] = {' + ', '.join(f'{{0x{a:x}u, 0x{n:x}u}}' for a, n in ranges) + '};')
o.append('        constexpr uint32_t kEntries[] = {' + ', '.join(f'0x{x:x}u' for x in sorted(resume) if (x, CLEAN) in blocks) + '};\n    }\n')
o.append(f'    uint64_t {name}(NativeContext &context)\n    {{\n        AUTO_PROLOGUE\n        switch (st.pc)\n        {{')
for x in sorted(resume):
    if (x, CLEAN) in blocks: o.append(f'        case 0x{x:x}u: goto b{ids[(x, CLEAN)]};')
o.append('        default: goto bail;\n        }')
def go(k, ind, frm):
    back = 'if (++guard > 1000000u) { st.pc = 0x%xu; goto bail; } ' % k[0] if k[0] <= frm else ''
    return f'{ind}{back}goto b{ids[k]};' if k in ids else f'{ind}{{ st.pc = 0x{k[0]:x}u; goto bail; }}'
for k, b in blocks.items():
    o.append(f'    b{ids[k]}: // {k[0]:04x}\n        {{')
    dead = [x for x in b.macWrites if x not in need[k]]
    for x in b.code:
        m = re.match(r'@M(\d+)@(.*)', x)
        if m:
            if int(m[1]) in dead: continue
            x = m[2]
        m = re.match(r'(?:mac|M\d+) = (m)(\d+);$', x)
        if m and int(m[2]) in dead: continue
        o.append('            ' + x)
    o.append('        }')
    if b.end is None:
        if b.kind == 'cond':
            o.append('        if (taken) { ' + go(b.succ[0], '', k[0]) + ' }'); o.append(go(b.succ[1], '        ', k[0]))
        elif b.kind == 'always': o.append(go(b.succ[0], '        ', k[0]))
        else:
            o.append('        switch (jump)\n        {')
            for t in targets: o.append(f'        case 0x{t:x}u: ' + go((t, b.succ[0][1]), '', k[0]))
            o.append('        default: st.pc = jump; goto bail;\n        }')
o.append('        AUTO_EPILOGUE\n    }\n')
o.append(f'    constexpr AutoProgram k_{name} = {{"{name}", 0x{h:016x}ull, kRanges, {len(ranges)}u, kEntries, uint32_t(sizeof(kEntries) / sizeof(kEntries[0])), {name}}};')
o.append(f'    const AutoProgram &{name}Program() {{ return k_{name}; }}\n}}')
open(out, 'w', encoding="utf-8").write('\n'.join(o) + '\n')
print(name, 'blocks', len(blocks), 'distinct', len({k[0] for k in blocks}), 'pairs', sum(len(b.used) for b in blocks.values()), 'of', len(used), 'resume', [hex(x) for x in resume], 'targets', [hex(x) for x in targets], 'bad', {hex(k): v for k, v in bad.items()})
