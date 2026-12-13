#!/usr/bin/env -S python3 -P
"""Count how every game function is built today and what PS2 machinery it still uses.

Reads recomp/output (original instructions), overrides/ and config/; writes docs/function-census.csv and prints tables.
  tier      hle (runtime C++ stub/syscall) | hand (hand-written C++) | clean (leaf printed as plain C++, overrides/clean) | lifted (translated C++) | original (recompiled code) | fragment
  shape     lifted only, from the instructions: the hardest thing the function needs (see shape())
"""
import bisect, collections, csv, glob, os, re
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
AUTO = ROOT + '/overrides/native_auto/'
AREAS = [  # (start address, area); boundaries from config/function_labels.csv
    (0x100000, 'game'), (0x1d2350, 'c/c++ library'), (0x1fb650, 'audio (ZenFS/ZenXFA)'), (0x1ff200, 'file layer'),
    (0x20da58, 'sony sdk'), (0x210e80, 'unidentified library A'), (0x264e80, 'renderware'), (0x2bb024, 'unidentified library B'),
    (0x2e0000, 'sony sdk'), (0x2ea560, 'movie player'), (0x2ef008, 'c/c++ library'), (0x2f43a8, 'sony sdk')]
MMI = re.compile(r'^(p[a-z]|q[sf]srv|lq|sq|mfsa|mtsa|mult1|div1|mfhi1|mflo1|madd1)')
def ops(text):
    return re.findall(r'^\s*// 0x[0-9a-f]+: 0x[0-9a-f]+\s+(\S+)(?: +(.*))?$', text, re.M)
def shape(o):
    """Hardest machinery first."""
    n = [x[0] for x in o]
    if any(x in ('syscall', 'eret', 'ei', 'di', 'mfc0', 'mtc0', 'cache', 'sync.p', 'tlbwi') for x in n): return '6 system instructions'
    if any(x.startswith(('v', 'qm', 'cfc2', 'ctc2', 'lqc2', 'sqc2')) for x in n): return '5 vector unit (VU0)'
    mmi = any(MMI.match(x[0]) and not (x[0] in ('lq', 'sq') and '$sp' in (x[1] or '')) for x in o)
    if mmi: return '4 128-bit registers'
    if any(x == 'jalr' for x in n) or any(x[0] == 'jr' and '$ra' not in (x[1] or '') for x in o): return '3 calls through pointers / jump tables'
    if any(x in ('jal', 'bal') for x in n) or 'j' in n: return '2 calls other functions directly'
    if any(re.match(r'^(l[bhwdq]|s[bhwdq]|lwc1|swc1|ldl|ldr|lwl|lwr|sdl|sdr|swl|swr)', x) for x in n): return '1 leaf: reads/writes game memory'
    return '0 leaf: pure arithmetic'
def main():
    sym = {int(r['Start'], 16): (int(r['End'], 16), r['Name']) for r in csv.DictReader(open(ROOT + '/config/SLPM_659.67_functions.final.csv', encoding="utf-8"))}
    starts = sorted(sym)
    lifted_txt = AUTO + 'sfc_lifted.txt'   # absent before the first lift.py run (a fresh set-up)
    lifted = {int(l.strip()[:-4].rsplit('_0x', 1)[1], 16) for l in open(lifted_txt, encoding="utf-8") if l.strip()} if os.path.exists(lifted_txt) else set() # by address: names change
    ix = ROOT + '/overrides/clean/index.tsv'
    clean = {int(l.split('\t')[0], 16) for l in open(ix, encoding="utf-8") if l.strip()} if os.path.exists(ix) else set()
    hand = set()
    for p in glob.glob(ROOT + '/overrides/*.cpp'):
        t = open(p, encoding="utf-8").read()
        hand |= {int(x, 16) for x in re.findall(r'^\s*\{0x([0-9A-F]{6,8})u, [^}]*\}', t, re.M)}
        hand |= {int(x, 16) for x in re.findall(r'(?:replaceFunction|bindAddressHandler)\((?:runtime, )?0x([0-9A-Fa-f]{8})u', t)}
    rows = []
    for f in glob.glob(ROOT + '/recomp/output/*_0x*.cpp'):
        b = os.path.basename(f); t = open(f, errors='replace', encoding="utf-8").read()
        hdr = re.search(r'// Address: 0x([0-9a-f]+) - 0x([0-9a-f]+)', t)
        e = re.match(r'entry_([0-9a-f]+)_0x([0-9a-f]+)\.cpp', b)
        a = int(e[1], 16) if e else int(hdr[1] if hdr else b[:-4].rsplit('0x', 1)[1], 16)
        st = re.search(r'ps2_(stubs|syscalls)::', t)
        area = AREAS[bisect.bisect([x[0] for x in AREAS], a) - 1][1]
        o = ops(t)
        i = bisect.bisect(starts, a) - 1
        owner = starts[i] if i >= 0 and a < sym[starts[i]][0] else None
        tier = 'hand' if a in hand and not e else ('clean' if a in clean else 'lifted') if a in lifted and not e else 'hle' if st else 'fragment' if e else 'original'
        rows.append(dict(address=f'0x{a:06x}', name=b.rsplit('_0x', 1)[0], tier=tier, area=area, shape=shape(o) if tier in ('clean', 'lifted', 'original', 'hand') else '',
                         instructions=len(o), leaf_loop=int(bool(re.search(r'eeCheckpointDue|Checkpoint', t))) if not any(x[0] in ('jal','jalr','j') for x in o) else '', stack=int(any('$sp' in (x[1] or '') for x in o)), named=int(not re.match('FUN_|thunk_FUN|entry', b)), owner=f'0x{owner:06x}' if tier == 'fragment' and owner else ''))
    rows.sort(key=lambda r: r['address'])
    with open(ROOT + '/docs/function-census.csv', 'w', newline='', encoding="utf-8") as fh:
        w = csv.DictWriter(fh, rows[0].keys(), lineterminator='\n'); w.writeheader(); w.writerows(rows)
    C = collections.Counter
    print('tiers', C(r['tier'] for r in rows), 'entry_ among lifted', sum(r['tier'] == 'lifted' and r['name'].startswith('entry') for r in rows))
    print('original:', [(r['name'], r['address']) for r in rows if r['tier'] == 'original'])
    print('unclaimed hand', sorted(hex(h) for h in hand - {int(r['address'], 16) for r in rows if r['tier'] == 'hand'}))
    ot = {r['address']: r['tier'] for r in rows}
    print('fragment owners', C(ot.get(r['owner'], 'none') for r in rows if r['tier'] == 'fragment'))
    L = [r for r in rows if r['tier'] == 'lifted']; tot = sum(r['instructions'] for r in L)
    for k, v in sorted(C(r['shape'] for r in L).items()):
        s = sum(r['instructions'] for r in L if r['shape'] == k); print(f'{k:45}{v:6} {v/len(L):6.1%} instr {s:7} {s/tot:6.1%} named {sum(r["named"] for r in L if r["shape"]==k)}')
    lf = [r for r in L if r['shape'][0] in '01']; print('leaves', len(lf), 'no stack', sum(not r['stack'] for r in lf), 'no loop', sum(not r['leaf_loop'] for r in lf), 'neither', sum(not r['stack'] and not r['leaf_loop'] for r in lf))
    print('total lifted instr', tot)
    ks = 'lifted clean hand hle original'.split()
    for a in dict.fromkeys(x[1] for x in AREAS):
        R = [r for r in rows if r['area'] == a and r['tier'] in ks]
        print(f'{a:26}', len(R), *[sum(r['tier'] == k for r in R) for k in ks], 'named', sum(r['named'] for r in R), 'instr', sum(r['instructions'] for r in R if r['tier']=='lifted'))
main()
