#!/usr/bin/env python3
"""Extracts every character's and enemy's stats, and every battle's line-up, from the disc into JSON.

    python3 tools/data/units.py [--disc disc] [--lang en] > units.json

Sources (all under JAPPACK/):
  AI/AIDATA.STR  <id*100>.PAF  a unit's parameters, text lines in 128-byte records: CLASS, LV, HP, WT (wait),
                 STR, VIT, AGL, INT, LUK, eight element resistances (%), walk/run speed, WEAPONID, attack type and
                 range, SKILL1..3 (special attacks, FX id = skill id) with the level each is learned, ABILITY1..4
                 with their levels. Read by ParseCharacterFile (0x146e88).
  AI/AIDESC.STR  CHAR.ADF (names, profiles), SKILL.ADF, ABILITY.ADF (names and effects)
  AI/ITEM.STR    ITEM.IDF (item names), WEAPON.ICF (weapon stats by weapon level: id + level)
  STAGE/AIL.STR  02CCBB.AIL   a battle's units (chapter CC, battle BB): groups of AITYPE (the unit id; 0 = your party) with each unit's
                 LV, WEAPONLV, ARMORID, accessories and position. 02099BB is Spectral Tower floor BB+1
                 (00-09: the ordinary floors, whose levels the game raises with the floor).
  STAGE/SAF.STR  02CCBB.SAF   a battle's lighting, win/lose rules and up to six ITEM: rewards
  UI/TEXT.STR    CHAPTERNAME.TXT
English names come from lang/<code>/*.po when given (the Japanese otherwise). Output goes to stdout; the game's
data is copyrighted, so keep the JSON out of the repository.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'lang'))
import catalog  # noqa: E402
import strpack  # noqa: E402

STATS = ['LV', 'HP', 'WT', 'STR', 'VIT', 'AGL', 'INT', 'LUK']
ELEMENTS = ['FIRE', 'WATER', 'ICE', 'LIGHTNING', 'WIND', 'EARTH', 'DARK', 'HOLY']


def records(data):
    """Key/value lines of a 128-byte-record text file (PAF)."""
    out = {}
    for i in range(0, len(data), 128):
        r = data[i:i + 128].split(b'\0')[0].decode('cp932', 'replace').strip()
        if ':' in r:
            k, v = r.split(':', 1)
            out[k.strip()] = v.strip()
    return out


def tokens(data):
    """Braces and KEY: value tokens of a space-padded text file (AIL, ICF)."""
    text = data.decode('cp932', 'replace')
    return [t.strip() for t in re.findall(r'[{}]|[A-Z0-9_]+:[^\r\n{}]*?(?=\s{3,}|\r|\n|$)', text)]


def utf16(data):
    return data.decode('utf-16-le').lstrip('﻿')


def id_names(text):
    """ID: n name rest-of-line -> {n: (name, rest)}"""
    out = {}
    for line in text.split('\r\n'):
        m = re.match(r'ID:\s*(\d+)\s+(\S+)\s*(.*)', line)
        if m:
            out[int(m.group(1))] = (m.group(2), m.group(3).replace('\\n', '\n'))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--disc', default='disc')
    ap.add_argument('--lang', default='en', help='language for names (lang/<code>/*.po); ja for none')
    ap.add_argument('--lang-dir', default='lang')
    a = ap.parse_args()
    pack = lambda name: strpack.read(os.path.join(a.disc, 'JAPPACK', name))  # noqa: E731

    tr = {}
    if a.lang != 'ja':
        for domain in catalog.DOMAINS:
            path = os.path.join(a.lang_dir, a.lang, domain + '.po')
            if os.path.exists(path):
                for e in catalog.read_po(path):
                    if e.msgstr:
                        tr[(e.ctxt, e.msgid)] = e.msgstr.replace(' ', ' ')

    def en(ctxt, ja):
        return tr.get((ctxt, ja), ja)

    desc = pack('AI/AIDESC.STR')
    chars = id_names(utf16(desc.get('\\RESOURCE\\AI\\AIDESC\\CHAR.ADF')))
    skills = id_names(utf16(desc.get('\\RESOURCE\\AI\\AIDESC\\SKILL.ADF')))
    abilities = {}
    for line in utf16(desc.get('\\RESOURCE\\AI\\AIDESC\\ABILITY.ADF')).split('\r\n'):
        m = re.match(r'ID:\s*(\d+)\s+(\S+)\s+(\S+)\s*(.*)', line)
        if m:
            abilities[int(m.group(1))] = (m.group(2), m.group(3), m.group(4).replace('\\n', '\n'))
    items = pack('AI/ITEM.STR')
    item_names = id_names(utf16(items.get('\\RESOURCE\\ITEM\\ITEM.IDF')))

    weapons = {}  # weapon id -> {level: stats}
    for f in ('WEAPON.ICF', 'WEAPON2.ICF'):
        cur = None
        for t in tokens(items.get('\\RESOURCE\\ITEM\\' + f)):
            if t == '{':
                cur = {}
            elif t == '}' and cur:
                wid = int(cur.pop('ID'))
                weapons.setdefault(wid // 100 * 100, {})[wid % 100] = {k: int(v) for k, v in cur.items()
                                                                       if re.fullmatch(r'-?\d+', v)}
                cur = None
            elif cur is not None and ':' in t:
                k, v = t.split(':', 1)
                cur[k.strip()] = v.strip()

    units = {}
    ai = pack('AI/AIDATA.STR')
    for n in ai.names():
        if not n.endswith('.PAF'):
            continue
        fid = n.split('\\')[-1][:-4]
        r = records(ai.get(n))
        uid = int(fid) // 100
        ja = chars.get(uid, ('Unit %d' % uid, ''))[0]
        u = {'id': uid, 'ja': ja, 'name': en('character name', ja), 'class': r.get('CLASS'),
             'stats': {k: int(r[k]) for k in STATS},
             'resist': {k.lower(): int(r[k]) for k in ELEMENTS},
             'walk': float(r['WALKSPEED'].rstrip('f')), 'run': float(r['RUNSPEED'].rstrip('f')),
             'attack': {'type': r.get('ATKTYPE'), 'shape': r.get('ATKRANGETYPE'),
                        'range': float(r['ATKRANGE'].rstrip('f')), 'targets': int(r.get('ATKMULTITARGET', 1))},
             'skills': [], 'abilities': []}
        if r.get('WEAPONID', '0') not in ('0', ''):
            wid = int(r['WEAPONID'])
            wja = item_names.get(wid, ('?',))[0]
            u['weapon'] = {'id': wid, 'name': en('item name', wja), 'levels': weapons.get(wid, {})}
        for i in (1, 2, 3):
            sid = int(r['SKILL%dFX' % i])
            if sid:
                sja = skills.get(sid, ('?', ''))
                u['skills'].append({'id': sid, 'name': en('skill name', sja[0]), 'ja': sja[0],
                                    'learn': int(r['SKILL%dLV' % i])})
        for i in (1, 2, 3, 4):
            aid = int(r['ABILITY%d' % i])
            if aid:
                aja = abilities.get(aid, ('?', '', ''))
                u['abilities'].append({'id': aid, 'name': en('ability name', aja[0]), 'ja': aja[0],
                                       'when': en('ability condition', aja[1]),
                                       'effect': en('ability effect', aja[2]),
                                       'learn': int(r['ABILITY%dLV' % i])})
        units[uid] = u

    chapters = {}
    for line in utf16(pack('UI/TEXT.STR').get('\\RESOURCE\\UI\\TEXT\\CHAPTERNAME.TXT')).split('\r\n'):
        m = re.match(r'CHAPTER:\s*(\d+)\s+NAME:\s*(.*)', line)
        if m:
            chapters[int(m.group(1))] = en('chapter name', m.group(2).strip())

    battles = []
    ail = pack('STAGE/AIL.STR')
    for n in ail.names():
        sid = n.split('\\')[-1][:-4]
        groups, cur, unit = [], None, None
        for t in tokens(ail.get(n)):
            if t == '{':
                cur = {'unit': None, 'members': []}
            elif t == '}':
                groups.append(cur)
                cur = None
            elif cur is not None and ':' in t:
                k, v = (s.strip() for s in t.split(':', 1))
                if k == 'AITYPE':
                    cur['unit'] = int(v)
                elif k == 'ID':
                    unit = {}
                    cur['members'].append(unit)
                elif k in ('LV', 'WEAPONLV', 'ARMORID', 'ACCESSARY1ID', 'ACCESSARY2ID', 'APTITUDE') and unit is not None:
                    unit[k.lower()] = int(v)
        chapter, battle = int(sid[3:5]), int(sid[5:7])
        b = {'id': sid, 'groups': []}
        if chapter == 99:
            b['tower_floor'] = battle + 1  # 00-09 the ordinary floors, 54 floor 55 ... 99 floor 100
        else:
            b.update(chapter=chapter, chapter_name=chapters.get(chapter, ''), battle=battle)
        for g in groups:
            lv = [m.get('lv', 0) for m in g['members']]
            u = units.get(g['unit'])
            b['groups'].append({'unit': g['unit'], 'name': 'Your party' if g['unit'] == 0 else (u['name'] if u else '?'),
                                'count': len(g['members']), 'lv_min': min(lv) if lv else 0, 'lv_max': max(lv) if lv else 0,
                                'weapon_lv': max((m.get('weaponlv', 0) for m in g['members']), default=0),
                                'gear': sorted({x for m in g['members'] for x in (m.get('armorid', 0), m.get('accessary1id', 0),
                                                                                    m.get('accessary2id', 0)) if x})})
        battles.append(b)
    # Loot: STAGE/SAF.STR <id>.SAF lists up to six ITEM: lines. LoadStage (0x125c80) passes each to 0x125430, which
    # keeps an item id as it is and turns 1-15 into a weighted random pick from that loot class. Ordinary tower
    # floors are rolled by 0x1259d8 instead (one to six drops, classes by floor).
    saf = pack('STAGE/SAF.STR')
    loot = {}
    for n in saf.names():
        ids = [int(t.split(':', 1)[1].strip().strip('\0')) for t in tokens(saf.get(n)) if t.startswith('ITEM:')][:6]
        loot[n.split('\\')[-1][:-4]] = ids
    for b in battles:
        names = []
        for x in loot.get(b['id'], []):
            if x < 16:
                names.append('random item (class %d)' % x)
            else:
                names.append(en('item name', item_names[x][0]) if x in item_names else 'soul #%d' % x)
        b['loot'] = names if not (b.get('tower_floor', 0) and b['tower_floor'] <= 10) else ['random: 1-6 items rolled by floor']
    for b in battles:
        for g in b['groups']:
            g['gear'] = [en('item name', item_names.get(x, (str(x),))[0]) for x in g['gear']]

    json.dump({'units': [units[k] for k in sorted(units)], 'battles': battles, 'chapters': chapters}, sys.stdout,
              ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
