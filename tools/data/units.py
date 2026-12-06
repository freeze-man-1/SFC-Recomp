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
  STAGE/STAGESTR.STR, entry STAGE/AIL/02CCBB.AIL: a battle's units (chapter CC, battle BB): groups of AITYPE (the unit id; 0 = your party) with each unit's
                 LV, WEAPONLV, ARMORID, accessories and position. 02099BB is Spectral Tower boss floor BB+1, except
                 00-09: the ten layouts every ordinary floor picks from at random (see the tower note below).
  STAGE/STAGESTR.STR, entry STAGE/SAF/02CCBB.SAF: a battle's lighting, win/lose rules and up to six ITEM: rewards.
                 The game loads stages from STAGESTR.STR. STAGE/AIL.STR and STAGE/SAF.STR hold an older copy that
                 differs in 36 battles (line-ups and loot), so they are not used.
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
    # SKILL.SDF: one record per special (ID = the skill's FX id): TYPE PHY / FIRE ... HOLY / HEAL, SPECIAL status
    # (NONE, BLIND, POISON, SILENT, HEAVY, MORALE_*), MULTITARGET, RANGETYPE / RANGE / RANGELENGTH, DAMAGE (power),
    # MINMORALE and MORALECOST. FindSkillRecord (0x13da68) reads the same 80 records at battle start.
    sdf = {}
    cur = None
    for t in tokens(desc.get('\\RESOURCE\\AI\\AIDESC\\SKILL.SDF')):
        if t == '{':
            cur = {}
        elif t == '}' and cur is not None:
            if cur.get('ID'):
                sdf[int(cur['ID'])] = cur
            cur = None
        elif cur is not None and ':' in t:
            k, v = t.split(':', 1)
            cur[k.strip()] = v.strip()

    def skill_info(sid):
        r = sdf.get(sid)
        if not r:
            return {}
        num = lambda v: float(v.rstrip('f')) if '.' in v else int(v)  # noqa: E731
        return {'type': r.get('TYPE', '').lower(), 'status': r.get('SPECIAL', 'NONE').lower(),
                'power': num(r.get('DAMAGE', '0')), 'area': r.get('MULTITARGET', '0') == '1',  # 1: every unit in the shape (up to 10), 0: one
                'shape': r.get('RANGETYPE', ''), 'range': num(r.get('RANGE', '0')),
                'width': num(r.get('RANGELENGTH', '0')), 'morale_min': num(r.get('MINMORALE', '0')),
                'morale_cost': num(r.get('MORALECOST', '0'))}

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

    def icf(f):
        """Records of an item table (EQUIP.ICF, EXPEND.ICF): {id: {field: int}}."""
        out, cur = {}, None
        for t in tokens(items.get('\\RESOURCE\\ITEM\\' + f)):
            if t == '{':
                cur = {}
            elif t == '}' and cur:
                out[int(cur.pop('ID'))] = {k: int(v) for k, v in cur.items() if re.fullmatch(r'-?\d+', v)}
                cur = None
            elif cur is not None and ':' in t:
                k, v = t.split(':', 1)
                cur[k.strip()] = v.strip()
        return out

    def item(i, kind, extra):
        ja, desc = item_names.get(i, ('?', ''))
        return dict({'id': i, 'kind': kind, 'name': en('item name', ja), 'ja': ja,
                     'desc': en('item description', desc)}, **extra)

    # Every item: weapons (one record per weapon level 1-10, id = base + level; 30100xx are the skeletons' bones),
    # equipment (31xxxxx armor, 32xxxxx accessories; SPECIAL flags 0x10 accuracy +30, 0x20 crit +20, see
    # docs/battle-formulas.md), consumables (33xxxxx). STAGE is the first chapter a shop sells it (999: never).
    all_items = []
    for wid in sorted(weapons):
        all_items.append(item(wid, 'bone' if wid >= 3010000 else 'weapon', {'levels': weapons[wid]}))
    for i, r in sorted(icf('EQUIP.ICF').items()):
        all_items.append(item(i, 'armor' if i < 3200000 else 'accessory', {'stats': r}))
    for i, r in sorted(icf('EXPEND.ICF').items()):
        all_items.append(item(i, 'consumable', {'stats': r}))
    # Spirits (SPIRIT.ICF, ids 206-229, dropped by some battles): equipped on a skeleton, they add these stats and
    # give it their special attacks (SKILLnFX, learned at SKILLnLV). Their names (魔魂<name>, "Soul: <name>") are in
    # ITEM.IDF under the same ids.
    spirits, cur = {}, None
    for t in tokens(items.get('\\RESOURCE\\ITEM\\SPIRIT.ICF')):
        if t == '{':
            cur = {}
        elif t == '}' and cur:
            spirits[int(cur.pop('ID'))] = cur
            cur = None
        elif cur is not None and ':' in t:
            k, v = t.split(':', 1)
            cur[k.strip()] = v.strip()
    for i, r in sorted(spirits.items()):
        sk = []
        for n in (1, 2, 3):
            sid = int(r.get('SKILL%dFX' % n, '0'))
            if sid:
                sja = skills.get(sid, ('?', ''))[0]
                sk.append(dict({'id': sid, 'name': en('skill name', sja), 'learn': int(r.get('SKILL%dLV' % n, '0'))},
                               **skill_info(sid)))
        stats = {k: int(v) for k, v in r.items() if re.fullmatch(r'-?\d+', v) and not k.startswith(('SKILL', 'ATKFX'))}
        all_items.append({'id': i, 'kind': 'spirit', 'name': en('item name', item_names[i][0]) if i in item_names else 'Spirit %d' % i,
                          'ja': item_names[i][0] if i in item_names else '', 'desc': '', 'stats': stats,
                          'skills': sk})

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
                u['skills'].append(dict({'id': sid, 'name': en('skill name', sja[0]), 'ja': sja[0],
                                         'learn': int(r['SKILL%dLV' % i])}, **skill_info(sid)))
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

    stages = pack('STAGE/STAGESTR.STR')

    class StageView:  # one kind of stage file (AIL, SAF) inside STAGESTR.STR
        def __init__(self, kind):
            self.kind = '\\STAGE\\%s\\' % kind

        def names(self):
            return [n for n in stages.names() if self.kind in n]

        def get(self, n):
            return stages.get(n)

    battles = []
    ail = StageView('AIL')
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
            if battle < 10:
                b['tower_layout'] = battle  # ordinary-floor layouts, not floors
            else:
                b['tower_floor'] = battle + 1  # 49 floor 50, 54 floor 55 ... 99 floor 100
        else:
            b.update(chapter=chapter, chapter_name=chapters.get(chapter, ''), battle=battle)
        for g in groups:
            lv = [m.get('lv', 0) for m in g['members']]
            u = units.get(g['unit'])
            b['groups'].append({'unit': g['unit'], 'name': 'Your party' if g['unit'] == 0 else (u['name'] if u else '?'),
                                'count': len(g['members']), 'lv_min': min(lv) if lv else 0, 'lv_max': max(lv) if lv else 0,
                                'weapon_lv': max((m.get('weaponlv', 0) for m in g['members']), default=0),
                                'members': [[m.get('lv', 0), m.get('weaponlv', 0), m.get('armorid', 0),
                                             m.get('accessary1id', 0), m.get('accessary2id', 0)] for m in g['members']],
                                'gear': sorted({x for m in g['members'] for x in (m.get('armorid', 0), m.get('accessary1id', 0),
                                                                                    m.get('accessary2id', 0)) if x})})
        battles.append(b)
    # Loot: STAGE/SAF.STR <id>.SAF lists up to six ITEM: lines. LoadStage (0x125c80) passes each to 0x125430, which
    # keeps an item id as it is and turns 1-15 into a weighted random pick from that loot class. Ordinary tower
    # floors are rolled by 0x1259d8 instead (one to six drops, classes by floor).
    saf = StageView('SAF')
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
        b['loot'] = names if 'tower_layout' not in b else ['random: 1-6 items rolled by floor']
        b['loot_ids'] = loot.get(b['id'], []) if 'tower_layout' not in b else []
    for b in battles:
        for g in b['groups']:
            g['gear'] = [en('item name', item_names.get(x, (str(x),))[0]) for x in g['gear']]

    # Level growth (CreateAiCharacter 0x123d58, class switch at 0x3e3cb0): a unit at level LV gets, on top of its
    # file's stats, per[class] * (LV // 10) for sure, then LV % 10 single points, each to one stat by rand()%100
    # against the cumulative thresholds of pick[class] (in the order STR, VIT, INT, AGL, then LUK for the rest).
    # FUN_00145460 then caps STR/VIT/AGL/INT at 99 (the excess goes to LUK) and LUK at 99. Checked against the
    # Zombies of battle 1 (LV 1-3: one bonus point per level, max HP from the raised VIT).
    growth = {
        'A': {'per': {'STR': 3, 'VIT': 1, 'AGL': 3, 'INT': 1, 'LUK': 2}, 'pick': {'STR': 30, 'VIT': 10, 'INT': 10, 'AGL': 40, 'LUK': 10}},
        'T': {'per': {'STR': 3, 'VIT': 1, 'AGL': 4, 'INT': 1, 'LUK': 1}, 'pick': {'STR': 30, 'VIT': 10, 'INT': 10, 'AGL': 40, 'LUK': 10}},
        'W': {'per': {'STR': 4, 'VIT': 2, 'AGL': 2, 'INT': 1, 'LUK': 1}, 'pick': {'STR': 40, 'VIT': 10, 'INT': 10, 'AGL': 30, 'LUK': 10}},
        'B': {'per': {'STR': 4, 'VIT': 2, 'AGL': 2, 'INT': 1, 'LUK': 1}, 'pick': {'STR': 40, 'VIT': 10, 'INT': 10, 'AGL': 30, 'LUK': 10}},
        'M': {'per': {'STR': 0, 'VIT': 1, 'AGL': 3, 'INT': 5, 'LUK': 1}, 'pick': {'STR': 0, 'VIT': 10, 'INT': 40, 'AGL': 40, 'LUK': 10}},
    }
    # Spectral Tower (chapter 99), read from the code and checked by running each routine for every floor and every
    # rand()%100 value. LoadStage (0x125c80): boss floors (index 49, 54, 64, 74, 84, 94, 98, 99) load their own
    # 02099BB layout; every other floor loads layout 0209900-0209909 at random (rand()%10). Layouts 01-09 have six
    # party slots and ten AITYPE 0 / APTITUDE 2 slots that ParseAflFile (0x1232d8) fills with TowerPickEnemyType
    # (0x124970); layout 00 has a fixed set (4 Zombies, 2 Human Archers, 2 Human Mages, 2 Angels). On every tower
    # floor, bosses included, CreateAiCharacter sets each enemy's level with TowerEnemyLevel (0x124d88): the deployed
    # party's average level + rand()%5 - 2, held inside the floor band's [min, max], and its weapon level, armor and
    # accessories with TowerEnemyGear (0x124eb8). Bands are ten floors each.
    # enemies: [unit id, percent]; gear: [percent, weapon level, armor id, accessory 1, accessory 2].
    tower_bands = [
        ([1, 10], [3, 10], [[8, 15], [9, 15], [11, 10], [12, 10], [30, 10], [156, 10], [160, 10], [164, 10], [168, 10]],
         [[90, 1, 3100100, 0, 0], [10, 2, 3100300, 0, 0]]),
        ([11, 20], [10, 23], [[25, 30], [35, 15], [30, 10], [156, 10], [160, 10], [164, 10], [168, 10], [157, 5]],
         [[90, 3, 3100300, 0, 0], [10, 4, 3100500, 0, 0]]),
        ([21, 30], [18, 33], [[44, 15], [45, 15], [46, 15], [47, 15], [157, 10], [161, 10], [165, 10], [169, 10]],
         [[90, 5, 3100700, 0, 0], [10, 6, 3100900, 0, 0]]),
        ([31, 40], [28, 43], [[17, 15], [80, 15], [18, 10], [19, 10], [20, 10], [157, 10], [161, 10], [165, 10], [169, 10]],
         [[90, 7, 3100900, 0, 0], [10, 8, 3101100, 0, 0]]),
        ([41, 50], [40, 60], [[94, 15], [95, 15], [96, 15], [97, 15], [158, 10], [162, 10], [166, 10], [170, 10]],
         [[90, 9, 3101700, 0, 0], [10, 10, 3101800, 0, 0]]),
        ([51, 60], [5, 99], [[65, 15], [141, 15], [66, 10], [64, 10], [67, 10], [158, 10], [162, 10], [166, 10], [170, 10]],
         [[90, 1, 3100100, 0, 0], [10, 2, 3100300, 3205300, 0]]),
        ([61, 70], [15, 99], [[98, 15], [102, 15], [111, 15], [172, 15], [159, 10], [163, 10], [167, 10], [171, 10]],
         [[90, 3, 3100300, 3205300, 0], [10, 4, 3100500, 3205400, 3203700]]),
        ([71, 80], [25, 99], [[112, 15], [55, 15], [119, 10], [120, 10], [121, 10], [159, 10], [163, 10], [167, 10], [171, 10]],
         [[90, 5, 3100900, 3205400, 0], [10, 6, 3102800, 3205500, 3203800]]),
        ([81, 90], [40, 99], [[166, 20], [133, 20], [10, 20], [13, 20], [159, 5], [163, 5], [167, 5], [171, 5]],
         [[90, 7, 3101100, 3206000, 0], [10, 8, 3102900, 3205500, 3204100]]),
        ([91, 100], [55, 99], [[149, 20], [173, 20], [10, 20], [13, 20], [159, 5], [163, 5], [167, 5], [171, 5]],
         [[90, 9, 3101700, 3205500, 3204100], [10, 10, 3103100, 3206100, 3204200]]),
    ]
    tower = {'boss_floors': [50, 55, 65, 75, 85, 95, 99, 100], 'random_slots': 10, 'fixed_layout': '0209900',
             'bands': [{'floors': f, 'level': lv, 'enemies': en_, 'gear': ge} for f, lv, en_, ge in tower_bands]}
    json.dump({'units': [units[k] for k in sorted(units)], 'battles': battles, 'chapters': chapters,
               'items': all_items, 'growth': growth, 'max_level': 99, 'tower': tower}, sys.stdout,
              ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
