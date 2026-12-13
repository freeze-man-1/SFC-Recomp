#!/usr/bin/env -S python3 -P
"""For fuzz_auto.sh: after the original of a clean function has run, put fixed values into the registers the clean one drops.
Usage: fuzz_wrap.py OUT AUTO_DIR. Writes OUT/wrap.cc, wrap.args (linker), clean_syms, clean_list.inc."""
import os, re, glob, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')); out, auto = sys.argv[1:3]
N = 'zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 s0 s1 s2 s3 s4 s5 s6 s7 t8 t9 k0 k1 gp sp fp ra'.split()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leaf
def frame(a): # bytes of stack
    for p in range(a, a + 400, 4):
        i = leaf.I(p)
        if i.n in ('addiu', 'daddiu') and i.rs == i.rt == 29 and i.imm < 0: return -i.imm
        if i.n == 'jr': return 0
    return 0
ends = {}
import csv
for r in csv.DictReader(open(ROOT + '/config/SLPM_659.67_functions.final.csv', encoding="utf-8")): ends[int(r['Start'], 16)] = int(r['End'], 16)
def depth(a, seen=()): # with everything it calls
    if a in seen: return 0
    return frame(a) + max([depth(i.to, (*seen, a)) for i in map(leaf.I, range(a, ends.get(a, a), 4)) if i.n == 'jal'], default=0)
sym = {}
for p in glob.glob(auto + '/sfc_native_auto_*.cpp'):
    for a, s in re.findall(r'\{0x([0-9A-F]+)u, &\w+, SFC_ORIGINAL\((\w+)\)', open(p, encoding="utf-8").read()): sym[int(a, 16)] = s
cc = ['#include "ps2_runtime.h"', '#include <immintrin.h>', 'extern unsigned g_inClean; extern uint8_t g_stack[0x10000 + 16]; extern uint32_t g_sp, g_frame;']; args, syms, lst = [], [], []
rows = [l.rstrip('\n').split('\t') for l in open(ROOT + '/overrides/clean/index.tsv', encoding="utf-8")]
hand = list(csv.DictReader(open(ROOT + '/overrides/clean/hand.tsv', encoding="utf-8"), delimiter='\t'))   # hand-written clean functions: their originals are wrapped the same way
for h in hand: h['header'] = 'hand.h'; h['mem'] = '1'
# clean versions leaves.py made of hand-ported functions: never lifted, so wrapped and compared with their originals here, as hand.h ones are
REC = os.environ.get('RECOMP_DIR', ROOT + '/recomp/output')
porttier = {int(r['address'], 16) for r in csv.DictReader(open(ROOT + '/docs/function-census.csv', encoding="utf-8")) if r['tier'] == 'hand'}
for c in rows:
    a = int(c[0], 16)
    if a in sym or a not in porttier: continue
    f = [x for x in glob.glob(f'{REC}/*_0x{a:x}.cpp') if not os.path.basename(x).startswith('entry_')]
    if not f: continue
    hand.append(dict(address=c[0], name=c[1], header=c[2], ret=c[3], rt=c[4], mem=c[5], args=c[6], wrote=','.join(x for x in c[7].split(',') + [c[3]] if x and x != '-'), original=os.path.basename(f[0])[:-4]))
    sym[a] = hand[-1]['original']
for h in hand:
    if h['header'] != 'hand.h': continue
    a = int(h['address'], 16); sym[a] = h['original']; drop = sorted(set(h['wrote'].split(',')) - {h['ret']})
    rows.append([h['address'], h['name'], 'hand.h', h['ret'], h['rt'], '1', h['args'], ','.join(drop), '0'])
for c in rows:
    a = int(c[0], 16)
    if a not in sym: continue
    s = sym[a]; m = f'_Z{len(s)}{s}PhP12R5900ContextP10PS2Runtime'; args.append(f'-Wl,--wrap={m}'); syms.append(s); lst.append(f'0x{a:X}u,')
    body = ['__m128i up[32]; for (int k = 0; k < 32; ++k) up[k] = c->r[k];', f'const bool mine = g_inClean == 0; if (mine) {{ for (auto &x : g_stack) x = 0xA5; c->r[29] = _mm_insert_epi64(up[29], (int)g_sp, 0); g_frame = {depth(a)}u; }} ++g_inClean;', f'__real_{m}(b, c, r); --g_inClean;', 'if (mine) c->r[29] = _mm_insert_epi64(c->r[29], _mm_cvtsi128_si64(up[29]) + _mm_cvtsi128_si64(c->r[29]) - (int64_t)(int)g_sp, 0);']
    for k in [2] + [N.index(n) for n in c[7].split(',') if n in N]: body.append(f'c->r[{k}] = _mm_insert_epi64(up[{k}], {"_mm_cvtsi128_si64(c->r[2])" if N[k] not in c[7].split(",") else hex(0x5C000000 + k)}, 0);')
    for k in sorted({i.rd for i in map(leaf.I, range(a, ends.get(a, a), 4)) if i.n in ('movz', 'movn') and (16 <= i.rd <= 23 or i.rd == 30)}): # the recompiler's movz/movn copies 128 bits, the console's only the low 64; the saved half that counts is compared
        body.append(f'c->r[{k}] = _mm_insert_epi64(up[{k}], _mm_cvtsi128_si64(c->r[{k}]), 0);')
    for n in c[7].split(','):
        if n in ('hi', 'lo'): body.append(f'c->{n} = 0x5Cu;')
        elif n == 'fcc': body.append('c->fcr31 = 0x5Cu;')
        elif n[:1] == 'f': body.append(f'c->f[{n[1:]}] = 92.0f;')
    cc.append(f'extern "C" void __real_{m}(uint8_t *, R5900Context *, PS2Runtime *);\nextern "C" void __wrap_{m}(uint8_t *b, R5900Context *c, PS2Runtime *r) {{ ' + ' '.join(body) + ' }')
# a port per hand-written function, so the fuzz also compares it with its original directly (hand_ports.inc, main.cpp)
hp = ['#include "ps2_runtime_macros.h"', '#include "ps2_runtime.h"', '#include "sfc_native_auto.h"', '#include "../clean/memory.h"']; tab = []
hp += sorted({f'#include "../clean/{h["header"]}"' for h in hand})
for h in hand:
    a = int(h['address'], 16); hargs = [x.split(':') for x in h['args'].split(',') if x]
    call = [f'(sfc::Real)ctx->f[{r[1:]}]' if t == 'Real' else f'({t})GPR_U64(ctx, {N.index(r)})' for r, t in hargs]
    if h['mem'] != '0': call.insert(0, 'sfc::Memory{rdram, ctx, runtime' + (', (int)GPR_U32(ctx, 28)}' if h['mem'] == '2' else '}'))
    f = f'sfc::{h["name"]}({", ".join(call)})'
    body = [f'{f};'] if h['ret'] in ('-', '') else [f'ctx->f[0] = {f}.v;'] if h['ret'] == 'f0' else [f'const {h["rt"]} v = {f};', 'ctx->r[2] = _mm_insert_epi64(ctx->r[2], (int64_t)v, 0);']
    for r in sorted(set(h['wrote'].split(',')) - {h['ret'], ''}):
        if r in N: body.append(f'ctx->r[{N.index(r)}] = _mm_insert_epi64(ctx->r[{N.index(r)}], {hex(0x5C000000 + N.index(r))}, 0);')
        elif r in ('hi', 'lo'): body.append(f'ctx->{r} = 0x5Cu;')
        elif r == 'fcc': body.append('ctx->fcr31 = 0x5Cu;')
        elif r[:1] == 'f': body.append(f'ctx->f[{r[1:]}] = 92.0f;')
    body.append('ctx->pc = GPR_U32(ctx, 31);')
    hp.append(f'void {h["original"]}(uint8_t *, R5900Context *, PS2Runtime *);\nstatic void handPort_{h["name"]}(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime) {{ ' + ' '.join(body) + ' }')
    tab.append(f'{{0x{a:X}u, &handPort_{h["name"]}, &{h["original"]}, "{h["name"]}"}},')
hp.append('extern const SfcAutoPort g_sfcHand[] = {' + ' '.join(tab) + '};\nextern const unsigned g_sfcHandCount = ' + str(len(tab)) + ';')
open(out + '/hand_ports.cc', 'w', encoding="utf-8").write('\n'.join(hp) + '\n')
open(out + '/wrap.cc', 'w', encoding="utf-8").write('\n'.join(cc) + '\n'); open(out + '/wrap.args', 'w', encoding="utf-8").write('\n'.join(args) + '\n')
open(out + '/clean_syms', 'w', encoding="utf-8").write('\n'.join(syms) + '\n'); open(out + '/clean_list.inc', 'w', encoding="utf-8").write('\n'.join(lst) + '\n')
