# Translations

The game's text is in gettext catalogs, one folder per language. The Japanese original is the disc as it is.
Menu words that are pictures (buttons, status labels, battle results) are redrawn from `lang/<code>/images.json`
(see [Words in pictures](#words-in-pictures)).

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

## Making a translation from the release

The release has the same tools, but not the templates: they quote the game's script, so each translator makes them
from their own disc. Use the folders the launcher shows: `DISC` is the game files folder (step 1, for example
`~/.local/share/sfc-recomp/disc`) and `LANG` is the data folder's `lang` (`~/.local/share/sfc-recomp/lang`;
`%LOCALAPPDATA%\sfc-recomp\lang` on Windows). Run these from the release folder:

```bash
python3 tools/lang/extract.py --disc DISC --out LANG/template
```

```bash
python3 tools/lang/update.py de --name Deutsch --lang LANG
```

Translate `LANG/de/*.po`, then build:

```bash
python3 tools/lang/build.py de --disc DISC --lang LANG
```

The language then shows in the launcher's list and in the game's options (F10), marked as your own translation.
The launcher never removes or replaces it: adding a pack with the same code stops with a message instead, so
rename the folder (and the code) if you want both. Run `extract.py` and `update.py` again after a release changes
the templates; your translations are kept. On Windows use `py -3` in place of `python3`.

## Sharing a translation

The `.po` files quote the game's Japanese script (every `msgid`), so they are not published. Share a **language
pack** instead: it holds only your translations, each tied to the place in the game's files it replaces and to a
12-character hash of the Japanese there, never the Japanese itself.

```bash
python3 tools/lang/pack.py export en --version 1.0 --author "Your name"
```

This writes `sfc-lang-en.sfclang` (a zip: `pack.ini`, `entries.jsonl` and `lang/en/README.txt` when there is one).
`export` refuses a translation that still contains Japanese characters, even a name left as it was; translate it or
leave the entry empty so it stays Japanese in the game. `pack.py info FILE` shows a pack's details.

Players add the pack in the launcher (**Add language pack…**, or its `https://` address), or with
`python3 tools/lang/pack.py install FILE|URL --disc DIR --lang DIR`. Adding a newer version of an installed pack
asks first (`--replace` on the command line); a folder holding a translation that was not installed from a pack
is never overwritten. The installer reads the Japanese from their
disc, places each translation where the place and the hash match, writes `lang/<code>/*.po` on their computer and
runs `build.py`. Entries that don't match stay Japanese, and the installer says how many.

Publish packs on their own (their own repository and releases), not in this project or its release bundles: the
release check refuses `*.sfclang`. A translation of the game's script is the rights holder's to authorise; keeping it
apart means the release itself carries nothing of the game.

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

## Words in pictures

The main and organize menus, the status screen's labels and element names, and the battle start/result banners are
drawn from RenderWare textures in `JAPPACK/UI/MAP.STR` (MAP001, MAP005: labels and big buttons; MAP002: menu
buttons; MAP003: battle start, victory/defeat, win/lose panels, defeat menu). `lang/<code>/images.json` lists,
for each texture, the boxes to wipe and the words to draw there, with a few text styles (font, size, colours,
shadow, outline, glow). `build.py` reads the textures from the disc, redraws them and writes `MAP.STR` to the build
folder; the file itself holds only coordinates and the translation, so it goes into language packs as it is. It
needs Python's Pillow and numpy (`pip install pillow numpy`; the Windows release includes both); without them those
words stay Japanese.

```bash
python3 tools/lang/images.py en --png /tmp/check
```

writes each texture before and after, to check the boxes. Words are fitted into their box (squeezed sideways, then
made smaller), so keep the box where the Japanese was: the game shows only that part of the texture. Fonts are
found with fontconfig (DejaVu Sans by default) or in the Windows fonts folder; `"fonts"` in the file names others.
Tools: `rwtex.py` (texture dictionaries), `images.py`.

## Movie subtitles

The story movies are spoken, with no text on screen. A translation can subtitle them with SubRip files in
`lang/<code>/movies/`, named after the movie's place under `MOVIE/` on the disc:

```
lang/en/movies/0/2200300.srt        subtitles for MOVIE/0/2200300.PSS
lang/en/movies/SKILL/0600300.srt    subtitles for MOVIE/SKILL/0600300.PSS
lang/en/movies/font.ttf             optional: the letters to draw them with (default DejaVu Sans)
```

Times count from the movie's first picture. `build.py` checks the files and copies them, with the font, to
`lang/<code>/build/SUBTITLES/`, which the PC, Android and browser versions read. There they are drawn over the movie,
and F10 > Game > Movie subtitles (shown only when the language has subtitles) turns them off, puts them on the
picture at the bottom or the top, or under the picture (the movie is then shown a little smaller), and sets their
size. `python3 tools/lang/subtitles.py check en` lists the subtitled movies and any problems.

A PS2 has no such overlay, so for the disc image the subtitles are drawn into the movies themselves, and only when
the player asks for it: `tools/make_en_iso.py ... --movie-subtitles` (see
[docs/english-iso.md](../docs/english-iso.md)). Language packs carry the `.srt` files and the font; like the
catalogs, they must not hold Japanese text, so a pack is refused while a subtitle line still has some.

To start a translation, `tools/lang/movie_transcribe.py` writes a timed Japanese draft of every movie from your own
disc, using speech recognition (Whisper) on your computer:

```bash
python3 -m venv ~/.cache/sfc-whisper && ~/.cache/sfc-whisper/bin/pip install faster-whisper
~/.cache/sfc-whisper/bin/python tools/lang/movie_transcribe.py <disc folder> --lang en
```

The drafts go to `lang/<code>/movies-ja/` (ignored by git; they are the game's script, so keep them to yourself). Copy
a draft into `lang/<code>/movies/`, replace each line with your translation and fix the times where needed. Speech
recognition gets names and quiet lines wrong, so check against the movie. The first run downloads the Whisper model
(large-v3, about 3 GB; `--model medium` is smaller and faster). The whole disc takes a few hours on a CPU, and the tool
continues where it stopped.

## How it works

The game reads its text from UTF-16 files inside `.STR` archives under `JAPPACK/`. `build.py` copies an archive,
replaces the translated text pieces, and writes it to `lang/<code>/build/JAPPACK/...` with the disc's layout. It
also writes a copy of `RESOURCE/FONT/JAPFONT.XBF` with a no-break space (U+00A0) that looks like a space. The
game cuts most fields at ASCII spaces, so the builder writes spaces in one-word fields (names, menu words) as
U+00A0. The runtime's disc file server (`overrides/sfc_fs.cpp`, `Disc::layered`) serves any file found in the
build folder in place of the disc's copy. The game code is not changed.

The game's own ASCII letters were made for the odd English word in Japanese text: two baselines, uneven gaps and
1-pixel stems. `build.py` redraws them (codes 0x21-0x7E and the space) from an outline font with its real widths on
one baseline, and draws their high-resolution glyphs from the same outline (`latinfont.py`). The outline is DejaVu
Sans at 18 px, shipped in `tools/lang/fonts` so every computer draws the same letters; without it, an installed Noto
Sans, Segoe UI or Arial at 20 px with one pixel between letters. Translations are wrapped and checked with those
widths. A save state keeps the font the game loaded at boot, so new letters show after starting the game afresh. `latin_font = no` in
`lang/<code>/language.ini` keeps the game's letters.

Tools: `tools/lang/pack.py` (language packs), `strpack.py` (archives), `xbf.py` (font), `latinfont.py` (letters), `hdfont.py` (high-resolution glyphs), `textfile.py` (text files), `catalog.py` (domains,
field kinds, limits, PO files), `layout.py` (room and wrapping), `extract.py`, `update.py`, `build.py`.
