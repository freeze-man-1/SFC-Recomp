# Translations

The game's text is in gettext catalogs, one folder per language. The Japanese original is the disc as it is.
Images that contain text (title menu, buttons) are not covered yet.

```
lang/
  settings.ini          language the game shows (language = ja | en | ...)
  template/<domain>.pot the Japanese text, made by tools/lang/extract.py; do not edit
  <code>/language.ini   the language's name
  <code>/<domain>.po    translations (edit these)
  <code>/build/         made by tools/lang/build.py; the runtime reads it before the disc
```

| domain    | what |
|-----------|------|
| ui        | menus, message boxes, chapter and movie titles, training plans, story decisions |
| items     | item names and descriptions |
| abilities | abilities, character profiles, skills |
| briefing  | pre-battle briefings |
| events    | story event dialogue |
| stages    | dialogue inside stages |
| battle    | battle-scene dialogue (story scenes played on the battle map) |

## Choosing the language

Set `language = en` in `lang/settings.ini`, or set `PS2X_LANG=en` for one run. Put `ja` back for Japanese. The
runtime looks for `lang/` next to the disc folder; `PS2X_LANG_DIR` points it somewhere else. The log line
`[sfc-fs] language en: files from ...` confirms it.

## Adding a language

```bash
python3 tools/lang/update.py de --name Deutsch
```

This creates `lang/de/*.po` from the templates. Fill in the `msgstr` lines with any PO editor (Poedit, Lokalize,
Weblate) or a text editor, then build and play:

```bash
python3 tools/lang/build.py de
```

```bash
PS2X_LANG=de tools/run_game.sh 600
```

Run `update.py` again after the templates change; it keeps existing translations.

## Sharp text at higher resolutions

With `PS2X_GS_SCALE=2` (or 3, 4) the renderer replaces each character the game draws with a smooth, anti-aliased
glyph at that scale, so text stays crisp instead of blocky. `build.py` writes the glyphs to
`lang/<code>/build/HDFONT.BIN` from an outline font (Noto Sans CJK JP by default: `fonts-noto-cjk`). For Japanese
(the disc as it is), make them once with:

```bash
python3 tools/lang/hdfont.py ja
```

`tools/lang/hdfont.py <code> --ttf <font file>` uses another font. Each outline glyph is fitted to the game glyph's
ink, so spacing and line breaks do not change. Without the file, or at scale 1, the game's own pixels are shown.
`PS2X_GS_GLYPH_TRACE=1` prints character textures that have no high-resolution glyph.

## Rules for translations

- **Newlines** are line breaks on screen. Dialogue boxes hold 4 lines; each entry's `#. Room:` comment gives the
  lines and pixel width the Japanese used. The builder wraps lines that are too wide at spaces and lists every
  entry that still does not fit.
- **`{1}`, `{2}`** (training plans) mark where the game puts a name or stat. Keep each one, in order.
- **Characters** must exist in the game font: ASCII and Japanese are fine. Accented letters (é, ü, ...) are not
  in the font yet; the builder names any character it cannot draw.
- **Limits**: item names 31 characters, item descriptions 127, and any line in a game file 255 (a dialogue line
  plus its `ID: n ` prefix). The builder checks them.
- **Character profiles** are wrapped by the game itself; a newline there starts a new paragraph.
- Entries marked `fuzzy` or left empty stay Japanese, so a half-done translation still plays.
- The same Japanese of the same kind (`msgctxt`) appears once; its `#:` lines list everywhere it is used.

## How it works

The game reads its text from UTF-16 files inside `.STR` archives under `JAPPACK/`. `build.py` copies an archive,
replaces the translated text pieces, and writes it to `lang/<code>/build/JAPPACK/...` with the disc's layout. It
also writes a copy of `RESOURCE/FONT/JAPFONT.XBF` with a no-break space (U+00A0) that looks like a space. The
game cuts most fields at ASCII spaces, so the builder writes spaces in one-word fields (names, menu words) as
U+00A0. The runtime's disc file server (`overrides/sfc_fs.cpp`, `Disc::layered`) serves any file found in the
build folder in place of the disc's copy. The game code is not changed.

Tools: `tools/lang/strpack.py` (archives), `xbf.py` (font), `hdfont.py` (high-resolution glyphs), `textfile.py` (text files), `catalog.py` (domains,
field kinds, limits, PO files), `layout.py` (room and wrapping), `extract.py`, `update.py`, `build.py`.
