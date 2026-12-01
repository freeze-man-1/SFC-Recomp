# Task: name the unnamed functions of a PS2 game

You are helping reverse-engineer **Spectral Force Chronicle** (PlayStation 2, Japan, SLPM-65967,
Idea Factory, 2005). The game's main program is a MIPS R5900 ELF. It is being statically recompiled
to run natively on PC, and every function needs a descriptive name. About 1,600 functions already
have names. This folder holds everything you need to name the rest. You do **not** need the game,
Ghidra, or any tools beyond reading files and writing CSV.

## What is in this folder

- `chunks/chunk_NNN.md` — the unnamed functions, about 150 per file. For each function:
  - a header line: address, `area` (which part of the program it belongs to), `tier` (how it is
    recompiled; `fragment` = a piece split out of a larger function, lowest priority), size in bytes
  - `callers:` and `callees:` — every function that calls it / that it calls. Already-known
    functions appear by name, unknown ones as `FUN_xxxxxxxx`.
  - `strings:` — text the function references (file names, format strings, Japanese UI text)
  - Ghidra's decompiled C. Known function names have already been substituted into the code.
- `chunks/INDEX.md` — list of chunks. They are ordered with game code first, then middleware
  (file layer, audio, movie, RenderWare, Sony SDK, C/C++ library), and fragments last.
- `context/known_labels.csv` — every function already named, with category, confidence and
  the evidence used. **Read this first**: it shows the naming style and gives you the
  vocabulary of the program (struct offsets, file names, subsystems).
- `context/function-census.csv` — all ~9,000 functions with area and a one-line shape summary.
- `context/battle-ram.md`, `battle-formulas.md`, `text-layout.md`, `save-states.md` — notes on
  memory layouts and systems already worked out (unit records, battle state, text boxes).

## How to work

1. Read `context/known_labels.csv` and the context docs once.
2. Work through the chunks in order. For each function, decide a name from what the code does,
   what it calls, who calls it, and the strings it uses.
3. **Work bottom-up within a chunk and across chunks.** Once you name a function, use that name
   when you read its callers: a caller of `LoadSkillIcons` and `LoadItemIcons` is probably
   `LoadBattleUiTextures`. Keep a running list of your own new names and apply it as you go.
4. Libraries are well known — recognise them by their code:
   - **RenderWare Graphics 3.x** (Criterion): use the real API names (`RwFrameCreate`,
     `RpClumpForAllAtomics`, `RwTextureRead`, `_rwStreamReadChunkHeader`, …).
   - **Sony PS2 SDK** (libkernel, libgraph, libdma, libvu0, libpad, libmc, libcdvd, sif/iop RPC):
     use the SDK names (`sceGsSyncV`, `sceDmaSend`, `scePadRead`, `sceMcGetInfo`, `sceCdRead`, …).
   - **C/C++ runtime** (newlib-style libc, libstdc++ / libio from GCC 2.95/3.x era): standard names
     (`memcpy`, `vsprintf`, `_IO_file_xsputn`, `__builtin_new`, …).
   - The two "unidentified library" areas have not been identified yet. If you recognise one
     (for example a compression, physics, math or font library), say which in your notes file.
5. For game code, use PascalCase verb-first names in the style of the existing labels:
   `CalcKillExp`, `FindRosterEntry`, `LoadUiBgImage`, `DecisionScreen_Render`. Prefix by subsystem
   when it helps (`Battle…`, `Tower…`, `Shop…`, `Menu…`, `Evt…`). Names must be unique and be valid
   C identifiers. Do not reuse a name from `known_labels.csv`.
6. **Do not guess wildly.** If you cannot tell what a function does, skip it. A missing name is
   better than a wrong one. Tiny wrappers and getters are fine to name from their one call or field
   (`GetUnitAttackType` returns one field). Use `Confidence`:
   - `confirmed` — the code clearly shows it (a string, a known API, an unambiguous formula)
   - `likely` — strong evidence from callers/callees/fields but not certain
   - `guess` — plausible; use sparingly

## What to produce

For each chunk you finish, write `results/chunk_NNN.csv` (same number as the chunk) with
**exactly this header** and one row per function you named:

```
Address,Label,Category,Confidence,Evidence
0x0013a2c0,CalcUnitMoveCost,battle,likely,"called from BattleMoveUnit; sums terrain cost from map+0x40 table"
```

- `Address`: the hex address from the chunk heading, e.g. `0x0013a2c0`.
- `Label`: the new name.
- `Category`: reuse an existing category where it fits (libc, c++, file, renderware, data, ui,
  movie, engine, audio, kernel, battle, battle-ai, memcard, effects, font, input, sdk, title, math,
  graphics, event). Add a new short lower-case category only when none fits.
- `Confidence`: `confirmed`, `likely` or `guess`.
- `Evidence`: one short sentence on why: the string, API, caller or field that gave it away.
  Quote with double quotes if it contains a comma; double any quote inside.

Also keep `results/NOTES.md`: identified libraries, struct layouts you worked out (offset →
meaning), and anything that would help name the rest. Commit `results/` as you go so nothing is
lost if the session ends.

Start with `chunks/chunk_001.md`. Do as many chunks as you can; game-code chunks are the most
valuable. When you stop, say which chunks are done.
