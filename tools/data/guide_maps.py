#!/usr/bin/env python3
"""Build the strategy guide's battle maps from the stage data and put them in the page.

    python3 tools/data/guide_maps.py [--disc disc] [--chapters 22] [docs/field-guide.html]

For every story battle (stage CC-BB, chapters 1..N in stage numbering; the Neugard route's chapters 11-16 are
stage chapters 17-22) it reads, from JAPPACK/STAGE/STAGESTR.STR (the copy the game loads):
  MAPDATA/020CCBB.map  40x40 NODE(x, z, height band, walkable, type) cells, one per 10 world units
  AIL/020CCBB.AIL      unit groups: AITYPE (unit id, 0 = your party) and POSITION x y z (y = height)
  SAF/020CCBB.SAF      WIN 0 rout / 1 defeat WINTARGETAI / 2 hold until WINCT; LOSE 0 all retreat / 2 CT limit
and writes {"ch<C>-<B>": {x0, z0, rows, units, win, winTarget, winCT, lose, loseTarget, loseCT}} where rows are
the cropped grid ('.' = not walkable, digit = height band) and units are [unit id, [[x, z, height], ...]].
With a page path it replaces the contents of <script id="maps" type="application/json">; without one it prints
the JSON. A per-battle summary goes to stderr.
"""
import argparse
import collections
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'lang'))
import strpack  # noqa: E402


def toks(b):
    return [x.decode('latin1').strip() for x in re.split(rb'[\r\n\x00]+', b) if x.strip()]


def build(disc, last):
    p = strpack.read(os.path.join(disc, 'JAPPACK', 'STAGE', 'STAGESTR.STR'))
    out, stats = {}, collections.Counter()
    for ch in range(1, last + 1):
        for bt in range(1, 6):
            sid = '020%02d%02d' % (ch, bt)
            try:
                mt = toks(p.get('\\RESOURCE\\STAGE\\MAPDATA\\%s.map' % sid))
            except KeyError:
                continue
            nodes = {}
            for x in mt:
                if x.startswith('NODE'):
                    for a, b, h, m, ty in re.findall(r'\((-?\d+),(-?\d+),(-?\d+),(-?\d+),(-?\d+)\)', x):
                        nodes[(int(a), int(b))] = (int(h), int(m), int(ty))
                        stats[('h', int(h))] += 1
            groups, cur = [], None
            for x in toks(p.get('\\RESOURCE\\STAGE\\AIL\\%s.AIL' % sid)):
                if x == '{':
                    cur = {'unit': None, 'pos': []}
                elif x == '}':
                    groups.append(cur)
                elif x.startswith('AITYPE:'):
                    cur['unit'] = int(x.split(':')[1])
                elif x.startswith('POSITION:'):
                    X, Y, Z = [float(v) for v in x.split(':')[1].split()]
                    cur['pos'].append([round(X / 10, 1), round(Z / 10, 1), round(Y)])
            saf = {k.strip(): v.strip() for k, v in
                   (x.split(':', 1) for x in toks(p.get('\\RESOURCE\\STAGE\\SAF\\%s.SAF' % sid)) if ':' in x)}
            cells = [k for k, v in nodes.items() if v[1]] + [(int(q[0]), int(q[1])) for g in groups for q in g['pos']]
            x0 = max(0, min(c[0] for c in cells) - 1)
            x1 = min(39, max(c[0] for c in cells) + 1)
            z0 = max(0, min(c[1] for c in cells) - 1)
            z1 = min(39, max(c[1] for c in cells) + 1)
            rows = []
            for z in range(z0, z1 + 1):
                r = ''
                for x in range(x0, x1 + 1):
                    h, m, _ = nodes.get((x, z), (0, 0, 0))
                    r += '.' if not m else str(min(h, 9))
                rows.append(r)
            out['ch%d-%d' % (ch, bt)] = {
                'x0': x0, 'z0': z0, 'rows': rows,
                'units': [[g['unit'], [[round(q[0] - x0, 1), round(q[1] - z0, 1), q[2]] for q in g['pos']]]
                          for g in groups],
                'win': int(saf.get('WIN', 0)), 'winTarget': int(saf.get('WINTARGETAI', 0)),
                'winCT': int(saf.get('WINCT', 0)),
                'lose': int(saf.get('LOSE', 0)), 'loseTarget': int(saf.get('LOSETARGETAI', 0)),
                'loseCT': int(saf.get('LOSECT', 0))}
    for k, v in out.items():
        print(k, len(v['rows'][0]), len(v['rows']), v['win'], v['winTarget'], v['winCT'], v['lose'],
              v['loseTarget'], v['loseCT'], file=sys.stderr)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('page', nargs='?')
    ap.add_argument('--disc', default=os.path.join(ROOT, 'disc'))
    ap.add_argument('--chapters', type=int, default=22)
    a = ap.parse_args()
    data = json.dumps(build(a.disc, a.chapters), separators=(',', ':'))
    if not a.page:
        print(data)
        return
    src = open(a.page, encoding='utf-8').read()
    m = re.search(r'(<script id="maps" type="application/json">)(.*?)(</script>)', src, re.S)
    src = src[:m.start(2)] + data + src[m.end(2):]
    open(a.page, 'w', encoding='utf-8').write(src)


if __name__ == '__main__':
    main()
