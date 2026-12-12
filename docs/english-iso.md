# English disc image for a PS2 or PCSX2

`tools/make_en_iso.py` puts a translation's game files (`lang/<code>/build`, made by `tools/lang/build.py`) into a
copy of the original disc image, so the translation also plays on a real PS2 or in a PS2 emulator. It can also
write a BPS patch from the original image to the new one. Players apply the patch to their own image and don't need
this project's tools.

Only the Python standard library is needed (3.8 or later). Nothing the tool writes belongs in git or a release
bundle: the image is the game, and the patch carries the translation (see [Sharing](#sharing)).

## Making the image

```bash
python3 tools/lang/build.py en
```

```bash
python3 tools/make_en_iso.py "Spectral Force Chronicle (Japan).iso" --out runs/tas-scratch/iso/sfc-en.iso --bps runs/tas-scratch/iso/sfc-en.bps
```

The tool:

1. checks the image's SHA-1 against the known dump of SLPM-65967 (`launcher/data/slpm_65967.sha1`,
   `bcfc52dc…6714`, 3,138,781,184 bytes). An image with another SHA-1 is checked file by file. If every file
   matches it is the same game in another layout: `--force` builds from it, but no patch is written, since a patch
   applies only to the known dump;
2. replaces each disc file found in the build folder. Paths match without regard to case, so
   `JAPPACK/UI/TEXT.STR` replaces `\JAPPACK\UI\TEXT.STR;1`. Files that are not on the disc are listed and left
   out (today only `HDFONT.BIN`);
3. reads the new image back through ISO 9660 and UDF and checks every file: replaced files equal the build folder's,
   and all the others are byte-identical to the original;
4. with `--bps`, writes the patch.

The tool puts on the disc whatever the build folder holds, so a build made from only some catalogs still makes a
working image, just a mostly Japanese one. To catch that, it lists the translated files a full build has and this
folder lacks, with a likely reason for each, before it copies anything and again at the end: an archive for
each catalog in `catalog.DOMAINS`, `UI/MAP.STR` when `images.json` exists, and the font. A full English build
replaces 10 disc files and patches the ELF, which the read-back counts as "11 replaced, 152 byte-identical".
"2 replaced" means the build had only `DLG.STR` and `INGAME.STR`. Players who apply the BPS patch never see this:
the patch carries the whole build.

Without `--out`, the image goes next to the original as `"<name> [en].iso"`. `--lang de` or `--build DIR` picks
another translation. The tool reads whatever the build folder holds when it runs, so run it again after each
`build.py`. A run takes about a minute: most of it is copying 3 GB and the two SHA-1 passes.

### Movie subtitles (optional)

```bash
python3 tools/make_en_iso.py "Spectral Force Chronicle (Japan).iso" --movie-subtitles
```

draws the translation's movie subtitles (`lang/<code>/build/SUBTITLES`, see [lang/README.md](../lang/README.md))
into the movies on the image. A PS2 cannot overlay text or turn it off, so this is a choice made when the image is
built: leave the option out for movies without subtitles. `--subtitle-position top` puts the text at the top of the
picture instead of the bottom (the story movies are letterboxed, so the bottom places it in the black bar).

Each subtitled movie is decoded, the subtitles drawn into its pictures with ffmpeg's libass, and the video encoded
again as MPEG-2 at the same size and frame rate (`tools/lang/pssburn.py`). The new video is poured back into the
movie's own video packets, so the file keeps its exact size and its place on the disc, and the sound and every pack
header stay byte-identical. It needs ffmpeg with libass (Linux packages and the usual Windows builds have it) and
takes a few seconds a movie. The re-encoded movies do not compress, so a BPS patch made with this option is about
1.5 GB bigger; a patch for sharing is best made without it, and players add the subtitles to their own image.

### The English pack (one zip for every platform)

```bash
python3 tools/release/make_english_pack.py --iso "Spectral Force Chronicle (Japan).iso" --screenshots <pictures>
```

rebuilds `lang/en`, makes the image and the patch in a work folder under `runs/`, measures the image (size, MD5,
SHA-1, CRC-32), deletes it (`--keep-iso PATH` keeps it) and writes `dist/SFC-English-Pack.zip`: the patch, the
build folder and catalogs, `make_en_iso.py` with `tools/lang`, the disc's file list, the pictures, and a
`README.txt` made from `tools/release/english_pack_README.txt` with the checksums filled in. That guide covers
PCSX2 and real PS2s (any BPS patcher, or the script), the PC port on Windows and Linux, Android and the Steam Deck.
The zip holds game files rebuilt from the disc: it follows the rules in [Sharing](#sharing), not a release.

### Applying the patch (players)

```bash
python3 tools/make_en_iso.py --apply sfc-en.bps "Spectral Force Chronicle (Japan).iso" "Spectral Force Chronicle (English).iso"
```

Any BPS patcher works too, for example Floating IPS (Flips) or beat. Before writing anything, the patch checks that
the source is the known image (CRC-32). It checks the result the same way.

## How the image is rebuilt

The disc is an ISO 9660 + UDF 1.02 bridge, as Sony's CDVDGEN makes them: 163 files, packed with no gaps, with a UDF
anchor in the last sector. The PS2 and PCSX2 read the ISO 9660 side; Linux's UDF driver and some PC tools read UDF.
7-Zip lists it as ISO and refuses its UDF side, the original disc's as well.

- **Unchanged files keep their sectors.** The image differs from the original only where it has to, so the patch
  stays small.
- **A changed file that fits in its old sectors** is written in place. The rest of its last sector is zeroed: the
  game reads whole sectors, and the original disc pads with zeros.
- **A larger file moves to the end of the image.** Its old sectors keep the old bytes, and nothing points to them.
  Every text archive grows with English, so most of them move. `STAGESTR.STR` alone is 173 MB, and the image grows
  from 3.14 GB to 3.31 GB, well under a single-layer DVD.
- **ISO 9660:** each changed file's directory record gets its new extent and size (both byte orders), and the primary
  volume descriptor gets the new volume size. Directories and path tables don't move.
- **UDF:** each changed file's File Entry gets the new information length, block count and allocation descriptors,
  with its descriptor CRC and tag checksum fixed. The partition descriptors (main and reserve sequence) and the
  integrity descriptor's size table get the new partition length. The anchor that was in the last sector is written
  again at the new last sector, and the moved files start in the sector it used.
- **No sector numbers inside the game.** The game finds every file by name. Its data files go through RenderWare's
  file server (`RTFSSIOP.IRX`, see [native-fs-contract.md](native-fs-contract.md)), which asks the CD driver to
  look the path up; movies use `sceCdSearchFile`. Both read the ISO 9660 directory, so no LBA tables need fixing.
  The `.STR` archives' own tables hold offsets inside each archive, and `build.py` already writes them.
- **ELF patches:** the tool patches `SLPM_659.67` from two lists of `(virtual address, original bytes, new bytes,
  why)`: `ELF_PATCHES` in the tool for fixed changes (empty today), and `tools/lang/codepatch.py`
  `elf_patches(build)` for a language's layout changes. `build.py` writes those to `lang/<code>/build/LAYOUT.INI`
  from `images.json` `"layout"`. The PC runtime applies the same file while that language is active, so both builds
  get the same change. `LAYOUT.INI` itself is not a disc file and is never copied onto the image. Each address is
  mapped through the ELF's program headers and its original bytes are checked. The patched copy is written in place
  (same size), and the run lists each change.

### The patch

The BPS encoder is in the tool, since xdelta3 and Flips are not part of a usual Linux install. For each region of
the new image it copies from the original image: the old place for unchanged sectors and in-place files, and the old
copy for a moved file. It finds where the data lines up again after each change (BPS `SourceRead`/`SourceCopy`).
Only bytes that are really new are stored (`TargetRead`): the English text, the font's added glyph, the redrawn menu
textures, and the changed directory and UDF sectors. On 2026-11-30 the patch was 875 KB, 851 KB of it new data
(about 546 KB of that the redrawn `MAP.STR` textures).

## Verified (2026-11-30, `lang/en/build` of 07:04 that day)

| Check | Result |
|---|---|
| Original image SHA-1 | `bcfc52dcab92e9093f381c5009bfe3146e526714` (known dump) |
| New image | 1,618,642 sectors (3,314,978,816 bytes), SHA-1 `820676f30bb9281cb85649eafb53b0617f649f81` |
| Same, plus `LAYOUT.INI` `banner_half_offset = 36` (test build folder) | SHA-1 `afc289455235c554b5bdd42787aecb83c4c7fa36`: 11 replaced files (the ELF in place), 152 byte-identical; BPS 875 KB |
| Files replaced | 10: `AI/AIDESC.STR`, `AI/ITEM.STR`, `EVENT/DLG.STR`, `INGAME/INGAME.STR`, `STAGE/STAGESTR.STR`, `UI/BRIEF.STR`, `UI/TEXT.STR` moved to the end; `UI/HIRODEC.STR`, `UI/MAP.STR`, `RESOURCE/FONT/JAPFONT.XBF` in place |
| Tool's own read-back (ISO 9660 + UDF) | 10 replaced files equal `lang/en/build`, 153 byte-identical to the original, UDF agrees with ISO 9660 |
| `7z x` (ISO 9660) | all 163 files extract; 10 match the build, 153 match `slpm_65967.sha1` |
| `xorriso -extract` (ISO 9660) | the same |
| Linux kernel UDF mount (`udisksctl loop-setup -r`) | the same |
| `--apply` of the BPS patch to the original | SHA-1 equals the built image |
| PCSX2 2.8.2 (flatpak), SCPH-39001 BIOS | boots; English dialogue in the opening scene and the English main menu (redrawn buttons, "Funds", "1Ch. Undead Purge") |

Not tested: a real PS2 (disc or a loader such as OPL), and long stretches of play on PCSX2. The menu and the first
dialogue scene were checked; the native build already plays the same files through the same game code.

### Checking it in PCSX2 without touching your PCSX2 settings

The flatpak replaces `XDG_CONFIG_HOME`, so `--env` can't point it at a scratch config. Set it in a shell inside the
sandbox instead. With `CFG` a folder holding `PCSX2/inis/PCSX2.ini`:

```bash
flatpak run --filesystem=$PWD/runs/tas-scratch --command=sh net.pcsx2.PCSX2 -c "XDG_CONFIG_HOME=$PWD/runs/tas-scratch/pcsx2/config exec pcsx2-qt -fastboot -- $PWD/runs/tas-scratch/iso/sfc-en.iso"
```

That config needs `[Folders] Bios` pointing at a BIOS folder (also passed with `--filesystem=...:ro`) and
`[Hotkeys] Screenshot = Keyboard/F8`. Memory cards and screenshots then stay in the scratch folder.

## What the patch changes, and what stays PC-only

Almost everything the English translation changes is data. The one code change is the battle banner's layout, which
`LAYOUT.INI` asks for and the tool patches into the ELF.

| Change | Where | On the disc image |
|---|---|---|
| Translated text (UI, items, abilities, briefings, events, stages, battle) | 8 `.STR` archives under `JAPPACK/` | replaced |
| Menu words that are pictures | `JAPPACK/UI/MAP.STR` (textures MAP001/002/003/005) | replaced |
| No-break space glyph (U+00A0) for spaces in one-word fields | `RESOURCE/FONT/JAPFONT.XBF` | replaced |
| Sharp glyphs at render scale 2-4 | `HDFONT.BIN`, used only by the PC renderer (`PS2X_GS_GLYPHS`) | left out: not needed. A PS2 draws the game font at its own resolution; PCSX2 upscaling shows that font enlarged |
| Reading the language folder before the disc | `overrides/sfc_fs.cpp` (`Disc::layered`), `sfc_fs_bind.cpp` | done by the image itself: the files are on it |
| Win/lose banner halves closer together (`banner_half_offset`): the translated halves are narrower than 勝/利 | `LAYOUT.INI` → `tools/lang/codepatch.py`; PC runtime via `overrides/sfc_fs_bind.cpp` | ELF patch: 16 words in `ShowBattleBanner` (0x193E3C, 0x193E78-0x193EB0) |
| Language choice (`lang/settings.ini`, F10 options) | runtime | none: the image is English only. Keep the original image for Japanese |

Fixes made only in the PC runtime while bringing up English, and whether a console needs them:

| Fix | Why the PC needed it | PS2 / PCSX2 |
|---|---|---|
| Triangles sampled at the GS integer point, so the left column of letters like Y and T isn't cut (PS2Recomp `6cd177c`) | bug in our GS renderer | not needed: the real GS and PCSX2 already sample this way |
| Game heap up to the main stack; runtime reserve cut from 4 MB to 128 KB (tower floor 9 hang, `overrides/slpm_65967_override.cpp`) | our runtime gave the game about 4.9 MB less heap than a PS2 | not needed: a PS2 has the full heap. The larger English archives load through the same game code, which the PC build runs with less room |
| `XBF` bitmaps stay cumulative when glyphs are added (`tools/lang/xbf.py`) | tool bug | in the data: the image carries the fixed font |
| System language reported as English (OSD config) | runtime default | not needed: the game picks its pack folder (`LocalizePackPath`, 0x107a68) from its own setting, not straight from the OSD. Both the PC build (OSD English) and PCSX2 with a US BIOS read `JAPPACK` |

So no PC-only fix is left without a console equivalent. If a later fix changes game code (a wider text box, a
different wrap width), give it a console form as well: a `LAYOUT.INI` setting in `codepatch.py` if it depends on the
language, otherwise an `ELF_PATCHES` entry. Otherwise it won't reach a console.

The banner patch was checked with a test build folder holding `banner_half_offset = 36` (2026-11-30): the ELF on the
image differs from the disc's in exactly those 16 words, which equal `codepatch.banner_words(36)`, and the image
still boots in PCSX2 to the English title menu. The banner itself, after a won or lost battle, has not been seen on
PCSX2 or a PS2 yet.

## Sharing

The image is the game: never upload or commit it. The patch holds no game files, but it carries the translation of
the game's script and redrawn pieces of its menu textures. Publish it the way `lang/README.md` says for language
packs: on its own, not in this repository or its release bundles. Give its target SHA-1 with it, so players can
check their result.
