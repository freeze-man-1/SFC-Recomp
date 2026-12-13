#!/usr/bin/env python3
"""Merge function names returned by the hand-off session into config/function_labels.csv.

Each results file is a CSV with the header Address,Label,Category,Confidence,Evidence.
Rows are checked before anything is written: the address must be a known function
start, the label a C identifier not used elsewhere, the confidence one of
confirmed/likely/guess. Addresses that already have a label are skipped (reported),
never overwritten. Without --write it only prints what it would do.

usage: tools/naming/merge.py results1.csv [results2.csv ...] [--write] [--min likely]
"""
import argparse
import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LABELS = ROOT / 'config/function_labels.csv'
RANK = {'guess': 0, 'likely': 1, 'confirmed': 2}
IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{2,79}$')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('files', nargs='+')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--min', default='guess', choices=list(RANK))
    a = ap.parse_args()

    rows = list(csv.DictReader(open(LABELS, newline='', encoding="utf-8")))
    have = {int(r['Address'], 16) for r in rows}
    used = {r['Label'] for r in rows}
    starts = {int(r['address'], 16) for r in csv.DictReader(open(ROOT / 'docs/function-census.csv', encoding="utf-8"))}

    new, skipped = [], {}
    def skip(why, r):
        skipped.setdefault(why, []).append(r)

    for f in a.files:
        for r in csv.DictReader(open(f, newline='', encoding='utf-8')):
            r = {k.strip(): (v or '').strip() for k, v in r.items() if k}
            try:
                addr = int(r['Address'], 16)
            except (KeyError, ValueError):
                skip('bad address', r); continue
            conf = r.get('Confidence', '').lower()
            if addr not in starts: skip('not a function start', r); continue
            if addr in have: skip('already labeled', r); continue
            if not IDENT.match(r.get('Label', '')) or r['Label'].startswith('FUN_'):
                skip('bad label', r); continue
            if conf not in RANK: skip('bad confidence', r); continue
            if RANK[conf] < RANK[a.min]: skip(f'below --min {a.min}', r); continue
            if r['Label'] in used: skip('label already used', r); continue
            used.add(r['Label']); have.add(addr)
            new.append({'Address': f'0x{addr:08x}', 'Label': r['Label'],
                        'Category': r.get('Category', '') or 'unknown', 'Confidence': conf,
                        'Evidence': r.get('Evidence', '')})

    print(f'{len(new)} new labels')
    for why, rs in skipped.items():
        print(f'skipped {len(rs)}: {why}  e.g. {rs[0].get("Address")} {rs[0].get("Label")}')
    if not a.write:
        print('dry run; pass --write to update', LABELS.relative_to(ROOT))
        return
    new.sort(key=lambda r: int(r['Address'], 16))
    text = LABELS.read_text(encoding="utf-8")
    with open(LABELS, 'a', newline='', encoding="utf-8") as f:   # append only: existing rows stay byte-identical
        if text and not text.endswith('\n'):
            f.write('\n')
        w = csv.DictWriter(f, fieldnames=['Address', 'Label', 'Category', 'Confidence', 'Evidence'],
                           lineterminator='\n')
        w.writerows(new)
    print('appended', len(new), 'rows to', LABELS.relative_to(ROOT))


if __name__ == '__main__':
    main()
