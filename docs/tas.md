# Deterministic runs and input movies

A deterministic run depends only on its inputs: the same movie played from power-on gives the same game, frame for
frame, at any speed and picture size. This is the base for tool-assisted play and for automated route search.

```bash
tools/tas.sh record any1     # play; inputs go to tas/any1.mov
tools/tas.sh play any1       # watch it back
tools/tas.sh extend any1     # replay it, then keep recording onto the end
tools/tas.sh check any1      # replay flat out, silent, writing tas/any1.hashes
```

Each run starts with an empty memory card in `tas/<name>.run/` and keeps its F5/F7 slots in `tas/<name>.states/`, so
your own card and `states/` are never touched. `tas/` is ignored by git. The picture is 2x and the text English by
default (`PS2X_GS_SCALE`, `PS2X_LANG`); neither changes the run, so a movie recorded at 2x plays back the same at 1x.

## Re-recording

While recording, F5 saves a state and F7 loads it as usual. Loading an earlier state rewinds the movie with it:
everything recorded after that frame is dropped and recording carries on from there. The log says
`[movie] rewound to vsync N (rerecord K)`. Load only states made during the same recording.

## What makes it deterministic

`PS2X_DETERMINISTIC=1` (set by the script; also implied by `PS2X_MOVIE_PLAY` / `PS2X_MOVIE_RECORD`):

- **Events fire by guest time.** Vertical blanks, alarms and timer interrupts happen at fixed EE cycle counts; the
  host clock only paces them to 59.94 Hz. `PS2X_DET_PACE=0` drops the pacing and runs as fast as the host can, silent.
- **Input is latched once per frame.** At each vertical blank the pad is read once (from the movie, or live from your
  keyboard or controller when recording) and every read in that frame sees the same value. Only port 1 has a pad.
- **Sound follows guest time.** The native sound engine is advanced 800.8 samples per frame on the game's thread, so
  voice states and the movie sound position no longer depend on the audio device.
- **Fixed clock.** The date starts at 2005-06-01 12:00 UTC and advances with the frame count (`PS2X_DET_TIME=<unix
  seconds>` for another start).
- **The game's own random numbers.** `rand()` runs the game's newlib generator in guest RAM (`*(u32*)0x31686C + 0x58`)
  instead of the host's, so save states carry it and the game's `srand` seed counts. This holds in every run, not only
  deterministic ones.

## Movie files

Text: `PS2XMOV 1`, then `<vsync> <buttons> [lx ly rx ry]` lines. `<vsync>` counts vertical blanks from power-on;
`<buttons>` is hex, 1 = held, PS2 bit order: 0 Select, 3 Start, 4 Up, 5 Right, 6 Down, 7 Left, 8 L2, 9 R2, 10 L1,
11 R1, 12 Triangle, 13 Circle, 14 Cross, 15 Square. The stick axes are hex too: `80` is centre, `00` left/up,
`ff` right/down (decimal `128` would read as 0x28, a hard push). A line holds until the next; `#` starts a comment. So
`2861 4000` / `2870 0000` holds Cross for 9 frames. Movies can be written or edited by hand or by a solver.

## Checking

`PS2X_MOVIE_HASHLOG=<file>` writes, per frame, `<vsync> <EE RAM hash> <EE cycle> <scratchpad hash> <IOP RAM hash>`
(`PS2X_MOVIE_HASH_EVERY=n` for every n-th frame). Two runs of one movie must give the same file.
`PS2X_MOVIE_DUMP=<vsync>,...` writes the EE RAM at those frames to `ram_<vsync>.bin` in the working directory, for
finding the first word two runs disagree on.

## Frame-by-frame control

`PS2X_CTL=<path>` stops the game at the first vertical blank and hands it to a tool through two FIFOs, `<path>.in`
(commands) and `<path>.out` (one answer line each): `step N`, `pad B [lx ly rx ry]` (held from the frame about to
run; `pad -` gives the pad back), `peek ADDR N`, `dump FILE`, `save FILE`, `load FILE`, `go`. `tools/tas_ctl.py`
wraps it (`Game(state)`, `step`, `pad`, `i32`, `save`, `load`). One game can then try a press at frame t, look at
RAM a few frames later, load the state back and try t+1, with no reboot: a binary search for the earliest frame a
press works takes seconds.

`PS2X_STATE_SAVE=<file>` with `PS2X_STATE_SAVE_AT=<vsync>` saves a state at that frame of a movie (in a battle a
movie resumed from it gives the same RAM as the unbroken run). `tools/tas_probe.py run … --save F --save-at T` wraps
it. `tools/tas_search.py PLAN.json OUT.mov` uses it to pull each press of a battle plan as early as it still ends the
unit's turn, one turn at a time from saved checkpoints.

## Limits

- A state saved during a story movie does not replay exactly: the host video decoder restarts on load. States
  outside movies (menus, map, battles) are exact.
- Loading a state does not undo memory card writes made after it. Avoid in-game saves inside a stretch you re-record.
- The run is exact for this recompilation only. Its timing is not a real PS2's, so a movie will not sync on hardware
  or another emulator.
