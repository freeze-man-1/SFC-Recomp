"""Where the game's text lives, how pieces are grouped into catalogs, and a small gettext PO reader/writer.

A catalog (domain) is one .po file per language: lang/<code>/<domain>.po, made from lang/template/<domain>.pot.
An entry is keyed by (msgctxt, msgid): the context names the kind of field (item name, button, ...) and is left
out for dialogue. Identical Japanese of the same kind is translated once.
"""
import os
import re

import strpack
import textfile

# domain -> archives (relative to the pack folder) whose UTF-16 text files it covers
DOMAINS = {
    'ui': ['UI/TEXT.STR', 'UI/HIRODEC.STR'],
    'items': ['AI/ITEM.STR'],
    'abilities': ['AI/AIDESC.STR'],
    'briefing': ['UI/BRIEF.STR'],
    'events': ['EVENT/DLG.STR'],
    'stages': ['STAGE/STAGESTR.STR'],
    'battle': ['INGAME/INGAME.STR'],
}

DESCRIPTION = {
    'ui': 'Menus, message boxes, chapter and movie titles, training plans, story decisions',
    'items': 'Item names and descriptions',
    'abilities': 'Ability, character trait and skill names, conditions and effects',
    'briefing': 'Pre-battle briefings',
    'events': 'Story event dialogue',
    'stages': 'Dialogue inside stages',
    'battle': 'Battle dialogue',
}

# Limits from the loaders: item records keep 31 and 127 characters (LoadItemData), and every text line is read
# into a 256-character buffer (OpenWideTextFile), so a whole line in a file may hold at most 255.
LINE_LIMIT = 255
FIELD_LIMIT = {'item name': 31, 'item description': 127}

# Fields the game wraps by itself at any character: lines there are paragraphs, not screen lines.
AUTO_WRAP = {'character profile'}


def context(file_name, unit):
    stem, ext = file_name.rsplit('\\', 1)[-1].rsplit('.', 1)
    f = unit.field.rstrip(':0123456789')
    if ext == 'DLG':
        return ''
    if ext == 'IDF':
        return ['item name', 'item description'][unit.index]
    if ext == 'ADF' and stem in ('ABILITY', 'CHAR', 'SKILL'):
        return {'ABILITY': ['ability name', 'ability condition', 'ability effect'],
                'CHAR': ['character name', 'character profile'],
                'SKILL': ['skill name', 'skill description']}[stem][unit.index]
    if ext == 'ADF' and stem == 'MOVIE':
        return 'movie title'
    if ext == 'MSB':
        return 'message box' if f == 'Message' else 'button'
    if ext == 'TXT':
        return 'chapter name' if f == 'NAME' else 'ui word'
    if ext == 'WPF':
        return 'training plan'
    if ext == 'HDF':
        return {'Question': 'decision question', 'MenuItem': 'decision choice', 'Answer': 'decision answer'}[f]
    return '%s %s' % (ext, unit.field)


def text_files(pack_dir, archive):
    """(archive pack, [(entry name, extension, data)]) for the UTF-16 text files in one archive."""
    pack = strpack.read(os.path.join(pack_dir, archive))
    files = []
    for name, data, _, _ in pack.entries:
        if data[:2] == b'\xff\xfe':
            files.append((name, name.rsplit('.', 1)[-1].upper(), data))
    return pack, files


# --- PO files ---

def _quote(s):
    s = s.replace('\\', '\\\\').replace('"', '\\"').replace('\t', '\\t')
    parts = s.split('\n')
    lines = [p + '\\n' for p in parts[:-1]] + ([parts[-1]] if parts[-1] else [])
    if len(lines) <= 1:
        return '"%s"' % (lines[0] if lines else '')
    return '""\n' + '\n'.join('"%s"' % l for l in lines)


def _unquote(s):
    out, i = [], 0
    s = s[1:-1]
    while i < len(s):
        c = s[i]
        if c == '\\' and i + 1 < len(s):
            n = s[i + 1]
            out.append({'n': '\n', 't': '\t', '"': '"', '\\': '\\'}.get(n, '\\' + n))
            i += 2
        else:
            out.append(c)
            i += 1
    return ''.join(out)


class Entry:
    def __init__(self, ctxt, msgid, msgstr='', comments=None, refs=None, flags=None):
        self.ctxt = ctxt
        self.msgid = msgid
        self.msgstr = msgstr
        self.comments = comments or []  # '#.' lines (for translators, written by the extractor)
        self.refs = refs or []          # '#:' lines
        self.flags = flags or set()     # '#,' e.g. fuzzy
        self.translator = []            # '# ' lines (the translator's own notes)


def write_po(path, entries, header):
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('msgid ""\nmsgstr ""\n')
        for k, v in header.items():
            f.write('"%s: %s\\n"\n' % (k, v))
        for e in entries:
            f.write('\n')
            for c in e.translator:
                f.write('# %s\n' % c)
            for c in e.comments:
                f.write('#. %s\n' % c)
            for r in e.refs:
                f.write('#: %s\n' % r)
            if e.flags:
                f.write('#, %s\n' % ', '.join(sorted(e.flags)))
            if e.ctxt:
                f.write('msgctxt %s\n' % _quote(e.ctxt))
            f.write('msgid %s\n' % _quote(e.msgid))
            f.write('msgstr %s\n' % _quote(e.msgstr))


def read_po(path):
    """[Entry] without the header entry."""
    entries, cur, field = [], None, None
    vals = {}

    def finish():
        nonlocal cur
        if cur is not None and 'msgid' in vals:
            cur.ctxt = vals.get('msgctxt', '')
            cur.msgid = vals['msgid']
            cur.msgstr = vals.get('msgstr', '')
            if cur.msgid or cur.ctxt:
                entries.append(cur)
        cur = None
        vals.clear()

    with open(path, encoding='utf-8') as f:
        for raw in f:
            line = raw.rstrip('\n')
            if not line.strip():
                finish()
                continue
            if cur is None:
                cur = Entry('', '')
            if line.startswith('#,'):
                cur.flags |= {x.strip() for x in line[2:].split(',') if x.strip()}
            elif line.startswith('#.'):
                cur.comments.append(line[2:].strip())
            elif line.startswith('#:'):
                cur.refs.append(line[2:].strip())
            elif line.startswith('#'):
                cur.translator.append(line[1:].strip())
            elif line.startswith('"'):
                vals[field] += _unquote(line)
            else:
                m = re.match(r'(msgctxt|msgid|msgstr)\s+(".*")$', line)
                if not m:
                    raise ValueError('%s: cannot read line: %s' % (path, line))
                if m.group(1) == 'msgctxt' and 'msgid' in vals:
                    finish()
                    cur = Entry('', '')
                field = m.group(1)
                vals[field] = _unquote(m.group(2))
    finish()
    return entries
