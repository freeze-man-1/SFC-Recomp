#!/usr/bin/env -S python3 -P
"""Lift recompiled functions into native C++ with registers as locals.

Reads recomp/output, writes overrides/native_auto/*.cpp + table.inc. A lifted function leaves exactly
the guest state the original does (registers, HI/LO, FPU, memory, cycles, pc). Functions using
features the lifter does not model are skipped, as is every address already claimed by an override.
Lifted functions call each other directly. Small functions that call nothing are inlined and share the
caller's registers; for larger call trees only the registers the tree can touch go through the context.
"""
import glob, os, re, sys, collections
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC, OUT = os.environ.get('RECOMP_DIR', ROOT + '/recomp/output'), os.environ.get('AUTO_DIR', ROOT + '/overrides/native_auto')
PER_FILE = 18000     # lines of lifted bodies per file: files of one size compile evenly in parallel
DIRECT_LINES = 200   # longest body (in lines) with a version that takes its arguments in registers; in larger ones the call costs little
INLINE_LINES = 60  # longest body (in lines) of a function that is inlined at its call sites
UNTESTABLE = set()  # addresses that must stay recompiled because they cannot be compared
N = 'zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 s0 s1 s2 s3 s4 s5 s6 s7 t8 t9 k0 k1 gp sp fp ra'.split()
BAD = re.compile(r'lookupFunction|handleTrap|LLBit\(ctx, |ps2_stubs::|ps2_syscalls::|ps2_stub_|FPU_SET_ACC')
# Registers the lifter does not cache in locals: the body works on the context, as the original does.
PLAIN = r'ctx->(?:vu0_\w+|vi|sa|hi1|lo1|cop0_\w+)\b'
OK_CTX = re.compile(r'ctx->(?:pc|r\[\d+\]|in_delay_slot|branch_pc|fcr31|hi|lo|f\[\d+\])(?!\w)|' + PLAIN)
ERET = re.compile(r'if \(ctx->cop0_status & 0x4\) \{\s*ctx->pc = ctx->cop0_errorepc;\s*ctx->cop0_status &= ~0x4;\s*\} else \{\s*ctx->pc = ctx->cop0_epc;\s*ctx->cop0_status &= ~0x2;\s*\}\s*runtime->clearLLBit\(ctx\);')

def exceptions(body):
    """Exceptions read pc, in_delay_slot and branch_pc from the context: pass the values they have there."""
    pc = delay = branch = None
    out = []
    for l in body.split('\n'):
        for x in re.finditer(r'ctx->(pc|in_delay_slot|branch_pc) = (\w+);', l):
            if x[1] == 'pc': pc = x[2]
            elif x[1] == 'branch_pc': branch = x[2]
            else: delay = x[2] == 'true'
        at = f'{pc}, {branch if delay else 0}'
        l = l.replace('runtime->handleBreak(rdram, ctx);', f'sfcBreak(rdram, ctx, runtime, {at});')
        l = re.sub(r'runtime->SignalException\(ctx, (\w+)\);', rf'sfcSignal(ctx, runtime, {at}, \1);', l)
        if re.search('sfcBreak|sfcSignal', l) and not re.fullmatch('0x[0-9A-Fa-f]+u', pc or ''): raise ValueError('exception without pc')
        out.append(l)
    return '\n'.join(out)

CLEAN = ROOT + '/overrides/clean'
SCRUB = os.environ.get('SFC_SCRUB')  # fuzz builds: registers a clean function drops get a fixed value on both sides
def cleaned(r, c):
    """Replace a lifted body by a call to its clean version (leaves.py)."""
    addr, name, header, ret, rt, mem, params, dropped, _ = c
    ps = [x.split(':') for x in params.split(',') if x]
    call = ', '.join((['sfc::Memory{rdram, ctx, runtime' + (', (int)gp' if mem == '2' else '') + '}'] if mem != '0' else []) + [f'({t}){n}' if n[0] != 'f' else n for n, t in ps])
    call = f"sfc::{name}({call})"
    body = {'-': f'    {call};', 'v0': f'    v0 = (uint64_t)(int64_t){call};', 'f0': f'    f0 = {call}.v;'}[ret].split('\n')
    r['wr'] = {2} if ret == 'v0' else set(); r['fs'] = {int(n[1:]) for n, t in ps if n[0] == 'f'} | ({0} if ret == 'f0' else set()); r['hl'] = set()
    r['rd'] = {31} | {N.index(n) for n, t in ps if n[0] != 'f'} | ({28} if mem == '2' else set())
    if SCRUB:
        for n in dropped.split(','):
            if n in N: body.append(f'    {n} = 0x5C000000u + {N.index(n)}u;'); r['wr'].add(N.index(n))
            elif n in ('hi', 'lo'): body.append(f'    {n} = 0x5Cu;'); r['hl'].add(n)
            elif n == 'fcc': body.append('    fcr31 = 0x5Cu;'); r['hl'].add('fcr31')
            elif n: body.append(f'    {n} = 92.0f;'); r['fs'].add(int(n[1:]))
    r['body'] = '\n'.join(body + ['    pc = (uint32_t)ra;']); r['calls'] = set(); r['clean'] = header
    return r

def claimed():
    out = set()
    for p in glob.glob(ROOT + '/overrides/*.cpp'):
        out |= {int(x, 16) for x in re.findall(r'0x([0-9A-Fa-f]{5,8})u?\b', open(p, encoding="utf-8").read())}
    return out

def args(s, i):
    """Split the parenthesised argument list starting at s[i] == '('. Returns (args, end)."""
    depth, start, res = 0, i + 1, []
    for j in range(i, len(s)):
        c = s[j]
        if c == '(': depth += 1
        elif c == ')':
            depth -= 1
            if depth == 0:
                return res + [s[start:j].strip()], j + 1
        elif c == ',' and depth == 1:
            res.append(s[start:j].strip()); start = j + 1
    raise ValueError('paren')

def lift(text):
    text = re.sub(r'#if defined\(PS2X_STRICT.*?#else(.*?)#endif', r'\1', text, flags=re.S)
    if BAD.search(text): return None, 'unsupported feature'
    m = re.search(r'// Function: (\S+)\n// Address: 0x([0-9a-f]+) - 0x([0-9a-f]+)\nvoid (\w+)\(', text)
    if not m: return None, 'no header'
    name, addr, sym = m[1], int(m[2], 16), m[4]
    body = text[text.index('{', m.end()) + 1: text.rindex('}')]
    body = re.sub(r'#ifdef PS2_FUNCTION_LOG_TRACKER.*?#endif', '', body, flags=re.S)
    body = re.sub(r'switch \(ctx->pc\)', 'switch (entry)', body, count=1)
    body = re.sub(r'//[^\n]*', '', body)
    body = exceptions(ERET.sub('ctx->pc = sfcEret(ctx, runtime);', body))
    if any(not OK_CTX.match(body, x.start()) for x in re.finditer(r'ctx->', body)): return None, 'other ctx field'
    nest = r'(?:[^{}]|\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\})*'
    ds = re.compile(r'(label_\w+):\n\s*if \(ctx->pc == (0x[0-9A-Fa-f]+u)\) \{' + nest + r'\}\n')
    for x in ds.finditer(body): # a branch into a delay slot: the original compares ctx->pc, which is the slot's address then
        body = re.sub(r'(?<!: )goto ' + x[1] + ';', f'entry = {x[2]};\n            goto {x[1]};', body)
    body = ds.sub(lambda x: re.sub(r'if \(ctx->pc == (0x[0-9A-Fa-f]+u)\) \{', r'if (entry == \1) {\n        entry = 0u;', x[0]), body)
    rd, wr, fs = set(), set(), set()
    def reg(i):
        rd.add(int(i)); return N[int(i)]
    body = re.sub(r'GPR_(U32|S32|U64|S64)\(ctx, ?(\d+)\)',
                  lambda x: x[0] if False else ('0' + {'U32': 'u', 'S32': '', 'U64': 'ull', 'S64': 'll'}[x[1]] if x[2] == '0'
                  else {'U32': '(uint32_t)', 'S32': '(int32_t)', 'U64': '', 'S64': '(int64_t)'}[x[1]] + reg(x[2])),
                  re.sub(r'SET_GPR_', 'SETREG_', body))
    def vec(x): return '_mm_setzero_si128()' if x[1] == '0' else f'sfcVec(ctx->r[{x[1]}], {reg(x[1])})'
    body = re.sub(r'GPR_VEC\(ctx, (\d+)\)', vec, body)
    out, i = '', 0
    for x in iter(lambda: re.compile(r'SETREG_(S32|U32|ZE32|U64|S64|VEC)\(').search(body, i), None):
        a, e = args(body, x.end() - 1)
        if len(a) < 3 or a[0] != 'ctx': return None, 'setter shape'
        val = ', '.join(a[2:]); r = int(a[1])
        cast = {'S32': '(uint64_t)(int64_t)(int32_t)', 'U32': '(uint64_t)(int64_t)(int32_t)', 'ZE32': '(uint64_t)(uint32_t)'}.get(x[1], '(uint64_t)')
        out += body[i:x.start()]
        if r and x[1] == 'VEC': wr.add(r); rd.add(r); out += f'sfcSetVec(ctx->r[{r}], {N[r]}, {val})'
        elif r: wr.add(r); rd.add(r); out += f'{N[r]} = {cast}({val})'
        else: out += f'(void)({val})'
        i = e
    body = out + body[i:]
    def freg(x): fs.add(int(x[1])); return 'f' + x[1]
    body = re.sub(r'ctx->f\[(\d+)\]', freg, body)
    # the generated lwc1 block uses a scratch float called `f`; locals are f0..f31, so no clash
    hl = [h for h in ('hi', 'lo', 'fcr31') if re.search(r'ctx->' + h + r'\b', body)]
    for h in hl: body = re.sub(r'ctx->' + h + r'\b', h, body)
    body = re.sub(r'\n\s*ctx->(?:in_delay_slot|branch_pc) = [^;]*;', '', body)
    body = body.replace('ctx->pc', 'pc')
    if 'ctx' in re.sub(r'ctx->r\[|dispatchGuestBranch\(rdram, ctx,|runtime->(?:Load|Store)\d+\(rdram, ctx,|"WRITE\d+", ctx\)|sfc(?:Break\(rdram, |Signal\(|Eret\()ctx, runtime|handleSyscall\(rdram, ctx,|\w+_0x[0-9a-f]+\(rdram, ctx, runtime\); return;|' + PLAIN, '', body): return None, 'ctx leftover'
    # pc only matters at the exits: keep the assignment just before each return and the final one
    lines = [l.rstrip() for l in body.split('\n') if l.strip()]
    keep, pend, call = [], None, 0
    for l in lines:
        s = l.strip()
        if 'dispatchGuestBranch' in s:
            if pend is None or not s.endswith('{'): return None, 'call shape'
            mark = len(keep); to = re.search(r'ctx, (0x[0-9A-F]+)u, 0x[0-9A-F]+u, (0x[0-9A-F]+)u, PS2Runtime::GuestBranchKind::DirectCall', s)
            keep += ['        ctx->' + pend.strip(), '        save();', l]; call = 1; continue
        if call == 1:
            if s != 'return;': return None, 'call shape'
            keep.append(l); call = 2; continue
        if call == 2:
            if s != '}': return None, 'call shape'
            keep += [l, '        load();']; call = 0; pend = None
            if to: keep.append(f'@@CALL {to[1]} {to[2]} {len(keep) - mark}')
            continue
        x = re.fullmatch(r'(\w+_0x[0-9a-f]+)\(rdram, ctx, runtime\); return;', s)
        if x: # jump to another function, or fall into it
            if pend is None: return None, 'tail without pc'
            keep += ['    ctx->' + pend.strip(), '    save();', f'    {x[1]}(rdram, ctx, runtime);', '    return; // leaves']; pend = None; continue
        if s.startswith('runtime->handleSyscall('):
            if pend is None: return None, 'syscall without pc'
            keep += ['    ctx->' + pend.strip(), '    save();', '    ' + s, '    load();']; continue
        if re.search(r'\bpc\b', s) and not re.fullmatch(r'pc = [^;]+;', s): return None, 'reads pc'
        if re.fullmatch(r'pc = [^;]+;', s): pend = l; continue
        if s == 'return;':
            if pend is None: return None, 'return without pc'
            keep += [pend, l.replace('return;', 'goto done;')]; continue
        if s.startswith('goto ') or re.match(r'label_\w+:', s): pend = None if s.startswith('goto ') else pend
        if 'eeCheckpointDue' in s and pend is None: return None, 'yield without pc'
        keep.append(l)
    if pend: keep.append(pend)
    body = '\n'.join(keep)
    used = set(re.findall(r'goto (\w+);', body))
    body = re.sub(r'^(label_\w+):\n', lambda x: x[0] if x[1] in used else '', body, flags=re.M)
    body = re.sub(r'^(label_\w+):(?=\n|$)', r'\1:;', body, flags=re.M)
    return dict(addr=addr, name=name, sym=sym, fn=f'native_{sym}', body=body, rd={r for r in rd if r}, wr=wr, fs=fs, hl=set(hl),
                calls={int(x, 16) for x in re.findall(r'@@CALL (\w+)', body)}), None

def state(d):
    """Every register the function uses / can change, as local variable names."""
    fl = {f'f{r}' for r in d['fs']} | d['hl']
    return {N[r] for r in d['rd'] | d['wr']} | fl, {N[r] for r in d['wr']} | fl

ORDER = {n: i for i, n in enumerate(N + [f'f{i}' for i in range(32)] + ['hi', 'lo', 'fcr31'])}
REG = {n: i for i, n in enumerate(N)}
def names(x): return sorted(x, key=ORDER.get)
def put(n): return f'SET_GPR_U64(ctx, {REG[n]}, {n});' if n in REG else f'ctx->{n if n[0] != "f" or n == "fcr31" else f"f[{n[1:]}]"} = {n};'
def get(n): return f'GPR_U64(ctx, {REG[n]})' if n in REG else f'ctx->{n if n[0] != "f" or n == "fcr31" else f"f[{n[1:]}]"}'
def typ(n): return 'uint64_t' if n in REG else f'decltype(R5900Context::{n})' if n in ('hi', 'lo', 'fcr31') else 'float'

def link(done):
    """Resolve calls between lifted functions and work out what each call tree can touch."""
    by = {d['addr']: d for d in done}
    for d in done:
        # drop the marker, or (for a lifted target) the dispatch it follows
        out = []
        for l in d['body'].split('\n'):
            if l.startswith('@@CALL'):
                t, r, n = l.split()[1:]
                if int(t, 16) in by: del out[-int(n):]; out.append(f'@@ {t} {r}')
            else: out.append(l)
        d['lines'] = out; d['calls'] &= set(by); d['open'] = any('save();' in l for l in out)
        d['inline'] = not d['calls'] and not d['open'] and len(out) <= INLINE_LINES
        d['touch'], d['wrote'] = state(d)
    for d in done:  # an inlined body works on the caller's locals
        for t in d['calls']:
            if by[t]['inline']: d['touch'] |= by[t]['touch']; d['wrote'] |= by[t]['wrote']
    for d in done: d['use'], d['chg'] = set(d['touch']), set(d['wrote'])
    syms = {d['sym']: d for d in done}
    for d in done: # tail jumps go to the native version where there is one
        for k, l in enumerate(d['lines']):
            x = re.fullmatch(r'    (\w+)\(rdram, ctx, runtime\);', l)
            if x and x[1] in syms and d['lines'][k + 1].endswith('// leaves'): d['lines'][k] = f"    {syms[x[1]]['fn']}(rdram, ctx, runtime);"
    while True:
        moved = False
        for d in done:
            o = d['open'] or any(by[t]['open'] for t in d['calls'])
            t = d['touch'].union(*(by[c]['touch'] for c in d['calls'])); w = d['wrote'].union(*(by[c]['wrote'] for c in d['calls']))
            if (o, len(t), len(w)) != (d['open'], len(d['touch']), len(d['wrote'])): moved = True
            d['open'], d['touch'], d['wrote'] = o, t, w
        if not moved: return by

ARGS = [f'{k}{i}' for k in 'at' for i in range(4)]
def signature(d):
    """What the direct version of a function takes and returns in registers: arguments it may read before
    it writes them (at most three integers and eight floats, the free argument registers on x86-64) and v0 or f0."""
    d['direct'] = len(d['lines']) <= DIRECT_LINES
    if not d['direct']: d['args'], d['ret'] = [], None; return
    text = '\n'.join(l for l in d['lines'] if not re.match(r'\s*(?:case|goto label|switch)', l))
    def live(n):
        x = re.search(rf'\b{n}\b( = )?([^;]*;)', text)
        return x and (not x[1] or re.search(rf'\b{n}\b', x[2]))
    d['args'] = [n for n in ARGS if n in d['use'] and live(n)][:3] + [n for n in map('f{}'.format, range(12, 20)) if n in d['use'] and live(n)]
    d['ret'] = next((n for n in ('f0', 'v0') if n in d['chg']), None)

def result(d): return {'v0': 'SfcV', 'f0': 'SfcF', None: 'SfcN'}[d['ret']]
def back(d, value, pc): return {'v0': f'SfcV{{{value}, {pc}}}', 'f0': f'SfcF{{{pc}, {value}}}', None: f'SfcN{{{pc}}}'}[d['ret']]
def proto(d): return f"{result(d)} direct_{d['sym']}(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime" + ''.join(f', {typ(n)} {n}' for n in d['args']) + ')'

def emit(d, by, direct):
    """direct: called by other lifted functions with arguments and results in registers, always from the start.
    Otherwise: resumes in the middle after a thread switch, with everything in the context."""
    use = d['use']; chg = d['chg'] | set(d['args'] if direct else ())  # arguments are not in the context yet
    leave = 'return ' + back(d, d['ret'] and get(d['ret']), 'ctx->pc') + ';' if direct else 'return;'
    def local(n): return n if n in use else get(n)
    def call(t, r):
        c = by[t]; T, R = f'0x{t:X}u', r + 'u'
        if c['inline']:
            a = ''.join(', ' + n for n in names(c['use0']))
            return (f"        {{ // {c['name']}, inlined\n            uint32_t callPc = {T};\n            if (runtime->eeCheckpointDue(8u) || (inline_{c['sym']}(rdram, ctx, runtime, callPc{a}), !sfcReturned(runtime, callPc, {T}, {R}))) {{\n"
                    f'                ctx->pc = callPc; ' + ' '.join(map(put, names(chg))) + f'\n                {leave}\n            }}\n        }}')
        before, rest, after = (chg, set(), use) if c['open'] else (chg & c['touch'], chg - c['touch'], use & c['wrote'])
        run = f"r = direct_{c['sym']}(rdram, ctx, runtime" + ''.join(', ' + local(n) for n in c['args']) + ');'
        if not c['direct']: run = f"{{ ctx->pc = {T}; {c['fn']}(rdram, ctx, runtime); r.pc = ctx->pc; }}"
        A = set(c['args']); v = c['ret']; res = f'r.v' if v else ''
        late = before & A
        fromCall = [] if not v else [f'{v} = {res};'] if v in use else [put(v).replace(f' {v})', f' {res})').replace(f'= {v};', f'= {res};')]
        o = ['        {', '            ' + ' '.join(map(put, names(before - A))), f"            {result(c)} r{{}}; uint32_t backPc = {T}; bool due = false;"]
        stand = ' '.join(map(put, names(late)))
        o += ['#ifdef SFC_FUZZ // some runs replace this call by a stand-in on both sides', f'            if (fzStandIn({T})) {{ {stand} ctx->pc = {T}; runtime->dispatchGuestBranch(rdram, ctx, {T}, 0u, {R}, PS2Runtime::GuestBranchKind::DirectCall, ""); r = ' + back(c, v and get(v), 'ctx->pc') + '; } else', '#endif',
              f'            if (runtime->eeCheckpointDue(8u)) [[unlikely]] {{ due = true; {stand} }} else',
              '            ' + run,
              '            if (!due) { ' + ' '.join(fromCall) + ' backPc = (uint32_t)r.pc; }',
              f'            if (due || !sfcReturned(runtime, backPc, {T}, {R})) [[unlikely]] {{ ctx->pc = backPc; ' + ' '.join(map(put, names(rest | ({v} if v in use else set())))) + f' {leave} }}',
              '            ' + ' '.join(f'{n} = {get(n)};' for n in names(after - {v})), '        }']
        return '\n'.join(o)
    lines = d['lines']
    if direct: # no resume points: the body runs from its start
        k = [i for i, l in enumerate(lines) if re.match(r'\s*switch \(entry\) \{', l)]
        if k:
            e = next(i for i in range(k[0], len(lines)) if re.match(r'\s*default: break;', lines[i]))
            assert lines[e + 1].strip() == '}' and all(re.match(r'\s*case 0x[0-9A-Fa-f]+u: goto \w+;', l) for l in lines[k[0] + 1:e]), d['name']
            lines = lines[:k[0]] + lines[e + 2:]
    body = '\n'.join(call(int(l.split()[1], 16), l.split()[2]) if l.startswith('@@') else l for l in lines)
    if direct: body = re.sub(r'\breturn;', leave, body)
    o = [f"// {d['name']}", (proto(d) if direct else f"void {d['fn' if not d['direct'] else 'resume']}(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)"), '{',
         f"    uint32_t pc = 0x{d['addr']:X}u, entry = pc;" if direct else '    uint32_t pc = ctx->pc, entry = pc; // where a thread switch left off']
    o += [f'    {typ(n)} {n} = {get(n)};' for n in names(use) if not (direct and n in d['args'])]
    if d.get('clean') and not direct: o.append(f"    if (pc != 0x{d['addr']:X}u) sfcBadResume(pc, \"{d['name']}\");")
    if 'save();' in body:
        o.append('    auto save = [&]() SFC_INLINE { ' + ' '.join(map(put, names(chg))) + ' };')
        o.append('    auto load = [&]() SFC_INLINE { ' + ' '.join(f'{n} = {get(n)};' for n in names(use)) + ' };')
    o.append(body)
    if 'goto done;' in body: o.append('done:')
    if direct: return '\n'.join(o + [f'    {put(n)}' for n in names(chg - {d['ret']})] + ['    return ' + back(d, d['ret'], 'pc') + ';', '}', ''])
    return '\n'.join(o + ['    ctx->pc = pc;'] + [f'    {put(n)}' for n in names(chg)] + ['}', ''])

def emit_entry(d):
    """The version with everything in the context: for dispatch, and for functions without a direct version."""
    if not d['direct']: return ''
    o = [f"void {d['fn']}(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)", '{',
         f"    if (ctx->pc != 0x{d['addr']:X}u) return {d['resume']}(rdram, ctx, runtime);",
         f"    const {result(d)} r = direct_{d['sym']}(rdram, ctx, runtime" + ''.join(', ' + get(n) for n in d['args']) + ');', '    ctx->pc = (uint32_t)r.pc;']
    if d['ret']: o.append('    ' + ('SET_GPR_U64(ctx, 2, r.v);' if d['ret'] == 'v0' else 'ctx->f[0] = r.v;'))
    return '\n'.join(o + ['}', ''])

def emit_inline(d):
    return '\n'.join([f"// {d['name']}", f"static inline SFC_INLINE void inline_{d['sym']}(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, uint32_t &pc" +
        ''.join(f', {typ(n)} &{n}' for n in names(d['use0'])) + ')', '{', f"    uint32_t entry = pc;"] + d['lines'] + (['done:;'] if any('goto done;' in l for l in d['lines']) else []) + ['}', ''])

def register(done, write):
    """The function table with native code in it from the start, and what a build without the originals leaves out."""
    table = SRC + '/register_functions.cpp'
    if not os.path.exists(table): return
    fn = {d['sym']: d['fn'] for d in done}
    t = re.sub(r'(\] = )(\w+)(;)', lambda m: m[1] + fn.get(m[2], m[2]) + m[3], open(table, encoding="utf-8").read())
    C = '(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)'
    called = set()  # recompiled code that stays (entry fragments, library stubs) jumps to some of them by name
    for p in glob.glob(SRC + '/*.cpp'):
        if os.path.basename(p)[:-4] not in fn and p != table: called |= set(re.findall(r'\b(\w+_0x[0-9a-f]+)\(rdram, ctx, runtime', open(p, encoding="utf-8").read())) & set(fn)
    text = '// Generated by tools/native/lift.py - do not edit.\n' + ''.join(f'void {f}{C};\n' for f in fn.values()) + ''.join(f'void {f}{C} {{ {fn[f]}(rdram, ctx, runtime); }}\n' for f in sorted(called)) + t
    write(OUT + '/sfc_native_register.inc', text)
    write(OUT + '/sfc_lifted.txt', ''.join(f + '.cpp\n' for f in sorted(fn)))

def main():
    skip, why, done = claimed(), collections.Counter(), []
    clean = {int(l.split('\t')[0], 16): l.rstrip('\n').split('\t') for l in open(CLEAN + '/index.tsv', encoding="utf-8")} if os.path.exists(CLEAN + '/index.tsv') and not os.environ.get('SFC_NO_CLEAN') else {}
    for p in sorted(glob.glob(SRC + '/*_0x*.cpp')):
        if os.path.basename(p).startswith('entry_'): why['entry fragment'] += 1; continue
        try: r, e = lift(open(p, encoding="utf-8").read())
        except ValueError as x: r, e = None, str(x)
        if r is None: why[e] += 1; continue
        if r['addr'] in skip | UNTESTABLE: why['claimed by an override'] += 1; continue
        done.append(cleaned(r, clean[r['addr']]) if r['addr'] in clean else r)
    done.sort(key=lambda d: d['addr'])
    by = link(done)
    for d in done: d['use0'] = d['use']; d['resume'] = 'resume_' + d['sym']; signature(d)
    moved = True
    while moved:  # a result taken into a local of the caller is not in the context, so the caller owns it
        moved = False
        for d in done:
            got = ({by[t]['ret'] for t in d['calls'] if not by[t]['inline']} & d['use']) - d['chg']
            if got: moved = True; d['chg'] |= got; signature(d)
    os.makedirs(OUT, exist_ok=True)
    wrote = set()
    def write(path, text):  # unchanged files keep their time stamp, so builds stay incremental
        wrote.add(path)
        if not os.path.exists(path) or open(path, encoding="utf-8").read() != text: open(path, 'w', encoding="utf-8").write(text)
    head = ('// Generated by tools/native/lift.py - do not edit.\n#include "ps2_runtime_macros.h"\n#include "ps2_runtime.h"\n'
            '#include <cmath>\n#include <cstring>\n#include "sfc_native_auto.h"\n\n')
    C = '(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime);\n'
    owner = {c[1]: c[2] for c in clean.values()}
    inl = {'inline_' + d['sym']: emit_inline(d) for d in done if d['inline']}
    known = {'direct_' + d['sym']: proto(d) + ';\n' for d in done} | {d['fn']: f"void {d['fn']}" + C for d in done} | {d['resume']: f"void {d['resume']}" + C for d in done}
    def needs(text):
        """Declarations and inlined functions a file uses, and nothing else: a change to one function only rebuilds its callers."""
        heads = {owner[n] for n in set(re.findall(r'sfc::(\w+)\(', text)) if n in owner}
        mine = [inl[n] for n in sorted(set(re.findall(r'\binline_\w+', text)) & set(inl))]
        text = '\n'.join(mine) + text
        heads |= {owner[n] for n in set(re.findall(r'sfc::(\w+)\(', text)) if n in owner}
        return ''.join(f'#include "../clean/{h}"\n' for h in sorted(heads)) + ''.join(known.get(n, f'void {n}' + C) for n in sorted(set(re.findall(r'(?<![\w:>.])(?!inline_)(\w+)\((?:rdram, ctx, runtime)', text)) | set(re.findall(r'SFC_ORIGINAL\((\w+)\)', text)))) + '\n' + '\n'.join(mine) + '\n'
    def file(path, text): write(path, head + needs(text) + text)
    parts, size = [[]], 0
    for d in done:
        if size > PER_FILE: parts.append([]); size = 0
        parts[-1].append(d); size += len(d['lines'])
    for k, part in enumerate(parts):
        tab = ',\n'.join(f'    {{0x{d["addr"]:X}u, &{d["fn"]}, SFC_ORIGINAL({d["sym"]}), "{d["name"]}"}}' for d in part)
        file(f'{OUT}/sfc_native_auto_{k}.cpp', '\n'.join(emit(d, by, d['direct']) + emit_entry(d) for d in part) +
            f'\nextern const SfcAutoPort g_sfcAuto{k}[] = {{\n{tab}}};\nextern const unsigned g_sfcAuto{k}Count = {len(part)}u;\n')
    if clean: # clean functions that call others
        for p in sorted(glob.glob(CLEAN + '/calls_*.cpp')): write(f'{OUT}/sfc_native_auto_clean_{os.path.basename(p)[6:]}', f'#include "../clean/{os.path.basename(p)}"\n')
    small = [d for d in done if d['direct']]
    again = [small[i:i + 400] for i in range(0, len(small), 400)]
    for k, part in enumerate(again): file(f'{OUT}/sfc_native_auto_resume_{k}.cpp', '\n'.join(emit(d, by, False) for d in part))
    ext = ''.join(f'extern const SfcAutoPort g_sfcAuto{k}[];\nextern const unsigned g_sfcAuto{k}Count;\n' for k in range(len(parts)))
    ext += 'struct SfcAutoTable { const SfcAutoPort *ports; const unsigned *count; };\nstatic const SfcAutoTable g_sfcAutoTables[] = {'
    ext += ', '.join(f'{{g_sfcAuto{k}, &g_sfcAuto{k}Count}}' for k in range(len(parts))) + '};\n'
    write(OUT + '/sfc_native_auto_tables.inc', ext)
    write(OUT + '/sfc_native_open.inc', '// Generated by tools/native/lift.py. Functions that may call outside: their callers keep no register in a local across the call.\n' + ''.join(f"0x{d['addr']:X}u,\n" for d in done if d['open']))
    sites = [by[int(l.split()[1], 16)] for d in done for l in d['lines'] if l.startswith('@@')]
    print(len(sites), 'direct calls:', sum(c['inline'] for c in sites), 'inlined,', sum(not c['inline'] and not c['open'] for c in sites), 'with only the touched registers;', len(inl), 'inlinable functions')
    write(OUT + '/sfc_native_auto.h', """#pragma once
#include "ps2_runtime.h"
struct SfcAutoPort { uint32_t address; PS2Runtime::RecompiledFunction fn, original; const char *name; };
#ifdef SFC_NO_ORIGINALS // the recompiled originals are not in this build (sfc_native_register.inc fills the function table)
#define SFC_ORIGINAL(f) nullptr
#else
#define SFC_ORIGINAL(f) &f
#endif
#define SFC_INLINE __attribute__((always_inline))
// 128-bit registers: the low 64 bits live in a local, the high 64 bits stay in the context.
static inline __m128i sfcVec(__m128i whole, uint64_t low) { return _mm_insert_epi64(whole, (long long)low, 0); }
static inline void sfcSetVec(__m128i &whole, uint64_t &low, __m128i v) { whole = v; low = (uint64_t)_mm_cvtsi128_si64(v); }
extern bool g_guestUnwinding; // ps2_runtime.cpp
// Guest exceptions: they record pc, or the branch they sit behind, in COP0. The code then carries on, as the recompiled code does.
static inline void sfcAt(R5900Context *ctx, uint32_t pc, uint32_t branch) { ctx->pc = pc; ctx->in_delay_slot = branch != 0u; if (branch) ctx->branch_pc = branch; }
static inline void sfcBreak(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, uint32_t pc, uint32_t branch) { sfcAt(ctx, pc, branch); runtime->handleBreak(rdram, ctx); }
template <class E> static inline void sfcSignal(R5900Context *ctx, PS2Runtime *runtime, uint32_t pc, uint32_t branch, E what) { sfcAt(ctx, pc, branch); runtime->SignalException(ctx, what); }
static inline uint32_t sfcEret(R5900Context *ctx, PS2Runtime *runtime)
{
    const bool error = ctx->cop0_status & 4u;
    const uint32_t pc = error ? ctx->cop0_errorepc : ctx->cop0_epc;
    ctx->cop0_status &= error ? ~4u : ~2u;
    runtime->clearLLBit(ctx);
    return pc;
}
// After a call: false when the thread must unwind instead of carrying on at the return address.
bool sfcNotBack(PS2Runtime *runtime, uint32_t &pc, uint32_t entry, uint32_t ret); // sfc_native_auto_support.cpp
static inline bool sfcReturned(PS2Runtime *runtime, uint32_t &pc, uint32_t entry, uint32_t ret)
{
    if (pc == ret) [[likely]] return !runtime->isStopRequested();
    return sfcNotBack(runtime, pc, entry, ret);
}
[[noreturn]] void sfcBadResume(uint32_t pc, const char *name); // a clean function has no point in the middle to carry on from
// What a direct call hands back in registers: where the guest is now, and v0 or f0.
struct SfcV { uint64_t v; uint32_t pc; };
struct SfcF { uint64_t pc; float v; }; // 64 bits, so that v travels in an SSE register
struct SfcN { uint32_t pc; };
""")
    write(OUT + '/sfc_native_auto_support.cpp', head + '''#include <cstdio>
#include <cstdlib>
void sfcBadResume(uint32_t pc, const char *name)
{
    std::fprintf(stderr, "[sfc-native] %s entered at 0x%x, in the middle of a clean function\\n", name, pc);
    std::abort();
}
bool sfcNotBack(PS2Runtime *runtime, uint32_t &pc, uint32_t entry, uint32_t ret)
{
    if (runtime->isStopRequested() || pc == 0u) return false;
    if (pc == entry && !g_guestUnwinding) { pc = ret; return true; } // during an unwind it is a preempted inner call of the same function
    g_guestUnwinding = true;
    return false;
}
''')
    register(done, write)
    # Compare normalized paths: on Windows glob joins with a backslash, while the written paths use '/'.
    keep = {os.path.normcase(os.path.normpath(p)) for p in wrote}
    for p in glob.glob(OUT + '/*'):
        if os.path.normcase(os.path.normpath(p)) not in keep: os.remove(p)
    print(len(done), 'lifted into', len(parts), 'files,', len(small), 'with a direct version (' + str(len(again)), 'files to resume them);', dict(why))
if __name__ == '__main__': main()
