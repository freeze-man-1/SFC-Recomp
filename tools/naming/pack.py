#!/usr/bin/env python3
"""Build the function-naming hand-off bundle for a separate Claude session.

Reads the Ghidra dump (tools/naming/DumpForNaming.java, run with analyzeHeadless -postScript), config/function_labels.csv and
docs/function-census.csv, and writes a folder of Markdown chunks plus context files.
Every FUN_xxxxxxxx that already has a label is replaced by that label so the reader
sees known names in the decompiled code.

usage: tools/naming/pack.py <dump.jsonl> <out dir> [--chunk N]
"""
import argparse
import csv
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AREA_ORDER = ['game', 'file layer', 'audio (ZenFS/ZenXFA)', 'movie player', 'renderware',
              'sony sdk', 'c/c++ library', 'unidentified library A', 'unidentified library B']
DOCS = ['battle-ram.md', 'battle-formulas.md', 'text-layout.md', 'save-states.md']


def norm(a):
    return int(str(a), 16)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('dump')
    ap.add_argument('out')
    ap.add_argument('--chunk', type=int, default=150, help='max functions per chunk')
    ap.add_argument('--max-bytes', type=int, default=200_000, help='max chunk size')
    a = ap.parse_args()
    out = Path(a.out)
    if out.exists():
        shutil.rmtree(out)
    (out / 'chunks').mkdir(parents=True)
    (out / 'context').mkdir()

    labels = {norm(r['Address']): r for r in csv.DictReader(open(ROOT / 'config/function_labels.csv', encoding="utf-8"))}
    census = {norm(r['address']): r for r in csv.DictReader(open(ROOT / 'docs/function-census.csv', encoding="utf-8"))}
    name = {k: v['Label'] for k, v in labels.items()}

    def nm(addr):
        k = norm(addr)
        return name.get(k, f'FUN_{k:08x}')

    fun_re = re.compile(r'FUN_([0-9a-fA-F]{8})')

    def sub(c):
        return fun_re.sub(lambda m: name.get(int(m.group(1), 16), m.group(0)), c)

    recs = []
    for line in open(a.dump, encoding='utf-8'):
        r = json.loads(line)
        if 'c' not in r:
            continue
        k = norm(r['address'])
        if k in labels:
            continue
        c = census.get(k, {})
        r['area'] = c.get('area', '?')
        r['tier'] = c.get('tier', '?')
        r['shape'] = c.get('shape', '')
        recs.append(r)

    def key(r):
        area = AREA_ORDER.index(r['area']) if r['area'] in AREA_ORDER else 99
        return (r['tier'] == 'fragment', area, norm(r['address']))
    recs.sort(key=key)

    groups, cur, size = [], [], 0
    for r in recs:
        b = len(r['c']) + 400
        if cur and (len(cur) >= a.chunk or size + b > a.max_bytes or (cur[-1]['tier'] == 'fragment') != (r['tier'] == 'fragment')):
            groups.append(cur); cur, size = [], 0
        cur.append(r); size += b
    if cur:
        groups.append(cur)
    index = []
    for n, part in enumerate(groups, 1):
        fn = f'chunk_{n:03d}.md'
        areas = sorted({r['area'] for r in part})
        lines = [f'# Chunk {n:03d}: {len(part)} functions ({", ".join(areas)})', '']
        for r in part:
            k = norm(r['address'])
            lines.append(f'## 0x{k:08x}  area={r["area"]}  tier={r["tier"]}  size={r["size"]}')
            if r['shape']:
                lines.append(f'shape: {r["shape"]}')
            lines.append('callers: ' + (', '.join(nm(x) for x in r['callers'][:25]) or '-')
                         + (f' (+{len(r["callers"]) - 25} more)' if len(r['callers']) > 25 else ''))
            lines.append('callees: ' + (', '.join(nm(x) for x in r['callees'][:40]) or '-'))
            if r['strings']:
                lines.append('strings: ' + ' | '.join(json.dumps(s, ensure_ascii=False) for s in r['strings']))
            lines += ['```c', sub(r['c']).strip(), '```', '']
        (out / 'chunks' / fn).write_text('\n'.join(lines), encoding='utf-8')
        index.append((fn, len(part), areas, part[0]['tier'] == 'fragment'))

    shutil.copy(ROOT / 'config/function_labels.csv', out / 'context/known_labels.csv')
    shutil.copy(ROOT / 'docs/function-census.csv', out / 'context/function-census.csv')
    for d in DOCS:
        if (ROOT / 'docs' / d).exists():
            shutil.copy(ROOT / 'docs' / d, out / 'context' / d)
    with open(out / 'chunks/INDEX.md', 'w', encoding="utf-8") as f:
        f.write('| chunk | functions | areas | fragments |\n|---|---|---|---|\n')
        for fn, cnt, areas, frag in index:
            f.write(f'| {fn} | {cnt} | {", ".join(areas)} | {"yes" if frag else ""} |\n')
    shutil.copy(Path(__file__).with_name('PROMPT.md'), out / 'PROMPT.md')
    shutil.copy(Path(__file__).with_name('PROMPT.md'), out / 'CLAUDE.md')
    (out / 'results').mkdir()
    (out / 'results/.gitkeep').write_text('', encoding="utf-8")
    print(f'{len(recs)} functions in {len(index)} chunks -> {out}')


if __name__ == '__main__':
    main()
