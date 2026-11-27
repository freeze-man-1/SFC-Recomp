# Removing the GS emulation: plan

## What "GS emulation" is today

The game draws by writing GS registers (GIF packets from the VU1 programs, PATH2 and PATH3). That interface stays:
it is how RenderWare talks to the GPU. What gets emulated behind it is the GS's 4 MB of local memory.

In authoritative mode (`gs_gpu_backend.cpp`), GL draws the primitives. A byte-accurate copy of GS local memory is
still the authority for everything else:

- Texture uploads (PATH3/PATH2 IMAGE transfers) are written into local memory in the PS2's swizzled layouts. Textures
  are then decoded back out of it.
- CLUT loads read local memory.
- GL-rendered tiles are written back into local memory ("writebacks") before anything reads or partly overwrites them.
  Tiles changed in local memory are re-read into GL before GL draws over them ("refreshes").
- The GPU thread spends its time here: `ensureFresh`, `hashPages`, dirty-tile tracking and swizzled writes are its
  largest costs after recording draws.

Removing the emulation means local memory stops being the authority. Textures come straight from the transfer data,
render targets live only in GL, and the few places where the game reuses memory in another format are modelled
explicitly.

## How this game uses GS memory (battle, 26 Nov 2026 run)

| Address (block) | As | Notes |
|---|---|---|
| 0 | 32-bit colour, 1024 wide (bw 16) | Also drawn as 16-bit (bw 10) and as 32-bit (bw 10): the same memory in three layouts. |
| 2240 (fbp 70) | 16-bit colour (CT16S), 640×448 | The displayed buffer: the game renders in 16-bit. |
| 4480 | 24-bit depth (Z24) | The same block is later sampled as a 32-bit texture. |
| 14336 | 32-bit colour, bw 8 | An off-screen target (effects). |

- **Render targets sampled as textures:** about 560,000 draws in a 100 s run read a GL render target directly.
- **Texture uploads:** about 5,400 per second. Most are small 16-bit (psm 0xA) textures re-sent every frame, the usual
  RenderWare texture streaming. 8-bit indexed textures (psm 0x13) use CLUTs.
- **Writebacks:** 4.1 M pixels in a 100 s run. Their causes are transfers over rendered tiles, a texture decode of the
  depth buffer, CLUT loads, display latches and two host syncs.
- **Readbacks to the EE:** none seen in battle (`hostReadback=0`).

Still needed: the same catalogue for the title, logos and movies, map, menus, party screen and save/load.

## Stages

0. **Deterministic GS replay.** Record the exact stream of GS front-end calls for a stretch of play (GIF packets,
   register writes, presents) into a file. A small tool replays it through any backend and saves the frames. That lets
   any later stage be compared pixel for pixel with today's renderer on the same input, which the live game, with its
   timing-dependent runs, cannot do. Record one clip each for the title, a cutscene, the map, a battle with spells, the
   party screen and the save screen.
1. **Catalogue.** Run the clips with tracing that lists every overlap between transfers, textures, CLUTs and render
   targets by address and format. The result is a contract doc (`docs/native-gs-contract.md`), like the audio and file
   system ones: which aliasing this game really relies on.
2. **Textures from transfer data.** Decode IMAGE transfers straight from the packet into the texture cache, keyed by
   address, format and size. Local memory is no longer read to make a texture. Transfers stay written to local memory
   only where the catalogue shows something reads them back another way.
3. **Render targets in GL only.** Replace writebacks and refreshes with GPU-side conversions for the overlaps found in
   step 1: 32-bit ↔ 16-bit views of block 0, depth sampled as colour, CLUTs from rendered areas. Any overlap not covered
   falls back to the current path and is logged.
4. **Drop local memory from the GPU path.** The CPU renderer (`PS2X_GS=cpu`) stays as the reference and keeps its own
   local memory; the GPU renderer no longer needs one.

### Stage 0 in use (done 26 Nov 2026)

The recorder sits between the GS front end and its raster backend (`gs_stream.h`): the calls the later stages
change. Record by running the game with:

    PS2X_GS_RECORD=battle.clip.zst PS2X_GS_RECORD_START=3500 PS2X_GS_RECORD_FRAMES=600

`START` is the number of displayed frames to skip. A clip starts with a full copy of GS memory, taken after
everything queued is flushed, and then holds every call. A `.zst` path is compressed through the `zstd` command.
Battle costs about 8.5 MB per frame before compression (39,000 triangles and 3.6 MB of texture uploads) and about
2 MB after.

Replay and compare:

    ps2x_gs_replay battle.clip.zst --backend gpu --out before/ --png-every 60
    ps2x_gs_replay battle.clip.zst --backend gpu --out after/  --png-every 60
    ps2x_gs_replay compare before/ after/

The tool runs the GPU renderer in a hidden window. Exact-present mode makes it deterministic: replaying an 819-frame
battle clip three times gave identical frames, at about 19 s per replay. Without that mode, a slow snapshot or a
write-back handled late changed 2 or 3 frames per run. `--backend cpu` replays through the CPU renderer, which is far
slower (about 2 s per frame).

Each stage is checked by replaying all clips through the old and new paths. The bar: identical frames, or every
difference explained and accepted. A play-through on the real game follows each stage.

### Stage 1: what the catalogue found (26 Nov 2026)

`ps2x_gs_replay <clip> --backend catalogue --out <dir>` follows a clip without drawing. It records which call last
wrote each 256-byte block, and checks every read (texture, CLUT, display, draw target, readback) against that.
Results for the three clips: battle (600 frames), fight (1800) and boot (4000: logos, title, menus, map, into battle).

- **Textures:** almost all come straight from uploads. The usual case is an 8-bit indexed texture uploaded as 32-bit
  at half width (the RenderWare trick). CLUTs are 16-bit uploads.
- **Render targets:** 16-bit colour at blocks 0 and 2240 (double buffer), 16-bit depth at 4480. Battle and fight
  never sample a render target as a texture.
- **Boot only:**
  - The title screen draws into a 32-bit off-screen target at block 14336 and later samples it.
  - The RenderWare logo samples a 32-bit texture at block 4480 that lies inside the 32-bit view of block 0.
  - Block 0 is drawn as 32-bit 1024 wide, 32-bit 640 wide and 16-bit. The display switches between those views.
  - Depth is used at widths 8 and 10.
- **Readbacks to the EE:** none.

### Stage 2–3 in the GPU renderer (26 Nov 2026)

Local memory now only receives uploads, clears and pokes. GL pixels go back to it only as counted fallbacks
(`[gs:gpu:native]` with `PS2X_GS_STATS=1`):

- An upload reaches every render target it lands in. Where the target has the upload's layout (at a page offset, or
  block by block for an unaligned or wrapping address), only that rectangle is copied in. Otherwise the target's tiles
  there are re-read; if GL had drawn in them, they are written back first so their other pixels survive.
  An upload onto tiles GL never drew only marks them to re-read memory when next used: copying every small upload
  straight into GL as its own texture update doubled the boot clip's replay time (126 s against 62 s).
- A texture lying in a colour render target GL drew is sampled from it, at its offset there.
- A texture, CLUT or readback over GL-drawn memory that no render target serves directly writes those tiles back
  first.
- When one view of memory draws, the other views over those pages re-read them when next used. The re-read writes the
  drawing view's tiles back first. Boot needs this for the logo and the 16/32-bit display switches.
- A displayed frame that comes from local memory writes the displayed GL tiles back at the latch.

Removed: shadow mode (`PS2X_GS=gpu-shadow`), its CPU-vs-GPU diff (`PS2X_GS_DIFF`), and the old "write back before
every upload" rules.

**Replays against the old renderer:**

| Clip | Frames | Differ | Why |
|---|---|---|---|
| battle | 600 | 0 | |
| fight | 1800 | 6 | A tile the old renderer needlessly round-tripped through 16-bit memory (colours rounded, at most 4 levels; and 3 stray pixels of 1-bit alpha). |
| boot | 4000 | 31 | 27 frames: the same 16-bit rounding of one tile (at most 7 levels). 4 frames (3278–3280, 3309): the new renderer is closer to the CPU renderer than the old one. |

The CPU renderer (`--backend cpu`) settled every case. Battle replays about as fast as before: it never needed
write-backs. The gain is in scenes that did need them.

### Stage 4: the GPU renderer without the CPU rasterizer (26 Nov 2026)

GS local memory is now its own class, `GSLocalMemory` (`gs_local_memory.h`). It handles image transfers, CLUT loads,
clears, texture decoding, readbacks and building a displayed frame from memory. The GPU renderer keeps one as its
texture store and no longer contains the CPU rasterizer. `GSCpuBackend` is that rasterizer drawing into a
`GSLocalMemory`, and stays as the reference (`PS2X_GS=cpu`).

The memory image itself has to stay. This game uploads 8-bit indexed textures as 32-bit images at half width, and only
the GS's own memory layout turns one into the other. A decoder that skipped the memory image would have to emulate
that layout anyway.

Checked: GPU replays give the same frames as before the split (boot and battle identical; fight differs only in two
frames that vary between identical runs). A CPU replay of 650 boot frames is identical, and a live run from title to
battle looks right.

### Battle speed (26 Nov 2026)

A live battle holds full speed: vertical blanks are paced to 60 Hz, nothing stalls, and the game and GS threads are
each idle about a quarter of the time. The work left is CPU use, not frame rate.

- Every present built the shown picture from GS memory (a 4 MB copy and a full-frame conversion), and GL then
  replaced it. The GPU renderer now works out only the frame's size and buffers (`GSLocalMemory::PresentGeometry`)
  and builds pixels from memory only when memory is what shows.
- Each triangle re-checked its tiles for staleness and re-marked them as drawn. Each surface now remembers the
  last tile box it checked and skips the work while no tile has changed state since.

Battle CPU use, 30 s of play: 209% → 169% of a core (game and GS threads unchanged; the host-side threads lost the
picture building). Replays give the same frames. Boot frame 3309 varies between identical runs, like fight 832 and 1390
and battle 4.

On this machine (`powersave` governor), replay wall time is not a measure of work: with less CPU load the cores stay
at 1 GHz, so the battle replay took 22 s instead of 13 s until a busy loop on a spare core held the clock up. Time
replays that way: at 3.6 GHz the battle replay is 14.6 s against 15.4 s before, with 13.8 s of CPU against 17.3 s.

## Expected result

- The GPU thread loses its largest costs: tile tracking, hashing, swizzled writes and writebacks.
- The game thread loses the copy of each transfer into local memory.
- The renderer becomes a plain texture-and-render-target model, so higher internal resolution becomes possible later.
  That is hard today because every tile has to round-trip through 4 MB of PS2 memory.
- **Risk:** effects that depend on exact memory aliasing (16-bit/32-bit views, depth as texture). Stage 1 exists to
  find them before anything changes, and stage 0 makes any regression visible.
