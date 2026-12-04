#!/usr/bin/env python3
"""Put a units.json (from tools/data/units.py) into the strategy guide's data block.

    python3 tools/data/units.py --lang en > units.json
    python3 tools/data/guide_inject.py docs/field-guide.html units.json

The guide is public, so only player-facing keys go in: internal record keys (ID, SPECIAL, EFFECT, VALUE) are
dropped, a few stat keys get readable names, and battle ids become ch<C>-<B> / floor<N> / map<N> instead of
the stage file names. Rewrites the contents of <script id="data" type="application/json"> in place.
"""
import json
import re
import sys

RENAME = {'PHYSICALATK': 'ATK', 'MAGICATK': 'MAG', 'STAGE': 'SHOP'}
DROP = {'ID', 'SPECIAL', 'EFFECT', 'VALUE'}


def fix(r):
    out = {}
    for k, v in r.items():
        if k in DROP:
            continue
        k = RENAME.get(k, k)
        if k == 'ATK' and out.get(k):  # weapons list physical and magic attack; keep the first non-zero one
            continue
        out[k] = v
    return out


def main(page, src_json):
    src = open(page, encoding='utf-8').read()
    d = json.load(open(src_json, encoding='utf-8'))
    for it in d['items']:
        if it.get('stats'):
            it['stats'] = fix(it['stats'])
        if it.get('levels'):
            it['levels'] = {l: fix(r) for l, r in it['levels'].items()}
    for u in d['units']:
        w = u.get('weapon')
        if w and w.get('levels'):
            w['levels'] = {l: fix(r) for l, r in w['levels'].items()}
    names = {it['id']: it['name'] for it in d['items']}
    idmap = {}
    for b in d['battles']:
        new = ('ch%d-%d' % (b['chapter'], b['battle']) if b.get('chapter') else
               'floor%d' % b['tower_floor'] if b.get('tower_floor') else 'map%d' % b['tower_layout'])
        idmap[b['id']] = new
        b['id'] = new
        ids = b.get('loot_ids') or []
        b['loot'] = [names.get(ids[i], 'Unidentified item' if re.match(r'soul #\d+$', x) else x) if i < len(ids) else x
                     for i, x in enumerate(b['loot'])]
    d['tower']['fixed_layout'] = idmap.get(d['tower']['fixed_layout'], d['tower']['fixed_layout'])
    data = json.dumps(d, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')
    m = re.search(r'(<script id="data" type="application/json">)(.*?)(</script>)', src, re.S)
    src = src[:m.start(2)] + data + src[m.end(2):]
    open(page, 'w', encoding='utf-8').write(src)
    print('battles', len(d['battles']), file=sys.stderr)


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
