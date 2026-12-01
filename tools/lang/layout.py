"""Text room per kind of field, measured on the Japanese, and wrapping of translations to fit it.

Widths are in font pixels (sum of glyph advances from JAPFONT.XBF). A kind's room is its widest Japanese line and
its most lines; translations are wrapped at spaces to that width. Where the game's code draws a kind in a box of a
known size (SCREEN), that box is the room instead: the Japanese breaks anywhere, so its lines may be wider than the
box, but English must break at spaces before the game breaks it mid-word. docs/text-layout.md has the boxes.
"""

# (domain, context) -> (width in px, screen lines, where the code draws it). Kinds drawn by DrawTextParagraphs
# (0x1A1298), which breaks a line wider than the box at any character. tools/lang/fitcheck.py checks these and more.
SCREEN = {
    ('events', ''): (390, 4, 'MessageWindow_Render 0x1951A0: text at 28,337 in the bottom window'),
    ('stages', ''): (390, 4, 'MessageWindow_Render 0x1951A0: text at 28,337 in the bottom window'),
    ('battle', ''): (390, 4, 'MessageWindow_Render 0x1951A0: text at 28,337 in the bottom window'),
    ('briefing', ''): (390, 4, 'MessageWindow_Render 0x1951A0: text at 28,337 in the bottom window'),
    ('ui', 'decision question'): (390, 4, 'DecisionWindow_RenderText 0x19E060: same bottom window'),
    ('ui', 'decision answer'): (390, 4, 'DecisionWindow_RenderText 0x19E060: same bottom window'),
    ('ui', 'decision choice'): (526, 2, 'DecisionWindow_RenderChoice 0x19DED8: 550x73 box at 45,50'),
    ('ui', 'message box'): (412, 5, 'MessageBox_Layout 0x1AA7F0: the box grows around the text'),
    ('items', 'item description'): (360, 3, 'InfoBox_Render 0x1C6B28: 399x105 box'),
    ('abilities', 'ability effect'): (275, 3, 'AbilityDetail_Render 0x1C6498: effect at 181,305'),
    ('abilities', 'skill description'): (247, 4, 'SkillDetail_Render 0x1C7848: 271x93 box, 21 px lines'),
    ('abilities', 'character profile'): (245, 13, 'profile 0x1AC428 / 0x1C6330: 255x335 panel'),
}


class Room:
    def __init__(self):
        self.width = 0
        self.lines = 0

    def describe(self):
        return '%d line%s, %d px wide' % (self.lines, '' if self.lines == 1 else 's', self.width)


def width(font, line):
    return sum(font.width(c) or 0 for c in line)


def _filler(line):
    """Placeholder lines left in the data, like a row of the same kana."""
    return len(line) > 8 and len(set(line)) == 1


def rooms(domains, font):
    """{(domain, ctxt): Room}. Dialogue has no context, so each dialogue domain has its own room."""
    out = {}
    for domain, entries in domains.items():
        for (ctxt, msgid) in entries:
            r = out.setdefault((domain, ctxt), Room())
            lines = [l for l in msgid.split('\n') if not _filler(l)] or ['']
            r.lines = max(r.lines, len(lines))
            r.width = max(r.width, max(width(font, l) for l in lines))
    for key, (w, n, _) in SCREEN.items():
        if key in out:
            out[key].width, out[key].lines = w, n
    return out


def wrap(font, text, room):
    """Breaks lines of text that are wider than the room at spaces. Returns (text, problems)."""
    problems = []
    out = []
    for line in text.split('\n'):
        if width(font, line) <= room.width:
            out.append(line)
            continue
        cur = ''
        for word in line.split(' '):
            trial = word if not cur else cur + ' ' + word
            if cur and width(font, trial) > room.width:
                out.append(cur)
                cur = word
            else:
                cur = trial
        out.append(cur)
    for line in out:
        if width(font, line) > room.width:
            problems.append('line is %d px, room is %d: %s' % (width(font, line), room.width, line))
    if len(out) > room.lines:
        problems.append('%d lines, room is %d' % (len(out), room.lines))
    return '\n'.join(out), problems
