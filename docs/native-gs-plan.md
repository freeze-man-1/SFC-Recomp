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

## Expected result

- The GPU thread loses its largest costs: tile tracking, hashing, swizzled writes and writebacks.
- The game thread loses the copy of each transfer into local memory.
- The renderer becomes a plain texture-and-render-target model, so higher internal resolution becomes possible later.
  That is hard today because every tile has to round-trip through 4 MB of PS2 memory.
- **Risk:** effects that depend on exact memory aliasing (16-bit/32-bit views, depth as texture). Stage 1 exists to
  find them before anything changes, and stage 0 makes any regression visible.
