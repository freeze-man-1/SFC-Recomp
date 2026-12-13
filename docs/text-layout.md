# How the game lays out text

What the code does with a string, per kind of text, so a translation can be made to fit. Every address below is
labelled in `config/function_labels.csv`. `tools/lang/fitcheck.py` checks a language against these rules; the
builder (`tools/lang/build.py`) wraps the paragraph boxes at the same widths (`SCREEN` in `tools/lang/layout.py`).

```bash
python3 tools/lang/fitcheck.py en          # errors only; exit code 1 if something does not fit
python3 tools/lang/fitcheck.py en --all    # also fields that only have the Japanese room to go by
python3 tools/lang/fitcheck.py en --jp     # the same rules on the Japanese (3 original overflows)
```

## Font

`RESOURCE/FONT/JAPFONT.XBF`, one global font object (0x3F3BC4, loaded by `LoadXbfFont` 0x117020). Every glyph is
21 px high; the advance is per glyph (record byte +2, `Glyph_GetAdvance` 0x10EA78). Kana, kanji and full-width
marks are 21 px; ASCII is proportional:

| px | characters |
|----|------------|
| 4  | `' , . : ; I i \| `` ` `` |
| 5  | `! j l` |
| 7  | space `{ }` (U+00A0, which the builder adds, is drawn as a space) |
| 8  | `( ) t` |
| 9  | `" < > [ ] f r` |
| 10 | `^ y ~` |
| 11 | `* + - / = _ s` |
| 12 | `c e k x z` |
| 13 | `a g o v` |
| 14 | `$ F J L b d h n p q u` |
| 15 | `? E P R S T Y Z \` |
| 16 | `& 0-9 B C X` |
| 17 | `A D G H K N U V` |
| 18 | `# @ O Q` |
| 19 | `M w` |
| 20 | `% W m` |

A character the font lacks is drawn as the font's default glyph (the builder reports it). Lines are 21 px plus
the caller's line spacing (3 in the dialogue window, so 24 px per line).

## The three ways text is drawn

**`DrawText` 0x1A0E78** `(ctx, text, align 0 right / 1 left / 2 centre, rgba, x, y, scaleX, scaleY, maxW, maxH,
charSpacing, lineSpacing)`. One string, broken only at a real newline (0x0A). Almost every caller passes
maxW = maxH = 5000, so nothing is cut: a long word simply runs into whatever is drawn next to it. Its width limit
is the box around it.

**`DrawTextParagraphs` 0x1A1298** (`MeasureTextParagraphs` 0x1A15E8 measures the same way). Splits the text at the
two characters `\n` (what a PO newline becomes in the game files), then breaks each paragraph at maxW **at any
character** (the font's word-wrap flag is off). Japanese needs no spaces, so it wraps anywhere; an English line
wider than maxW is cut in the middle of a word. English lines must therefore be at most maxW wide and every
paragraph's own breaks must be put in by the translator (or by the builder, which wraps at spaces).

**`DrawTextClip21` 0x1A1030**. Draws one line and keeps it inside a clip window (ctx+0x334..+0x338) by dropping
whole characters, counting **21 px per character** whatever their real width. Used only by the item-effect rows
of 0x1C4B78 (clip x 69..307); English there loses characters early, so keep those words (UI words 101-104) short.

The engine's own wrapping (`Font_MeasureLine` 0x10FA48 with the word-wrap flag, which breaks only at ASCII spaces
and drops a line whose first word is too wide) is used by the text widgets (`TextWidget_*` 0x18C018..0x18C288),
which the game builds only for a few panels.

## Boxes

Widths are font pixels; "lines" are screen lines after the game's breaking.

| text | PO | drawn by | room |
|------|----|----------|------|
| story, stage, battle and briefing dialogue | events, stages, battle, briefing | `MessageWindow_Render` 0x1951A0: paragraphs at 28,337 in the 127 px bottom window, portrait on the right | 390 px, 4 lines |
| decision question and answer | ui `decision question`, `decision answer` | `DecisionWindow_RenderText` 0x19E060 (same window) | 390 px, 4 lines |
| decision choice | ui `decision choice` | `DecisionWindow_RenderChoice` 0x19DED8: 550x73 box at 45,50, text at 57,64 | 526 px, 2 lines |
| message box | ui `message box` | `ShowMessageBox` 0x1AAB00 / `MessageBox_Layout` 0x1AA7F0: the box is the text plus 100x81, centred on the entry's `Center:` | 412 px (5 lines is plenty) |
| memory card messages | ui words 17-29, 111-113 | 0x1A2CA8, 0x1BA128 | 400 px |
| character profile | abilities `character profile` | 0x1AC428, 0x1C6330: 255x335 panel, text at 71,105 | 245 px, 13 lines |
| item description | items `item description` | `InfoBox_Render` 0x1C6B28: 399x105 box at 121,322, text at 141,354, name centred at 332,291 | 360 px, 3 lines |
| ability effect | abilities `ability effect` | `AbilityDetail_Render` 0x1C6498: labels (UI words 82-84) at x 163, values at 181, effect at 181,305 | 275 px |
| skill description | abilities `skill description` | `SkillDetail_Render` 0x1C7848: 271x93 box, 21 px lines | 247 px, 4 lines |
| element, morale needed / cost | UI words 54-63, 64, 65 | same panel (0x1C7910): element in a 108 px box at +9; each morale label 6 px into a 147 px box at +133, value `--` at label +105 or a number right-aligned at the box end; the value is covered by a wider label | 100 px; 105 px |
| ability name | abilities `ability name` | `StatusSkillBox_Render` 0x1C3E90: Status > SKILL, 2x2 grid at panel+9+col*115, rows 24 apart, 112x23 bars | 110 px (爆炎の申し子 is 126 in Japanese and overlaps too) |
| tower hall names | ui `chapter name` 101-111 | 0x199AA8: floor range at x 80, 「name」 at x 215 in 260 px bars; the description panel starts at 355 | 98 px (plus the 21 px brackets) |
| tower top row | UI word 36 (異次元) | 0x199AA8: drawn in place of the floor range at x 80, before the 「name」 at x 215 | 128 px |
| tower description | UI word 109 | `TowerScreen_Render` 0x1997E0: paragraphs at 360,229 (maxW 5000) in a 226x139 panel | 216 px, 5 lines |
| shop tabs | UI words 76-78 | `ShopTabs_Render` 0x1CB370: centred at 275 / 364 / 453 | 85 px |
| Yes / No | UI words 99, 100 | `YesNoWindow_Render` 0x1D2EE8: centred at 295 / 379 in 70 px boxes | 66 px |
| movie tab | UI word 108 | 0x1AB7C8: centred at 298 | - |
| training plan | ui `training plan` | `ProposalText_Render` 0x1D3260: paragraphs in a 400x73 box | 330 px, 3 lines (after joining, below) |
| hint bar | UI words 11-15, 46-49, 70-75, 110 | `HintBar_Render` 0x191A10 | below |

Other fields (item names, skill names, chapter titles, movie titles, buttons, character names) have no box rule
from the code yet; fitcheck warns when they are wider than the Japanese was.

## Text the game joins

The game glues pieces together with `wcscat`/`swprintf` and no separator, so the spaces have to be inside the
pieces. In a UI word or message the builder keeps leading and trailing spaces (as U+00A0).

| where | built as | English now |
|-------|----------|-------------|
| `LevelUp_ShowResultMessages` 0x1A5B50 | word 42 + `%d` + message 16 | `EXP +` 1000 `!` |
| | name + word 40 + `" Max HP "` (format in the code) + `%d` + message 15 | Chiku `'s` Max HP 30 ` pts. up!` |
| | name + word 40 + stat word (86-90) + `%d` + message 15 | Chiku `'s` ` STR ` 1 ` pts. up!` |
| `Training_ShowResultMessages` 0x1D2058 | (name or word 44) + word 40 + (stat word or word 45) + word 41 + `%d` + message 15 | `Everyone` `'s` ` stats ` `+` 1 ` pts. up!` |
| | word 42 + `%d` + message 16; word 43 + `%d` + message 17 | `EXP +` 20000 `!`; `Funds +` 20000 `!` |
| `NameEntry_Confirm` 0x1B3708 | message 6 + newline + 「 name 」 + newline + word 16 | `Name:` / 「 Hiro 」 / `Is this OK?` |
| `LearnedPopup_Render` 0x1A7450: 480x100 window at 80,100, text from x 92, each piece placed at the previous one's measured width | word 80 (skill) or 79 (special) + name + word 81 | `Skill ` Guts ` learned!` |
| `WinConditions_Build` 0x193078 | word 53 / names joined by 、 and a space (U+3001 is an immediate at 0x1931D4) + word 51 / `"CT "` + `%d` + word 52 / word 50 | Ryuhein`, ` Chicol`, ` Yohwan ` defeated` (the builder draws 、 as a comma, below) |
| `SaveSlot_DrawLabels` 0x1B0B50, 0x1B9888 | `"%s%2d%s"`: number + word 30 + chapter name, also words 34-37 | 5` Ch.` Frozen Land |

The 、 in the battle goals comes from the code, not a text file. When a translation has no 、 of its own, the builder
makes the font draw U+3001 as a comma (also on the name-entry keyboard).

Message boxes are paragraphs of 412 px, so a joined message must stay under 412 px with the longest character
name (generic soldiers such as "Vampire Soldier" can level up too).

### Training plans (WARRIOR.WPF)

`LoadWarriorList` 0x1D0D80 keeps the first two space-separated pieces of each `Contents:` line;
`Proposals_BuildText` 0x1D16F8 then builds the proposal whatever order the translation's `{n}` have:

| entry | built as |
|-------|----------|
| `UpgradeTo: 1 For: 1` | name + piece 1 + stat word + piece 2 |
| `UpgradeTo: ALL For: 1` | piece 1 + stat word + piece 2 |
| `UpgradeTo: 1 For: ALL` | name + piece 1 + piece 2 |
| `UpgradeTo: ALL For: ALL` | piece 1 + piece 2 |
| `CoinGet:` / `ExpGet:` | the text, one piece |

So an entry whose Japanese starts with `{1}` must start with `{1}` in the translation too (the name is always
first), text after the second slot is dropped, and every ASCII space is a cut: the builder turns the spaces of
every training plan into U+00A0, also in the trade and mock-battle entries, which have no slot ("Boost the city's
trade" used to show as "Boost").

### Hint bars

Each `HintBar_AddIconText` 0x192140 item is an icon (21 px; 72 px for icons 2 and 3), the word, and a 21 px spacer;
`HintBar_AddItem` 0x192030 type 0 adds a bare icon. `HintBar_Render` centres the items in the 640 px bar and shrinks
the spacers to 10 px when they do not fit. fitcheck adds up the bars built by 0x1A7230 (level up), 0x1B2878 (name
entry), 0x1921A8, 0x1B7748 (army), 0x1C3CB8 (status), 0x1D37A8 (proposals) and 0x19E2D0 (decisions).

## Words

- UI words come from `UIWORD.TXT` by `WordID` (`GetUiWord` 0x1D0700, table at UI manager 0x3F4CC0 +0x470); message
  boxes from `MSGBOX.MSB` by `MessageID`. PO references give the file line: WordID = line - 1.
- Every text field is read by the game's tokenizer (0x10AE28), which ends a token at an ASCII space or tab. Only
  dialogue lines and the WPF contents take the rest of the line; everywhere else the builder writes spaces as U+00A0.
