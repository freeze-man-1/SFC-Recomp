"""Splits the game's UTF-16 text files into translatable pieces and puts translations back.

Every text file is UTF-16LE with a BOM and CRLF lines of `Key: value` fields separated by spaces, for example
    ID: 3000200 クナイ 極東のニンジャが使用する\\n手持ちのナイフ。      (ITEM.IDF: id, name, description)
    ID: 2 ヒロ。\\nカイゼルオーン地方で、またゾンビが\\n現れ…           (*.DLG: id, then the rest of the line)
Line breaks inside a text are the two characters backslash and n.

The game splits fields with its tokenizer (0x10ae28): one token ends at the first ASCII space or tab. So most text
fields are single tokens and a translation must not contain ASCII spaces; the builder turns them into U+00A0, which
the patched font draws as a space. Some fields take the rest of the line instead (REST below): dialogue lines,
which may hold ordinary spaces, and the WARRIOR.WPF contents, where each ASCII space marks a place the game puts a
word (a name or a stat); those are shown to translators as {1}, {2}, ... and must all stay, in order.
"""
import re

BOM = '﻿'

# (file extension, line key) -> (tokens before the text, spaces are word slots)
REST = {
    ('DLG', 'ID:'): (2, False),
    ('WPF', 'Contents:'): (1, True),
}

# (file extension, line key, second token) of lines that are not text to translate.
SKIP = {
    ('TXT', 'WordID:', '8'),   # name entry keyboard: hiragana
    ('TXT', 'WordID:', '9'),   # katakana
    ('TXT', 'WordID:', '10'),  # letters and digits
}


def is_text(token):
    return any(0x7f < ord(c) for c in token)


class Unit:
    """One translatable piece of a line."""

    def __init__(self, line, index, source, ext, key, field, slots=0):
        self.line = line      # line number in the file
        self.index = index    # n-th text piece on the line
        self.source = source  # Japanese, with real newlines for \\n and {n} for word slots
        self.ext = ext
        self.key = key        # first token of the line (numbers become '#')
        self.field = field    # token just before the text, e.g. 'Message:', or the key with the piece number
        self.slots = slots
        self.rest = (ext, key) in REST

    @property
    def kind(self):
        return (self.ext, self.field)


def _lines(data):
    text = data.decode('utf-16-le')
    assert text.startswith(BOM)
    return text[1:].split('\r\n')


def _tokens(line):
    return [t for t in re.split(r'[ \t]+', line) if t]


def _key(line):
    t = _tokens(line)
    k = t[0] if t else ''
    return ('#' if k.isdigit() else k), (t[1] if len(t) > 1 else '')


def _rest_split(line, lead, slots):
    """For a rest-of-line field: (the tokens before it and one separator, body, trailing whitespace). The game's
    tokenizer cuts one separator after the last token, so further leading spaces belong to the text."""
    m = re.match(r'^((?:[ \t]*\S+){%d}[ \t])(.*)$' % lead, line)
    if not m:
        return None
    body = m.group(2)
    if slots:
        return m.group(1), body, ''
    stripped = body.rstrip(' \t')
    return m.group(1), stripped, body[len(stripped):]


def units(ext, data):
    out = []
    for n, line in enumerate(_lines(data)):
        key, second = _key(line)
        if (ext, key, second) in SKIP:
            continue
        rest = REST.get((ext, key))
        if rest is not None:
            parts = _rest_split(line, *rest)
            if parts and is_text(parts[1]):
                src, count = parts[1], 0
                if rest[1]:
                    def slot(m):
                        nonlocal count
                        count += 1
                        return '{%d}' % count
                    src = re.sub(r'[ \t]', slot, src)
                out.append(Unit(n, 0, src.replace('\\n', '\n'), ext, key, key, count))
            continue
        index, prev = 0, ''
        for tok in _tokens(line):
            if is_text(tok):
                field = prev if prev.endswith(':') and prev != key else '%s%d' % (key, index)
                out.append(Unit(n, index, tok.replace('\\n', '\n'), ext, key, field))
                index += 1
            prev = tok
    return out


def rebuild(ext, data, translate):
    """translate(unit) -> game text for that piece (from to_game), or None to keep the Japanese. Returns the new
    file bytes; with nothing translated they equal the input."""
    lines = _lines(data)
    by_line = {}
    for u in units(ext, data):
        by_line.setdefault(u.line, []).append(u)
    for n, us in by_line.items():
        line = lines[n]
        if us[0].rest:
            t = translate(us[0])
            if t is not None:
                pre, _, trail = _rest_split(line, *REST[(ext, us[0].key)])
                lines[n] = pre + t + trail
            continue
        pieces = re.split(r'([ \t]+)', line)
        index = 0
        for i, tok in enumerate(pieces):
            if i % 2 == 0 and is_text(tok):
                t = translate(us[index])
                if t is not None:
                    pieces[i] = t
                index += 1
        lines[n] = ''.join(pieces)
    return (BOM + '\r\n'.join(lines)).encode('utf-16-le')


def to_game(text, unit):
    """A translation (real newlines, {n} slots, normal spaces) in the form the game reads for that unit."""
    s = text
    # Only dialogue keeps ASCII spaces. In a slot field (WARRIOR.WPF) every ASCII space is a slot, also in an entry
    # whose Japanese has none ("Boost the city's trade" showed as "Boost"), so its spaces become U+00A0 too.
    if not unit.rest or REST[(unit.ext, unit.key)][1]:
        s = s.replace(' ', ' ')
    for i in range(1, unit.slots + 1):
        s = s.replace('{%d}' % i, ' ')
    return s.replace('\n', '\\n')
