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

### Internal resolution (26 Nov 2026)

`PS2X_GS_SCALE=1|2|3|4` renders at that many pixels per PS2 pixel along each axis (2 = 1280×896). Everything the
renderer records stays in PS2 pixels; only the GL side is scaled: render targets, viewports and scissors, clears,
uploads into render targets (a pass repeats each pixel over its block), write-backs to GS memory (one sample per
block), presents and replay PNGs. Dithering and render-target sampling keep PS2 pixel units. Scale 1 is unchanged.

Live battle on the Intel HD 630 (frames per second from the frame dumps, CPU in % of one core):

| Scale | Picture | Frames/s | GPU clock | CPU |
|---|---|---|---|---|
| 1 | 640×448 | 59 | 470 MHz | 174% |
| 2 | 1280×896 | 47 (59 with early depth, below) | 955 MHz | 166% |
| 3 | 1920×1344 | 20 | 1080 MHz | 119% |
| 4 | 2560×1792 | 7 | 1095 MHz (max 1100) | 82% |

From scale 2 up the GPU is the limit: it runs near its top clock while the game and GS threads wait. CPU clocks and
the `powersave` governor do not matter there. 3D edges get sharper; textures and 2D art are unchanged, since they
are PS2-sized.

### Eyes, early depth and the smoke compositor (27 Nov 2026)

**Eye flicker (also in the original).** Characters' eyes are drawn just in front of the face at nearly the same
depth. The game sends Z through `FTOI4`, so the packed XYZF2 Z has 4 fraction bits; the GS ignores them, the face and
the eyes truncate to the same integer and the depth test lets the face win on some pixels. PCSX2's software renderer
shows the same flicker. The front end now keeps the fraction (`PS2X_GS_ZFRAC=0` restores the GS behaviour), and
depth is written in 1/16 steps.

**Early depth.** Depth is now written from the vertex shader (`gl_Position.z`) instead of `gl_FragDepth`, so the GPU
can reject hidden pixels before shading (`PS2X_GS_VZ=0`: the old path). Live battle at scale 2 went from 47 to 59 fps.

**Smoke.** Killing many enemies at once makes black smoke: about 1,000 sprites of ~270 px per draw, four draws per
frame, up to ~125 layers on every pixel (36 M blended pixels per draw at scale 1). That is more fill than the PS2 itself
can do at 60 fps; the cost is in these draws (84% of the GPU time of those frames, measured with
`PS2X_GS_GPUPROF=<first>-<last>`, which prints GPU time per kind of command over those presents).

The compositor (`composite()` / `kCompositeMain`) draws such a run with a compute shader: the run's sprites are binned
into 16-pixel tiles, and each invocation keeps one GS pixel's colour in registers and applies every layer in order, with
the draw's own texture, alpha-test, blend, dither and 16-bit rules (the draw's fragment shader is split into the part
before the blend and the blend). Above scale 1 the texture is sampled once per GS pixel and the blend runs per output
pixel; once a GS pixel's output pixels agree, a layer that reaches all of them is blended once.

- Used for runs of 32+ bilinear sprites, no depth writes, at least 8 layers deep on average
  (`PS2X_GS_COMPOSITE_DEPTH`, layers x 16). On above scale 1; `PS2X_GS_COMPOSITE=0` off, `=1` also at scale 1.
- Peak smoke draw, GPU time: scale 1, 10 ms as draws, 11 ms composited; scale 2, 37 ms as draws, ~15 ms composited.
  Smoke frames in the fight replay at scale 2: 146 ms to 116 ms (the rest is the replay's own work and other draws).
- Exactness, forced on at scale 1 against off: smoke frames identical. Other differences are single pixels on the
  diagonal of a sprite, where the draw path's two triangles interpolate texture coordinates slightly differently; the
  compositor treats a sprite as one rectangle, as the GS does (fight 27 frames, sortie 3, boot and battle none beyond
  the frames that vary between runs). At scale 2 against off: at most 8 levels, mean 0.1.
- Live battle at scale 2: 59.7 fps, GPU at 650 MHz.

**Recording clips in play.** `PS2X_GS_RECORD=<path> PS2X_GS_RECORD_START=key`: each F9 press records
`PS2X_GS_RECORD_FRAMES` (default 600) frames into `<path>-1`, `<path>-2`, ... The replay's `frames.txt` has two
more columns: wall ms and process CPU ms since the previous present.

## Expected result

- The GPU thread loses its largest costs: tile tracking, hashing, swizzled writes and writebacks.
- The game thread loses the copy of each transfer into local memory.
- The renderer becomes a plain texture-and-render-target model, so higher internal resolution becomes possible later.
  That is hard today because every tile has to round-trip through 4 MB of PS2 memory.
- **Risk:** effects that depend on exact memory aliasing (16-bit/32-bit views, depth as texture). Stage 1 exists to
  find them before anything changes, and stage 0 makes any regression visible.
