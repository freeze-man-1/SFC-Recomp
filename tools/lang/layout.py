"""Text room per kind of field, measured on the Japanese, and wrapping of translations to fit it.

Widths are in font pixels (sum of glyph advances from JAPFONT.XBF). A kind's room is its widest Japanese line and
its most lines; translations are wrapped at spaces to that width.
"""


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
