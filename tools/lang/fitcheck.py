#!/usr/bin/env python3
"""Checks that a translation fits the boxes the game draws it in, with the font's real glyph widths.

    python3 tools/lang/fitcheck.py en [--disc disc] [--lang lang] [--jp] [--all]

The rules come from the game's drawing code (addresses in config/function_labels.csv; docs/text-layout.md explains
them). Three ways of drawing matter:
  - DrawTextParagraphs (0x1A1298): splits the text at each \\n, then breaks every paragraph at the box width at ANY
    character, so an English line wider than the box is cut in the middle of a word. Dialogue, message boxes,
    profiles, descriptions. Lines are checked against the width and the box's line count.
  - DrawText (0x1A0E78): one line, never wrapped; the box decides how wide it may be.
  - Text the game joins at run time (level-up and training messages, the "learned" popup, the chapter-end
    proposals): every piece is measured together, with the longest name, and each join must have a space where
    English needs one.
Fields with no rule from the code fall back to the room the Japanese had (the builder's check).

--jp runs the same rules on the Japanese, to see which limits the original breaks too. --all also lists warnings.
Exits 1 when something does not fit.
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog  # noqa: E402
import extract  # noqa: E402
import layout  # noqa: E402
import textfile  # noqa: E402
import xbf  # noqa: E402
import latinfont  # noqa: E402

NBSP = ' '


class Paras:
    """DrawTextParagraphs: char-wrapped at width, at most `lines` screen lines."""

    def __init__(self, width, lines, where):
        self.width, self.lines, self.where = width, lines, where

    def describe(self):
        return 'paragraphs, %d px, %s lines (%s)' % (self.width, self.lines or 'any', self.where)


class Line:
    """DrawText: a single line of at most `width` px."""

    def __init__(self, width, where):
        self.width, self.where = width, where

    def describe(self):
        return 'one line, %d px (%s)' % (self.width, self.where)


# --- what the code says, per field ---

def rule_for(domain, ctxt, ident):
    screen = layout.SCREEN.get((domain, ctxt))
    if screen:
        return Paras(*screen)
    if ctxt == 'ability name':
        return Line(110, 'StatusSkillBox_Render 0x1C3E90: 2x2 grid, 115 px columns, 112 px bars')
    if ctxt == 'chapter name' and ident and ident >= 101:
        return Line(98, 'TowerScreen 0x199AA8: 「name」 at x 215, description panel starts at 355')
    if ctxt == 'ui word' and ident:
        if 17 <= ident <= 29 or 111 <= ident <= 113:
            return Paras(400, 7, 'memory card messages 0x1A2CA8 / 0x1BA128')
        if ident in (76, 77, 78):
            return Line(85, 'ShopTabs_Render 0x1CB370: 85 px tabs')
        if ident in (99, 100):
            return Line(66, 'YesNoWindow_Render 0x1D2EE8: 70 px buttons')
        if ident == 36:
            return Line(128, 'TowerScreen_DrawFloors 0x199AA8: replaces the floor range at x 80; 「name」 at x 215')
        if ident == 109:
            return Paras(216, 5, 'TowerScreen_Render 0x1997E0: 226x139 panel, text at 360,229')
        if 54 <= ident <= 63:
            return Line(100, 'SkillDetail_Render 0x1C7910: element in a 108 px box, text 6 px in, morale box next to it')
        if ident in (64, 65):
            # The Japanese label is exactly 105 px (its full-width colon is half empty); the value covers anything wider.
            return Line(105, 'SkillDetail_Render 0x1C7910: label 6 px into a 147 px box, value "--" at +105 or a number right-aligned at +143')
        if ident in (79, 80, 81):
            return Line(200, 'LearnedPopup_Render 0x1A7450 (joined, see below)')
    return None


# Hint bars (HintBar_Render 0x191A10) as the code builds them: an int is a bare icon (HintBar_AddItem type 0),
# (icon, word) an icon, a UI word and a spacer (HintBar_AddIconText 0x192140). Icons are 21 px (72 for icons 2 and
# 3), spacers 21 px, shrunk to 10 when the bar is too wide; the whole bar is centred in the 640 px bottom bar.
HINT_BARS = {
    'level up 0x1A7230 (pick)': [12, (13, 70), (0, 13), (1, 74)],
    'level up 0x1A7230 (assign)': [12, (13, 72), 14, (15, 71), (0, 13), (1, 14)],
    'name entry 0x1B2878': [(2, 13), (0, 11), (5, 12), (1, 14)],
    'lists 0x1921A8': [(0, 13), (1, 14), (5, 47)],
    'army 0x1B7748': [(2, 48), 12, 13, 14, (15, 75), (0, 13), (1, 14)],
    'status 0x1C3CB8': [(4, 49), (5, 47)],
    'proposals 0x1D37A8': [12, (13, 75), (0, 13), (1, 14)],
    'decision 0x19E2D0': [12, (13, 75), (0, 13)],
}
HINT_BAR_ROOM = 640 - 2 * 21


class Font:
    def __init__(self, xbf_font):
        self.f = xbf_font

    def width(self, s):
        w = 0
        for c in s:
            if c == NBSP:
                c = ' '
            g = self.f.width(c)
            w += 21 if g is None else g
        return w

    def char_lines(self, para, width):
        """Screen lines DrawTextParagraphs makes of one paragraph (it breaks at any character)."""
        n, cur = 1, 0
        for c in para:
            cw = self.width(c)
            if cur + cw > width and cur > 0:
                n += 1
                cur = 0
            cur += cw
        return n


# --- reading the catalogs ---

def ids_by_line(disc):
    """{(file name, 1-based line): id} for the ID-keyed text files (UIWORD, MSGBOX, CHAPTERNAME, WARRIOR)."""
    out, kinds = {}, {}
    _, files = catalog.text_files(os.path.join(disc, 'JAPPACK'), 'UI/TEXT.STR')
    for name, ext, data in files:
        short = name.rsplit('\\', 1)[-1]
        last = None
        for n, line in enumerate(data.decode('utf-16-le')[1:].split('\r\n')):
            m = re.match(r'\s*(WordID|MessageID|CHAPTER):\s*(\d+)', line)
            if m:
                last = int(m.group(2))
            m = re.match(r'\s*UpgradeTo:\s*(\S+)\s+For:\s*(\S+)', line)
            if m:
                last = (m.group(1), m.group(2))
            if re.match(r'\s*(CoinGet|ExpGet):', line):
                last = 'plain'
            out[(short, n + 1)] = last
    return out


def entry_id(e, ids):
    for r in e.refs:
        parts = r.split(':')
        if len(parts) >= 3 and parts[-1].isdigit():
            v = ids.get((parts[-2], int(parts[-1])))
            if v is not None:
                return v
    return None


class Report:
    def __init__(self):
        self.errors, self.warnings = [], []

    def err(self, where, msg):
        self.errors.append('%s: %s' % (where, msg))

    def warn(self, where, msg):
        self.warnings.append('%s: %s' % (where, msg))


def show(s):
    return s.replace('\n', '\\n').replace(NBSP, ' ')


def check_paras(font, text, rule, where, rep):
    total = 0
    for i, para in enumerate(text.split('\n')):
        w = font.width(para)
        if w > rule.width and not JAPANESE:
            rep.err(where, 'line %d is %d px, the box breaks it at %d mid-word: "%s"' % (i + 1, w, rule.width, show(para)))
        total += font.char_lines(para, rule.width)
    if rule.lines and total > rule.lines:
        rep.err(where, '%d screen lines, the box shows %d' % (total, rule.lines))


def check_line(font, text, rule, where, rep):
    if '\n' in text:
        rep.err(where, 'has a line break; this field is drawn as one line')
    w = font.width(text.replace('\n', ''))
    if w > rule.width:
        rep.err(where, '%d px, room is %d (%s): "%s"' % (w, rule.width, rule.where, show(text)))


# --- text the game joins at run time ---

def join_problem(left, right):
    """Why `left` + `right` reads wrong in English, or None."""
    if not left or not right:
        return None
    a, b = left[-1], right[0]
    sp = (' ', NBSP, '\n')
    if a in sp and b in sp and a != '\n' and b != '\n':
        return 'double space'
    if a in sp or b in sp:
        return None
    if b in ".,!?:;)'’」" or a in '(+-「':
        return None
    if a.isalnum() and b.isalnum() or a in ".,!?:;'" and b.isalnum():
        return 'no space'
    return None


def check_joined(font, pieces, width, where, what, rep, joins=True):
    """pieces: [(label, text)] joined with no separator, drawn as paragraphs of `width`."""
    for (la, ta), (lb, tb) in zip(pieces, pieces[1:]) if joins else ():
        p = None if JAPANESE else join_problem(ta, tb)
        if p:
            rep.err(where, '%s: %s between %s "%s" and %s "%s"' % (what, p, la, show(ta), lb, show(tb)))
    text = ''.join(t for _, t in pieces)
    for para in text.split('\n'):
        w = font.width(para)
        if w > width and not JAPANESE:
            rep.err(where, '%s: "%s" is %d px, room %d' % (what, show(para), w, width))
    return text


def check_composed(font, tr, names, ids, rep):
    """tr: {('ui word'|'message box', id): text}. names: {'character': [...], 'skill': [...], 'stat': [...]}."""
    def word(i):
        return tr.get(('ui word', i))

    def msg(i):
        return tr.get(('message box', i))

    longest = lambda xs: max(xs, key=font.width) if xs else 'Name'  # noqa: E731
    name = longest(names['character'])
    stats = [word(i) for i in range(86, 91) if word(i)]
    stat = longest(stats) if stats else 'STR'
    w40, w41, w42, w43, w44, w45 = (word(i) for i in range(40, 46))

    def mb(pieces, what, where):
        if all(t is not None for _, t in pieces):
            check_joined(font, pieces, 412, where, what, rep)

    # LevelUp_ShowResultMessages 0x1A5B50
    lv = 'level up 0x1A5B50'
    mb([('word 42', w42), ('number', '1000'), ('message 16', msg(16))], 'EXP', lv)
    mb([('name', name), ('word 40', w40), ('format', ' Max HP '), ('number', '30'), ('message 15', msg(15))],
       'max HP', lv)
    for s in stats:
        mb([('name', name), ('word 40', w40), ('stat word', s), ('number', '1'), ('message 15', msg(15))],
           'stat', lv)
    # Training_ShowResultMessages 0x1D2058
    tr_ = 'training result 0x1D2058'
    for who in (('name', name), ('word 44', w44)):
        for what in [('stat word', s) for s in stats] + [('word 45', w45)]:
            mb([who, ('word 40', w40), what, ('word 41', w41), ('number', '1'), ('message 15', msg(15))],
               'stat', tr_)
    mb([('word 42', w42), ('number', '20000'), ('message 16', msg(16))], 'EXP', tr_)
    mb([('word 43', w43), ('number', '20000'), ('message 17', msg(17))], 'funds', tr_)
    # NameEntry_Confirm 0x1B3708: message 6 + "\n「 name 」\n" + word 16
    mb([('message 6', msg(6)), ('name', '\n「 ' + name + ' 」\n'), ('word 16', word(16))], 'name check',
       'name entry 0x1B3708')
    # LearnedPopup_Render 0x1A7450: word 80 (skill) or 79 (special), the name, word 81, from x 92 in a 480 px window
    for wid, pool in ((80, names['skill']), (79, names['skill'] + names['ability'])):
        if word(wid) and word(81):
            for i, n in enumerate(pool):
                check_joined(font, [('word %d' % wid, word(wid)), ('name', n), ('word 81', word(81))], 456,
                             'learned popup 0x1A7450', 'learned', rep, joins=i == 0)
    # hint bars
    for bar, items in HINT_BARS.items():
        if not all(word(it[1]) for it in items if isinstance(it, tuple)):
            continue
        icons = sum(72 if (it[0] if isinstance(it, tuple) else it) in (2, 3) else 21 for it in items)
        text = sum(font.width(word(it[1])) for it in items if isinstance(it, tuple))
        spacers = sum(1 for it in items if isinstance(it, tuple))
        if icons + text + 10 * spacers > HINT_BAR_ROOM:
            rep.err('hint bar ' + bar, '%d px even with 10 px spacers, the bar holds %d'
                    % (icons + text + 10 * spacers, HINT_BAR_ROOM))
        elif icons + text + 21 * spacers > HINT_BAR_ROOM:
            rep.warn('hint bar ' + bar, 'spacers shrink to 10 px (%d px)' % (icons + text + 21 * spacers))
    return stat, name


def check_proposals(font, entries, ids, name, stat, rep):
    """Proposals_BuildText 0x1D16F8 keeps two pieces of each WARRIOR.WPF text (split at its word slots) and builds
        UpgradeTo 1 For 1:     name + piece 1 + stat + piece 2
        UpgradeTo ALL For 1:   piece 1 + stat + piece 2
        UpgradeTo 1 For ALL:   name + piece 1 + piece 2
        UpgradeTo ALL For ALL: piece 1 + piece 2
    A name always comes first, whatever the translation's {n} order; a stat always sits between the pieces. Shown by
    ProposalText_Render 0x1D3260 (paragraphs of 330 px in a 400x73 box, 3 lines)."""
    where0 = 'training plan'
    for e in entries:
        kind = entry_id(e, ids)
        t = e.msgstr
        where = '%s "%s"' % (where0, show(t)[:30])
        # what the builder writes: the game cuts the text into pieces at each ASCII space
        nslots = len(re.findall(r'\{\d\}', e.msgid))
        unit = textfile.Unit(0, 0, e.msgid, 'WPF', 'Contents:', 'Contents:', nslots)
        game = textfile.to_game(t, unit)
        if game.count(' ') != nslots:
            rep.err(where, 'the game text has %d word breaks, the Japanese %d: "%s"' % (game.count(' '), nslots, game))
        if kind == 'plain' or kind is None:
            if re.search(r'\{\d\}', t):
                rep.err(where, 'has a {n} slot but the game puts nothing there')
            pieces = [('text', t)]
        else:
            up, for_ = kind
            slots = re.findall(r'\{(\d)\}', t)
            want = sorted(set(re.findall(r'\{(\d)\}', e.msgid)))
            if sorted(set(slots)) != want:
                rep.err(where, 'slots %s, the Japanese has %s' % (slots, want))
                continue
            name_first = up == '1'
            body = re.split(r'\{\d\}', t)
            if name_first:
                if not t.startswith('{1}'):
                    rep.err(where, 'the game puts the name first: start the text with {1}')
                    continue
                body = body[1:]
            body = [b for b in body]
            p1, p2 = (body + ['', ''])[:2]
            if len(body) > 2 and any(body[2:]):
                rep.err(where, 'text after the second slot is dropped: "%s"' % show(''.join(body[2:])))
            pieces = ([('name', name)] if name_first else []) + [('piece 1', p1)]
            if for_ == '1':
                pieces.append(('stat word', stat))
            pieces.append(('piece 2', p2))
            pieces = [(a, b) for a, b in pieces if b]
        text = check_joined(font, pieces, 330, where, 'proposal', rep)
        n = sum(font.char_lines(p, 330) for p in text.split('\n'))
        if n > 3:
            rep.err(where, 'proposal is %d lines, the box shows 3' % n)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('code', help='language folder under lang/, e.g. en')
    ap.add_argument('--disc', default='disc')
    ap.add_argument('--lang', default='lang')
    ap.add_argument('--jp', action='store_true', help='check the Japanese instead (baseline)')
    ap.add_argument('--all', action='store_true', help='also list warnings')
    a = ap.parse_args()
    global JAPANESE
    JAPANESE = a.jp

    font = Font(xbf.read(os.path.join(a.disc, 'RESOURCE', 'FONT', 'JAPFONT.XBF')))
    ids = ids_by_line(a.disc)
    jp = extract.collect(a.disc)
    rooms = layout.rooms(jp, font.f)
    if not a.jp:
        latinfont.apply(font.f, os.path.join(a.lang, a.code))  # the letters build.py draws the translation in
    rep = Report()

    tr, names, plans = {}, {'character': [], 'skill': [], 'ability': []}, []
    for domain in catalog.DOMAINS:
        path = os.path.join(a.lang, a.code, domain + '.po')
        if a.jp:
            entries = list(jp[domain].values())
            for e in entries:
                e.msgstr = e.msgid
        elif os.path.exists(path):
            entries = catalog.read_po(path)
        else:
            continue
        for e in entries:
            t = e.msgstr
            if not t or 'fuzzy' in e.flags:
                continue
            ident = entry_id(e, ids)
            if e.ctxt in ('ui word', 'message box') and isinstance(ident, int):
                tr[(e.ctxt, ident)] = t
            if e.ctxt in ('character name', 'skill name', 'ability name'):
                names[e.ctxt.split()[0]].append(t)
            if e.ctxt == 'training plan':
                plans.append(e)
                continue
            where = '%s.po %s"%s"' % (domain, ('[%s] ' % e.ctxt) if e.ctxt else '', show(e.msgid)[:24])
            rule = rule_for(domain, e.ctxt, ident if isinstance(ident, int) else None)
            if isinstance(rule, Paras):
                check_paras(font, t, rule, where, rep)
            elif isinstance(rule, Line):
                check_line(font, t, rule, where, rep)
            else:
                room = rooms.get((domain, e.ctxt))
                if room and e.ctxt not in catalog.AUTO_WRAP:
                    lines = t.split('\n')
                    w = max(font.width(x) for x in lines)
                    if w > room.width:
                        rep.warn(where, '%d px, the Japanese had %d (no rule from the code)' % (w, room.width))
                    if len(lines) > room.lines:
                        rep.warn(where, '%d lines, the Japanese had %d' % (len(lines), room.lines))

    stat, name = check_composed(font, tr, names, ids, rep)
    if not a.jp:
        check_proposals(font, plans, ids, name, stat, rep)

    for p in rep.errors:
        print('error:', p)
    if a.all:
        for p in rep.warnings:
            print('warning:', p)
    print('%d errors, %d warnings%s' % (len(rep.errors), len(rep.warnings), '' if a.all else ' (--all lists them)'))
    sys.exit(1 if rep.errors else 0)


if __name__ == '__main__':
    main()
