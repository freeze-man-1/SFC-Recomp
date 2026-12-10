# Web build: plan for a faster renderer

Status: plan, 2026-12-06. Context: [web.md](web.md), section "Speed". Movies and 2D screens run at full speed in the
browser. 3D scenes do not: the title screen runs at ~5.5 of 60 guest frames per second, and the game thread is 100%
busy in the CPU rasterizer (`GSCpuBackend`: `WritePixel`, `SampleTexture`, `DrawTriangle`). Two tracks, in this
order:

- **A. Multi-threaded CPU rasterizer**: about 2–3x on 4 cores, exact, and useful natively too (`PS2X_GS=cpu`, and
  hosts without GLES3). Cheaper and less risky, but not enough for full speed in 3D.
- **B. The GPU renderer (`GSGpuBackend`) on WebGL2**: the real fix for 3D. The backend is already written for
  "OpenGL ES 3.0 / WebGL2"; what is missing is a GL context it can use in a browser and a way to show its picture.

Both keep the CPU rasterizer as the fallback, and B falls back to A when WebGL2 setup fails.

## A. Multi-threaded CPU rasterizer (about 1 week)

The rasterizer draws one primitive at a time on the game thread. Within a primitive every pixel is written once and
does not depend on another pixel of that primitive, so pixels can be split between threads without changing the
result, as long as primitives stay in order.

**A1. Hoist per-primitive work out of `WritePixel` (1–2 days, single thread).** Every pixel recomputes the frame and
Z base, the alpha-test class, the blend selectors, `bitsPerPixel`, the RMW decision and the scissor test. Work these
out once per primitive into a small struct; the per-pixel code becomes a switch on a precomputed mode. The 16-bit
target and Z paths (`WriteCT16S`/`WriteZ16S`, the title screen's formats) get direct address math per row instead of
a full swizzle per pixel. Also: incremental edge functions in `DrawTriangle` (adds per step instead of three
multiplies per weight per pixel), and an early skip of row runs outside the triangle. Expect 1.5–2x. Check against
the current code by hashing frames (`ps2_movie.h` hash log) over a recorded run. They must match bit for bit.

**A2. Bands across threads (2–3 days).**
- `GSCpuBackend::Submit` queues primitives instead of drawing them.
- A pool of N workers (N = hardware threads − 2, at least 1; `PS2X_GS_THREADS` overrides) each draws every queued
  primitive clipped to its own band of rows. Order within a band is the submit order, so each pixel sees the same
  sequence of writes as now.
- The queue drains (all bands finish) before anything else touches local memory: uploads, CLUT loads, transfers,
  `ReadVram`/`WriteVram`, snapshots, save states, `Present`, `Flush`, `Sync`, `TextureFlush`.
- Feedback guard: a primitive whose texture (or CLUT source) pages overlap the frame or Z pages written by queued
  primitives drains the queue first, then draws on one thread. That keeps render-to-texture exact.
- Per-thread state: the texture page cache (`GSMem::TexturePageCache`) and the decoded texel region move into a
  per-worker struct (today they are members, and the texel path mutates the page cache).
- Targets of 8 or 4 bits per pixel (two pixels per byte) stay single-threaded; 16- and 32-bit targets write
  separate bytes per pixel.
- Small primitives: the binning is cheap, so no threshold per primitive. The wake-up is once per drain, not per
  primitive.

Expected: 2–3x on top of A1 on this 4-core machine (the browser's main thread, the host thread and audio also need
CPU). Title screen: maybe 15–25 frames per second, still short of 60. Natively, the CPU path gets the same gain.

**A3. Tests.** Frame hashes identical to single-threaded over the boot, the title, a world-map run and a battle
(`tools/web/headless_test.py` on the web, the TAS tools natively). Also `PS2X_GS_THREADS=1` must give the old timing
path.

## B. GPU renderer on WebGL2 (2–3 weeks)

How the backend works today: the game thread records GS commands (`GsCommandThread`). A GS thread replays them in
GL on a **shared, surfaceless worker context** (`host::gpuWorkerMakeCurrent()`) and copies each displayed frame into
a present slot with a fence. The host thread draws that slot texture in its own context (`host::presentTexture`,
called from `ps2_runtime.cpp`). In the browser this fails at the first step: WebGL has no shared contexts, so
`gpuAvailable()` is false and the runtime uses the CPU rasterizer.

The browser design: the GS thread owns its own WebGL2 context on an `OffscreenCanvas`. It renders there directly
(no proxying to the main thread), and it hands finished frames to the page as `ImageBitmap`s.

**B1. Spike (1–2 days): the parts Emscripten 3.1.69 has to allow.** Each part has an exit criterion.
1. A context owned by a `std::thread`: on that thread, put `new OffscreenCanvas(w, h)` into
   `GL.offscreenCanvases["gs"]` (an `EM_ASM` on that thread), then call `emscripten_webgl_create_context("gs")` with
   `proxyContextToMainThread = DISALLOW` and make it current. Link with `-sOFFSCREENCANVAS_SUPPORT=1`. Emscripten
   then marks the context as owned by the thread (`webgl1.c`: `currentThreadOwnsItsWebGLContext`), and `gl*` calls
   run there directly. **Exit:** 10,000 `glDrawArrays` per frame from that thread with no main-thread proxying in a
   profile.
2. Frames out of a thread that never yields: `canvas.transferToImageBitmap()` on the GS thread, then
   `postMessage({cmd: "callHandler", handler: "ps2xFrame", args: [bitmap]}, [bitmap])`. Emscripten's worker handler
   (`library_pthread.js`) calls `Module.ps2xFrame(bitmap)` on the main thread. Committing an OffscreenCanvas from a
   worker that never returns to its event loop does not work, which is why this path is needed. **Exit:** 60
   bitmaps/s reach the main thread while the GS thread loops.
3. Showing them: `Module.ps2xFrame` keeps the latest bitmap. The host's present (which is already proxied to the
   main thread) uploads it with `texImage2D(…, bitmap)` into its blit texture, then draws as now. That keeps the
   ImGui options overlay and the scaling and aspect code. **Exit:** a test pattern rendered on the GS thread shows on
   the page with the overlay on top.

If (1) fails on 3.1.69, try a current emsdk before redesigning. The fallback design runs the whole GPU backend on
the host thread with a proxied context, which is far too slow, so it is not an option.

**B1 result (2026-12-06): all three parts work on Emscripten 3.1.69.** Code: `tools/web/spike/` (`build.sh`, then
`http://127.0.0.1:8642/spike/index.html?draws=N` with `serve.py` running). Headless Chromium with SwiftShader:

| Draws per GS frame | GS frames/s | Bitmaps reaching the page/s | Host presents/s |
| --- | --- | --- | --- |
| 0 | 58–59 | 58–59 | ~60 |
| 100 | 58–59 | 58–60 | ~60 |
| 1,000 | 23–27 | same as GS | ~60 |
| 3,000 | 11–13 | same as GS | ~60 |
| 10,000 | 3–6 | same as GS | ~60 |

- **(1) Owned context: yes.** The canvas name needs the `#` (`"#gs"`), and two link flags are required:
  `-sOFFSCREENCANVAS_SUPPORT=1`, without which the lookup on a pthread never checks `GL.offscreenCanvases`, and
  `-sOFFSCREENCANVASES_TO_PTHREAD=""`, without which `#canvas` would move to the main pthread. The thread reports
  `owned=1`. A profile shows the GL calls on the GS thread and nothing proxied: the browser's main thread is idle
  apart from the host's present.
- **(2) Frames out: yes.** Every frame the GS thread makes reaches `Module.ps2xFrame`, at 58–59/s when drawing is
  light. `callHandler` with a transfer list works from a thread that never yields.
- **(3) Showing them: yes**, through a proxied host context like SDL's, with an overlay drawn on top (screenshot
  checked). One finding for B2: with `OFFSCREENCANVAS_SUPPORT` the host context must use **implicit swap**
  (`explicitSwapControl = false`). Asking for explicit swap made Emscripten move `#canvas` offscreen on the main
  thread and the spike stalled. Implicit swap is right anyway, since the main thread presents when its task ends;
  SDL's attributes need checking for this in B2.
- **The cost is per GL call:** about 10 µs per call on SwiftShader. Of the GS thread's time, 52% is inside
  `uniform4f` and 19% inside `drawArrays`; the rest is the pacing sleep. SwiftShader's GPU process also runs on the CPU
  of this 4-core machine, so this is a worst case. Two things decide B before B2:
  1. the call cost in desktop Chrome with a real GPU (open the spike page with `?draws=3000` and `?draws=10000`);
  2. how many GL calls the real backend makes per frame in the title screen and a battle (`PS2X_GS_STATS=1`, the
     `[gs:gpu:stats]` line, `draws=` per present, natively).
  If the real number is in the low thousands per frame, B is viable as planned. If it is far higher, B3 has to batch
  more: uniform buffers instead of per-draw `glUniform*`, and merging runs.

  **Desktop Chrome with a real GPU** (the user's machine, same spike, 2026-12-06): `?draws=3000` ran at 58.5–60.1 GS
  frames/s (~178k draws/s), and `?draws=10000` at 52.6–59.6 (~590k draws/s, about 1.2 million GL calls/s). Every
  frame reached the page, and the host presented at ~60/s. The pacing sleep caps the spike at 60, so the real
  ceiling is higher still. GL call cost on a real GPU is therefore not a limit: 10,000 draws per frame fit at 60
  frames/s. The native draw count per frame still matters for planning B3, but no longer decides B. **Decision:
  go ahead with B2.**

**B2. Host and runtime plumbing (2–3 days).**
- `host_sdl3.cpp` on `__EMSCRIPTEN__`:
  - `gpuAvailable()` returns true when WebGL2 and OffscreenCanvas exist.
  - `gpuWorkerMakeCurrent()` creates the OffscreenCanvas context on first call (the spike code).
  - `presentTexture()` is replaced by a present from the latest bitmap.
- `GSGpuBackend`: after the present-slot copy, on the web, blit the slot into the OffscreenCanvas's default
  framebuffer (sized to the slot) and post the bitmap. Drop the cross-context fence there (one context).
- `ps2_runtime.cpp`: on the web, `presentation()` means "a bitmap is ready", not "a texture name".
- `index.html`: `?gs=cpu` keeps the CPU path. The default becomes `auto`, which picks the GPU when the spike's
  checks pass.

**B2 result (2026-12-06): done, the GPU renderer is the web default.** What was built:
- `host_sdl3.cpp`: `gpuAvailable()` checks for `OffscreenCanvas.transferToImageBitmap`. `gpuWorkerMakeCurrent()`
  makes a WebGL2 context on a new 640x448 OffscreenCanvas (`GL.offscreenCanvases["ps2xgs"]`, `PROXY_DISALLOW`) on
  the GS command thread. `presentTexture()` uploads the latest bitmap (`Module.ps2xLatestFrame`) into a texture of
  the host's proxied context and blits that.
- `gs_gpu_backend.cpp`: `Replayer::snapshot` also blits the displayed rectangle into the OffscreenCanvas's default
  framebuffer (flipped, scissor and color mask saved and restored) and posts `transferToImageBitmap()` to the page
  (`callHandler` `ps2xFrame`; the page keeps only the newest and closes the rest). The cross-context `glWaitSync`
  and the frame readbacks are off on the web. Vertex uploads use `glBufferSubData` (Emscripten's
  `glMapBufferRange` refuses `MAP_UNSYNCHRONIZED` and logs each call; the B3 item below is therefore done).
- `ps2_runtime.cpp` needed no change: `presentation()` still hands the host a target, and the host ignores the
  texture name on the web.
- Build: `-sOFFSCREENCANVAS_SUPPORT=1` in `build_web.sh`, and `-sOFFSCREENCANVASES_TO_PTHREAD=""` in
  `ps2xRuntime/CMakeLists.txt`, since CMake's `separate_arguments` drops the quotes from a flags string. SDL is
  patched to ask for the offscreen back buffer, which Emscripten no longer forces with `OFFSCREENCANVAS_SUPPORT`.
- `index.html`: `?gs=cpu` picks the CPU rasterizer; the default is `gpu`. The options menu says which is running.

Measured in headless Chromium with SwiftShader (worst case, the "GPU" is the same 4-core CPU): movies and 2D at 60
vblank/s, the 3D title screen at **24–34 vblank/s (CPU rasterizer: ~5.5)**, picture correct (screenshots of the
opening movies and the title). No GL errors or aborts in the log. `?gs=cpu` still runs. Not measured yet: desktop
Chrome with a real GPU, the world map and a battle.

**After B2, in desktop Chrome (2026-12-06):**
- **Log box stalls.** With `?PS2X_PERF_LOG=1` the 3D title showed 100% game speed but only ~45 pictures/s, with
  one present a second taking 240–430 ms, growing as the log filled. The page rebuilt the whole log box (up to
  1800 lines) for every printed line, and the stats block prints ~40 lines a second, which kept the page's main
  thread busy for that long. The box now redraws at most 4 times a second.
- **New Game intro (3D, real time), after that fix.** The title holds 55–60 fps, but the intro ran at 55–80% speed
  with both threads saturated (`eeIdle=0%`, `gsIdle=0%`, `gsFull` 200–370 ms/s): about 47k triangles and 210
  draws a frame. A headless profile of the GS thread found two synchronous WebGL queries per frame:
  - `glIsEnabled`/`glGetBooleanv` in `postFrameToPage` (~20% of the GS thread). They only saved state that every
    replayed command sets again, so they are gone.
  - With the frame-rate counter on, ImGui's GL backend saves and restores GL state through about twenty proxied
    `glGetIntegerv`/`glIsProgram` calls to the page's main thread every frame, plus a commit blit. On the web
    the counter is now page text (`#fps`, posted from `ps2x::options::update`), and ImGui runs only while the
    F10 menu or the debug panel is open.
  Still open: `glBufferData` was a third of the GS thread under SwiftShader; whether it costs as much on a real
  GPU needs the next Chrome log.
- **First battle after those fixes: ~45 fps (77–90% speed).** Now the game thread is the limit (`eeIdle=0%`,
  `gsFull=0`, GS thread 20–28% idle). Next lever: link with `wasm-opt -O2` (`PS2X_WEB_LINK_OPT=2`, 34 min,
  84 → 76 MB `.wasm`); in Chrome the battle went from ~45 to ~48 fps (77–80% speed), still `eeIdle=0%`.
- **Battle profile, headless Chromium on this machine's GPU** (`--use-angle=vulkan --enable-features=Vulkan
  --enable-gpu --ignore-gpu-blocklist`; SwiftShader makes the GS thread the limit and the game thread then only
  waits). Battle starts ~21 s after boot with `PS2X_AUTOPRESS=start@14,start@20` (a third Start pauses it).
  Clock reads are calls into JavaScript on the web (`performance.now()` behind `clock_gettime`); native reads are
  nearly free, so three web-only costs showed up:
  - `EeScheduler::processDueDeadlines` read the clock on every call, before checking whether any deadline was due
    by cycle count. It runs after almost every guest call: a third of the game thread's busy time. Now the clock is
    read only once a deadline is due.
  - Emscripten emulates `_mm_cvttps_epi32`/`_mm_cvtps_epi32` with four `lrint()` calls each (and gets NaN and
    large positive values wrong: 0 / 0x7FFFFFFF instead of 0x80000000). The VU1 programs' FTOI uses it per vertex.
    `tools/web/ps2_web_compat.h` replaces both with wasm SIMD (saturating truncation plus a select), x86 results bit
    for bit (checked on edge values incl. ±2^31, ±inf, NaN, halves).
  - GS thread: the stats-only timers (decode, refresh, CLUT, transfer, upload, lock wait) read the clock even with
    stats off, and `serviceProducer`'s 4 ms flush timer read it on every transfer/upload/CLUT load. Now `statNs()`
    (clock only with `PS2X_GS_STATS`) and a timer check on every 8th call. Measure speed without
    `PS2X_GS_STATS=1`: it turns all those timers back on.
  Remaining on the game thread: the VU1 program `plainPersp` (~20% of its real work), VIF unpack, GIF parsing,
  `vertexKick` and the per-primitive queue `put`. On the GS thread: `record()` per-primitive bookkeeping
  (`memcmp` of the whole draw state against the last command, `textureExtent`, `ensureFresh`, dirty-tile bitsets
  ~1/3), `bufferData` 12%, `texSubImage2D` 9% (two 256x256 8-bit textures re-decoded ~40 times/s as
  `stale-transfer`).
- **PC lockup in battle when turning the camera (first Chrome run with the fixes above).** The decoded-texture cache
  was limited to 2048 entries, not bytes. Paletted textures are keyed by the content hash of the whole CLUT, so each
  palette state the game happens to have loaded makes a new entry, and the draw order (camera) changes those states;
  big textures (1024x1024 = 4 MB) made it possible to reach GBs of GL textures, in the browser's GPU process and,
  on integrated graphics, system RAM. Now also a byte budget (`kTextureBudgetBytes`, 256 MB on the web, 1 GB native;
  LRU eviction down to 3/4), and deleted GL textures go to a per-size pool (64 MB) for reuse. `PS2X_GS_STATS=1`
  prints `[gs:gpu:tex] cached=N (X MB of 256 MB)`. Headless battle: the cache reaches ~1500 entries / 250 MB within
  6 s of the battle and stays under the budget; wasm heap stays at 1 GB; Chromium's GPU process still grows
  ~1 MB/s (163 -> 313 MB in two minutes), cause not found.
  The battle itself gets heavier as units close in: 25-40k primitives and 1-20 texture decodes (up to 700k texels)
  per frame; most decodes are `stale-transfer` (the game streams texture data into the same local memory each frame).
  Second Chrome run (user log, `PS2X_GS_STATS=1`): no lockup, the cache peaked at 249 MB and evicted back to ~200
  MB. Late in the battle speed fell to 35-65% with both threads busy (`eeIdle=0%`, `gsIdle` under 10%, `gsFull`
  15-25%): ~1.1M primitives/s, `record` about half of the GS thread (~0.5 us per primitive). Decodes, uploads,
  CLUT loads and write-backs were small (CLUT read-backs: 2 in 20 s).
- **Per-primitive work in `record()`.** A headless profile of the heavy 3D scene ~40 s after the battle autopress
  (castle dialogue scene, 14 fps headless) had three per-triangle costs on the GS thread: comparing the whole
  `DrawState` (~290 bytes) with the last draw to merge it (memcmp 6%), `textureExtent()` (5%), and scanning a
  surface's 1024 stale-tile bits in `ensureFresh()` (bitset any 4.5%). Now: `fastCmdIndex` records that the last
  draw command was built from `fastDs`, so the fast path skips the compare (only while this primitive's `ds` is
  that same `fastDs`: a first version also skipped it after a rebuilt state had just replaced `fastDs`, merged
  primitives into the previous draw's state and broke the title screen and 3D); the extent is only computed when the
  fast texture is not decoded in full (needW/needH never exceed the texture size); `ensureFresh()` checks its
  cached fresh box before the stale bits. All three are gone from the profile and the game thread's ring wait
  dropped from 37% to 27% of its time. Still left on the GS thread: `bufferData` 8-10% (32-byte vertices, ~100
  MB/s), `texSubImage2D` and texture decode (`ReadTextureRow`, `WriteRowCT32`) ~20%, and `readPixels` (headless
  up to 17%, from CLUT/texture write-backs that wait for the GPU). The game thread is ~70% busy on its own
  (`plainPersp` 12%, `skinPersp` 4%), so the GS thread alone cannot bring this scene to 60.
- **Streamed textures (castle scene, the one with fog).** The game cycles several textures through the same local
  memory every frame: ~21 decodes and 0.8M texels per frame, nearly all `stale-transfer`, each a decode plus a
  `texSubImage2D`. A `TexEntry` now keeps up to 6 earlier contents (`variants`, each its own GL texture, found by
  the page hash the stale check already computes): a content that comes back is swapped in instead of decoded.
  Headless castle: ~4.4 decodes and 0.18M texels per frame. The variants count in the texture byte budget and go
  with their entry on eviction. `[gs:gpu:auth]` prints `variantHits`.
- **Textures up to 512x512 are decoded whole** on their first use (`textureFor`): partial decodes followed by "grow"
  decodes, each with its upload, were most of the remaining decodes. Over 4 minutes of the castle scene: 39k
  decodes instead of 54k. What is left is mostly PSMT8 `miss`: the cache stays at its 256 MB budget (~1000
  entries) because paletted textures are decoded once per palette (`clutGen` in the key), so it evicts and
  decodes again. The real fix is the palette lookup in the shader (index texture once per address, CLUT as its
  own small texture).
- **Palette lookup in the shader** (shared with the desktop builds; `PS2X_GS_PALETTE=0` turns it off, and it needs
  the shader variants). An indexed texture without mipmaps (T8, T4, T8H, T4HL, T4HH) is decoded once as a GL_R8
  texture of raw indexes (`GSLocalMemory::DecodeTextureIndices`, key without `clutGen`, `TexEntry::indexes`). Its
  colours are a 256x1 RGBA texture (`GSLocalMemory::BuildPalette`, CLUT and TEXA applied) cached by CLUT content
  hash, CPSM/CSM/CSA, 4 vs 8 bit and TEXA (`paletteFor`, at most 1024, least recently used half evicted).
  `DrawState::clutId` names it; the replayer binds it on texture unit 2 and builds a `PALETTE` variant whose
  `fetchTexel` looks the colour up (GL filtering is off for these draws; the shader's bilinear filters after the
  lookup, as the GS does). Headless, 200 s from boot into the castle: 24 palettes for 10k index decodes; decodes
  32.7k instead of 54.5k; index textures take ~17 MB of the cache. What still fills the 256 MB budget is streamed
  content: ~1700-3200 variants (~140 MB) and 32-bit colour textures (a 1024x1024 CT32 at tbp 4480 alone is 4 MB a
  copy). Speed headless is still 25-60%: the GS thread now waits mostly in WebGL calls that go to the GPU process
  (`bufferData` 20-30%, at times `readPixels` ~58% from display/refresh/transfer write-backs), and the game thread
  waits on the GS ring.
- **Headless Chromium misleads about speed.** Headless can only run WebGL on ANGLE-on-Vulkan here, and there the
  GPU process's main thread sat at ~95% of a core, nearly all of it kernel time (`CommandBufferService:PutChanged`
  ~810 ms/s in a trace), while the GPU itself was ~60% busy at its lowest clock. Neither UNORM vertex formats, a ring
  vertex buffer with `bufferSubData`, nor a 40 MB texture cache changed that. The same build in a windowed Chromium
  (Wayland, default backend, `HEADFUL=1` in the scratch profiling script) runs the castle at 89-102% speed and 60
  shown frames/s, with the GPU process at ~24% of a core. Judge speed in a real browser window; headless is still
  fine for pictures, decode counts and the wasm threads' own profiles.
- **Battle (first battle, windowed Chromium): the game thread is the limit.** With a native state loaded (F7), the
  view at load runs at 60 with the game thread ~11% idle; the GS thread is ~50% idle. The game thread's own work:
  `skinPersp` ~20%, `plainPersp` ~8%, `processVIF1Segments` ~5% (VU1 microcode, which on a PS2 runs beside the EE).
  More skinned characters on screen push it past a frame: the user sees ~40 fps facing the enemies. The lifted VU
  code already maps to wasm SIMD (`N()` is two integer min instructions, blends are shuffles). Running VU1 programs
  on their own thread, as the hardware does, is the remaining big lever; an -O2 link a smaller one.
  Native states are zstd-compressed and the web build has no zstd: clear flag bit 0 in the 40-byte header and
  store the body decompressed (`zstd -d`), then write it to OPFS `states/slot1.state` for 127.0.0.1:8642.
- **VU1 thread (`PS2X_VU1_THREAD`, on by default; `=0` turns it off; `PS2X_VU1_THREAD_STATS=1` logs it).** VIF1 and
  GIF (PATH3) DMA kicks, the VU1 programs they start and the GS packets those send now run on their own thread
  (`ps2_vu1_thread.cpp`), in kick order, as VU1 runs beside the EE. A kick copies its bytes into a batch and completes
  at once, as before. Writes to the VIF1 FIFO go into the same queue. The game thread waits only before it touches
  what that thread owns: VIF1 registers and FIFO reads, VU1 memory, GS privileged registers, direct GIF/VIF1 calls,
  native GIF chains, HLE GS calls, save states, reset, and a VU1 D/T halt (programs then run on the game thread).
  GIF register writes and VIF1/GIF register reads need no wait: they live in `m_ioRegisters`, which only the game
  thread touches. GIF_STAT's M3P bit comes from a walk of the queued VIF1 data (`walkVif1`: CYCLE, pending DIRECT
  IMAGE data, MSKPATH3); whenever the thread is idle the walk is checked against the real state ("VIF1 walk
  differs" in the log; none seen in title, story and battle runs).
  Measured in a windowed Chromium, first battle (slot 1, F7):
  - Load view: 60 fps with the game thread 40–60% idle (before: 60 fps, ~11% idle). The VU1 thread is ~60% busy.
  - Camera turned toward the enemies (right stick, `L` held 1.2 s): ~32 fps with the thread, ~30 without. Here the
    VU1 thread is the limit, 93% busy: `skinPersp` 46%, `plainPersp` 15%, GS packet parsing ~15%, VIF ~8%. That is
    ~19 ms of VU1 programs per frame. The game thread waits ~60% of the time, mostly at GS privileged-register
    reads (CSR), which wait for the VU1 thread by design. The GS thread is ~67% busy at 32 fps.
  - So 60 fps facing the enemies needs less work per frame, not only more threads: at 60 fps this view would need
    about 0.75 (game) + 1.75 (VU1 + GIF parsing) + 1.25 (GS) cores plus Chromium's GPU process, more than this
    4-core machine has. `--js-flags=--no-liftoff` changed nothing: V8 already optimizes the lifted programs.
  - **Denormals.** WebAssembly has no DAZ/FTZ, and the VU keeps small integers (bone indices, counts) in float
    registers, which read as denormals. Every SIMD op runs on all four lanes, so lanes the dest mask throws away
    still reach the multiplier, and on this Intel CPU each such op takes a microcode assist. `N()` in
    `vu/programs/auto_common.h` now flushes denormal operands to zero on the web, as DAZ does natively: `skinPersp`
    went from 46% to 31% of the VU1 thread, facing the enemies ~31 -> ~35 fps. (`ftoi` now uses wasm's
    saturating truncation instead of Emscripten's scalar `_mm_cvttps_epi32`; no measurable change.)
  - **Native for scale** (dev build, same view, stepped unpaced through `PS2X_CTL`): 62 fps on one thread, with
    `skinPersp` ~1.6 ms per frame; on the web it is ~8.6 ms. `plainPersp` is ~7x slower on the web, VIF and GS
    packet parsing ~3x. At ~35 fps the VU1 thread is ~90% busy (~28 ms per frame) and the GS thread ~90% busy
    (`Recorder::record` 30%, `ensureFresh` 10%, `markGpuDirty` 8%). 60 fps here needs both cut to ~16 ms per frame:
    GIF parsing off the VU1 thread (~25% of it: `writeRegisterPacked`, `vertexKick`, `put`, the run vector), the
    VU programs' extra 2x over the general wasm cost (huge single functions; register pressure is the suspect),
    and the GS thread's recorder. (The ~32–35 fps above were read with the Chrome profiler on, which costs a lot;
    without it the same build ran ~43 fps.)
  - **VU program shape.** A steady-state benchmark (captured VU1 inputs, 2000 runs, after V8 tier-up) puts
    `skinPersp` at 6.5 us per call on the web vs 3.4 natively: 1.9x, not more. Shorter runs measured TurboFan
    compiling the huge function. Splitting it into one function per block, unrolling the register loops and dropping
    the clamps gave no steady-state gain, so the lifted programs stay as they are.
  - **GS recorder, a run at a time.** `GSGpuBackend::SubmitRun` records the first triangle of a run through
    `Recorder::record()`; when that left the fast state (same draw state, texture fully decoded and checked, draw
    command still open), `recordRun()` takes the rest at once: vertices converted in one loop, then growBox,
    `ensureFresh`, the texture-overlap check, `markGpuDirty` and the command merge once over the run's box. Any
    changed condition hands the triangles back to `record()` one by one. The GS thread went from 0% to ~45% idle.
  - **GIF packing without the switch.** `GS::packedTriangleLoop()` decodes PACKED tags of triangles, strips and
    fans made of ST / RGBAQ / UV / XYZF2 / XYZ2 / FOG straight into the triangle run (what `writeRegisterPacked()`
    and `vertexKick()` do for those registers). Other registers, widescreen and debug history take the old loop.
    GIF parsing went from ~20% to ~11% of the VU1 thread.
  - **Fewer GS thread wakes.** `submitTriangles` wakes the GS thread every 512 triangles instead of 128 (each wake
    is a futex call on the web, ~10% of the VU1 thread); the thread sleeps at most 0.5 ms unwoken.
  - Result, facing the enemies, profiler off: **57–62 fps**, game speed 96–103% (was ~43). GS thread ~45% idle;
    the VU1 thread is the limit (~90% busy: `skinPersp` 28%, `plainPersp` 13%). Title, story and first battle
    look as before.
  - Native gets the same three changes (shared code): SDL3 dev build, same view stepped unpaced, 66 fps (main) ->
    80 fps, same frame picture and same guest RAM hash.
  - **Round 2: VU1 thread overhead.** Profile at ~60 fps facing the enemies: `skinPersp` 32%, `plainPersp` 13%,
    `processVIF1Segments` 8% + `unpackPlain` 5% (already SIMD; that is the data volume), `packedTriangleLoop` 8%,
    `GsCommandThread::put` 5% (copying the run into the ring), the run vector's insert 3.5%, futex wakes 3%,
    `resetScheduler` 1.7%. Removing `N()` from `skinPersp` altogether would save only ~15% of it in the benchmark,
    so the lifted programs stay as they are. Changes:
    - **Triangle packets decoded on the GS thread.** `GS::packedTriangleLoop()` hands a PACKED triangle or strip
      loop whole to `GSRasterBackend::SubmitPacked()`; the GPU backend copies it into the ring as is
      (`Type::Packed`, with the draw state and the starting registers and vertex queue) and its thread decodes it
      with the same code (`gs_packed.h`) straight into `SubmitRun`. The VU1 thread replays only the last loops (one
      to set every register, then three vertices) for the registers and the vertex queue later packets read. Fans,
      packets that would change the preferred display source, and backends without the thread (the stream recorder)
      decode on the VU1 thread as before.
    - Triangle runs go into a fixed buffer (`m_run`/`m_runVerts`) instead of `vector::insert`.
    - `VU1Interpreter::resetScheduler()` clears the pipelines and ready tables (~5 KB) only after the interpreter
      ran; lifted programs never touch them, and it ran twice per program call.
    - Native SDL3, same view stepped unpaced: 81 fps (80 before this round; the VU1 thread is not the limit
      natively), same frame picture and guest RAM hash as main.
    - Web, windowed Chromium, same view, profiler off, two runs each, alternating (new build on 127.0.0.1:8644,
      round 1 on 8643): fps 55.2 / 55.3 (round 1: 52.3 / 57.4); game speed 98% / 95.8% (round 1: 100% / 98.9%);
      seconds below 97% speed 22 of 46 in the second run (round 1: 8 of 47). The VU1 thread goes from ~90% to
      ~82% busy, but the GS thread from ~48% to ~34% idle. No gain: on this 4-core machine the game, VU1 and GS
      threads plus Chromium's GPU process already use every core, so moving work from one thread to another does
      not help, and the hand-over adds a copy and a replay. Same picture as round 1, no errors.
    - That was noise: the same round-1 build measured 52.3 and 57.4 fps in two runs. One build, the hand-over
      switched by `?PS2X_GS_PACKED=0/1`, three alternating 75 s runs each: off 55.3 / 56.0 / 56.2 fps, speed
      98.5 / 98.4 / 98.9%, seconds below 97% 20 / 14 / 14; on 55.2 / 55.3 / 57.0 fps, speed 98.9 / 98.9 / 99.6%,
      below 97% 13 / 14 / 8. Equal fps, slightly steadier speed with it, so it stays on (`PS2X_GS_PACKED=0` turns
      it off). Differences under ~3 fps need several alternating runs to see.
  - **GS CSR waits are the frame pacing, not waste.** With `PS2X_VU1_THREAD_STATS=1` the game thread waits
    0.8–1.1 s per 2 s, all at reads of CSR (0x12001000, ~90/s), even natively. The game polls CSR for FIELD, which
    the game thread's own vertical blank sets; the VU1 work it waits for never changed SIGNAL or FINISH (400 of 400
    reads checked). Letting a CSR read wait only for the work queued before the last vertical blank (or the one
    before) changed nothing: the wait moves to an HLE call the game makes each frame. The game's frames are paced
    by the VU1 thread, so it was reverted.
  - **Speed dips (seconds below ~97%).** Per-second CPU of the whole machine during a run: 200–300% of 400, no
    other process in step with the dips, so not contention. In a dip second the game thread's and the GS thread's
    idle both drop (EE 46% -> 24–29%) and one frame takes two vertical blanks (gap 36 ms): a frame's chain ran past
    16.7 ms.
  - **The flip goes into the VU1 queue.** The game's per-frame waits were the display flip: `applyGsDispEnv`
    (sceGsPutDispEnv / sceGsSwapDBuff) and direct DISPFB1 writes (0x12000070), each waiting for all queued drawing.
    Now (`vu1thread::asyncFlip()`, on by default with the thread): display register writes (PMODE..DISPLAY2,
    BGCOLOR), the swap's GS register pairs and its clears are posted to the VU1 thread as calls behind the drawing
    (`vu1thread::post()`, batch item kind 2), and a flip waits only for the flip before it (`postDisplay()`), so the
    game thread is at most one frame ahead. GS CSR reads no longer wait. `PS2X_VU1_FLIP_SYNC=1` restores the waits.
    Native: same guest RAM hash and picture as main (unpaced, the VU1 thread is more than a frame behind anyway, so
    the same 81 fps). Web A/B, three alternating 75 s runs, old waits / new: fps 55.9 / 56.6, 54.7 / 56.5,
    56.4 / 56.5; speed 97.6 / 97.6, 96.1 / 97.7, 99.1 / 99.3%; seconds below 97% 22 / 23, 42 / 22, 14 / 13.
    Game thread waits on the web went from ~100 ms to ~14 ms per 2 s, but it stays ~38% idle in both: in the dips
    its own work (the game's code) runs long, which is what to look at next. Fresh boot, logo and castle story
    scene: as before, no errors.
  - **The queued flip made the picture wobble on the web (fixed).** Reported in play: the battle picture shook
    while the camera turned; `?PS2X_VU1_FLIP_SYNC=1` removed it. The game shows each frame through both display
    circuits blended 50/50 (PMODE 0x8003), circuit 2 one line lower (DISPFB2 DBY=1), against interlace flicker.
    Each frame `sceGsPutDispEnv` sets DISPFB1 and DISPFB2 both to DBY=1, then the game writes DISPFB1 (DBY=0) and
    DISPLAY1 itself. A direct DISPFB1 write counted as a flip of its own, so the game thread waited for the
    `PutDispEnv` it had just posted: the VU1 thread applied it and the registers stayed half done for as long as
    the game thread took to wake up (milliseconds on the web). A present in that gap showed the frame half a line
    lower. Measured with a screencast of a 10 s camera turn (frame-to-frame shift by phase correlation): 46 of 230
    frames moved 1 px down and back with the queued flip, 0 with the old waits. Natively (paced, display
    registers traced at each present) 6 of 260 presents saw DISPFB1 at DBY=1, 0 with the old waits. Fix
    (`ps2_vu1_thread.cpp`): within one vertical blank only the first flip waits; and the VU1 thread holds a
    blank's display writes back (item kind 3, `deferDisplay`) until the group is complete (anything else runs,
    a write of a later blank comes, or the game thread syncs), then applies them together. After: 0 of 272
    natively, 0 shifted frames in three web turns, story scene the same as with the old waits. Same RAM hash
    (4 of 4 runs). Speed during a 75 s camera turn, fix / old waits: 55.5 / 55.6 and 56.4 / 56.9 fps, all ~100%;
    frames shown late 84 / 117 and 50 / 62. The queued flip gains no frame rate here, only fewer late frames.
  - **A state load left a dangling pointer (old bug, found here).** With the flip queued, native runs from slot1
    died about one in four with `free(): chunks in smallbin corrupted` (on the VU1 thread, freeing a posted call).
    With `PS2X_VU1_FLIP_SYNC=1`: 13 of 13 clean, also with glibc's tcache off; `PS2X_VIF_GATHER=1` still crashed.
    ASan's allocator preloaded into the normal binary: no double or bad free. The runtime library rebuilt with
    `-fsanitize=address` (game code left as it is) named it on the first run: `PS2Memory::advanceEeTimers` writes
    GIF_STAT through `g_gifStat`, a pointer kept into `m_ioRegisters`, and `loadMemory()` replaces that map. Every
    state load since `g_gifStat` came in wrote into freed memory; the queued flip only changed who got that memory
    next. `PS2Memory::ioRegistersReplaced()` now drops the pointer after the load. ASan build: 8 of 8 clean.
  - **GIF chains are read in place.** The game thread spent 11% in vector inserts: GIF chains were copied into
    `chainBuf`, then again into the batch, piece by piece. A GIF chain going to the VU1 thread is now kept as a list
    of pieces of guest memory and copied once into the batch (`appendSegments`, one resize), as VIF1 chains already
    were. `PS2X_VIF_GATHER=1` copies as before. Native: same RAM hash and picture, 8 of 8 clean runs. Web, windowed,
    facing the enemies, alternating 75 s runs (a `-O2` link was running niced on the same machine, so all numbers
    are ~4 fps lower than earlier): in place 52.5 / 53.1 / 52.5 / 53.2 fps, seconds below 97% 14 / 8 / 12 / 4;
    copied 51.4 / 52.0 / 51.3 fps, 15 / 8 / 9. About +1 fps. Runs where the camera turn was missed (VU1 thread
    ~60% busy instead of ~83%, 58 fps) were left out.
  - **`-O2` link (`PS2X_WEB_LINK_OPT=2`): no measurable gain.** The wasm is 80 MB instead of 88 MB, but wasm-opt
    takes ~45 min more. Same code, `-O1` on 8644 against `-O2` on 8645, alternating 75 s runs. Default battle view
    (no camera turn, VIF1 216 MB/s): 59.5 / 59.8 / 59.5 fps against 59.5 / 59.0 / 59.6, both at 100% speed. The
    camera turn is a key held for 1.2 s, so how far it turns depends on the frame rate: the `-O2` runs all ended in a
    lighter view (318 MB/s instead of ~380), where they gave 56.5 / 57.4 / 57.5 fps against 57.0 for the one `-O1`
    run there. It stays at `-O1`. A fair test in the heavy view needs a turn of fixed frames, not of fixed time.
- **The game thread no longer spins on a full GS ring.** `GsCommandThread::put` slept 50 us in a loop; Emscripten's
  `nanosleep` busy-waits on the clock (`_emscripten_get_now` 30-50% of the game thread), taking a core from the browser.
  It now waits on `m_doneCv`, which the GS thread signals at every 1 MB it consumes while a producer waits.
- **`PS2X_GS_TEXMB` / `PS2X_GS_TEXN`** set the texture cache budget (MB) and entry limit for experiments.
- **Slow start in new scenes is Chrome compiling the 83 MB wasm.** V8 first runs functions as quickly compiled
  baseline code and re-optimises hot ones in the background, which competes with the game on 4 cores. Windowed
  castle runs from boot (2026-12-07, 150 s each): with the wasm code cache moved aside the first 30 s averaged
  94/100/94% speed with 6 slow seconds; with Chrome's code cache warm 99/100/100% with 1. After that the runs
  match (55.1 vs 55.7 fps average). `--js-flags=--no-wasm-dynamic-tiering` was worse (56 slow seconds, 53.9 fps):
  functions are then compiled fully on first call, which stalls new scenes. Chrome's code cache already works with
  `serve.py`'s `no-cache` + `Last-Modified` (revalidation), so the slow start is a first-visit cost per build and
  per origin (8642/8643/8644 each count as new).
- **Castle floor "tearing" when the camera pans: picture equal, pacing not.** Frames of the patterned raised floor
  (native frame dump vs a windowed screencast of 8644) look the same: same filtering, no torn or shifted lines. The
  game itself draws only 44-55 new frames/s in parts of that scene on native too (`[perf] fps` vs `shown` at 100%
  speed). The user checked a video of real hardware: the floor looks the same there, so that part is the game. The web adds its own unevenness: `ps2xFrame` shows each frame as it arrives, so the game's 60 Hz and the
  monitor's refresh beat; counted per `requestAnimationFrame`, 1-5% of refreshes got no new frame and 1-3% got two
  (one never seen), 2026-12-07. Fixed: `index.html` queues the bitmaps and shows one per refresh
  (`showQueuedFrame`; the in-flight counter is released when a frame is shown). Castle again on 8642: no refresh
  showed two frames (0 of ~5400), refreshes without a new frame 0-4% (the game's own 58.8 frames/s). Also: native
  settings had fog quality Low (`PS2X_GS_LAYER_DITHER=0`); the web default is on.
- **Shader blending costs nothing here: the game never uses it** (2026-12-08, merged 8644 build on 8642, windowed).
  `PS2X_GS_STATS=1` counts 0 accurate (shader-blended) draws in the first battle from boot on, facing the enemies
  and during an attack's death effect; ~114 draws per frame. `PS2X_GS_ACCURATE=0` gave the same fps (facing the
  enemies 55.9 / 56.0 on, 56.0 / 56.4 off) and the same pictures. `PS2X_GS_STATS=1` itself costs ~14 fps on the web.
- **Profile after the adaptive latch (2026-12-08, windowed, camera turning, profiler on 70-110 s).** Busy share of
  each thread (the rest is waiting): VU1 thread ~61% (`skinPersp` 24, `plainPersp` 10, `processVIF1Segments` 7,
  `unpackPlain` 4, `GsCommandThread::put` 3, the run vector 2, futex wakes 1.4, `findAuto` 0.9); GS thread ~60%
  (`gsDecodePacked` 8, `recordRun` 6, `readPixels` 5, `WriteRowCT32` 5, `textureForEntry` 4, `bufferData` 3);
  game thread ~49% (`appendSegments` 4, `walkVif1` 2.6, game code spread thin). The VU programs stay the largest
  single cost, and the slow frames are those where the VU1 thread has 20-50 ms of work.
- **CLUT loads read a frame-buffer tile back from GL (fixed).** All of the GS thread's `readPixels` came from
  `LoadClut`: `PS2X_GS_STATS=1` showed ~14 writebacks/s of cause `clut` in the battle on the web (8 Mpx in 90 s,
  ~55 ms/s of the GS thread, each one a `flushGpu` + synchronous read). The game keeps its CLUTs at cbp 16380 (the
  last page, 511). `markRect()` adds the next page for an unaligned base, which wrapped to page 0, the start of the
  640x512 frame buffer, so every CLUT load found GL-dirty tile (0,0) and read it back. `LoadClut` now uses
  `markRectExact()` (written earlier for the same wrap on uploads). After: no `clut` writebacks; GS thread idle
  40/41/41% vs 36-40%; fps unchanged (54.1 / 56.2 / 55.6, speed 100%), since the GS thread is not the limit.
  Native from a state loaded at boot never had them (tile (0,0) was not GL-dirty there); native after the change:
  60 fps, 0 of 438 dumped frames unlike both neighbours.
- **What a late frame is made of (2026-12-08; decided against splitting VU1 programs over two threads).**
  `PS2X_FRAME_TRACE=1`, windowed battle, camera turning, 70 s: 255 of 4195 vertical blanks came more than 20 ms
  after the one before. A run of late blanks starts with the game thread busy 28-29 ms in one blank (normally
  8-9) while the VU1 thread does ~1 ms: the game builds a heavy frame and hands it over at the end. The VU1 thread
  then needs 34-45 ms for it, while the game thread stays at ~26 ms per blank for a few more. The game thread barely
  waits for the VU1 thread there (`PS2X_VU1_THREAD_STATS=1`: a few ms per 2 s, `hle` waits), so its time is its
  own work. Such a frame needs ~28 ms on the game thread and ~40 ms on the VU1 thread; running VU1 programs on two
  threads would only bring the second to ~20-25 ms and would add CPU load when all four cores are already busy, so
  it was not built. Slicing the CPU profile by time: in game-thread runs over 20 ms without a wait, the same
  RenderWare and game functions run longer (plus a burst of `FUN_0016c650` and its callers, 5.5% vs 0.2%), and
  ~46% of the game thread's busy time is runtime code: copying DMA chains into the batch (`appendSegments` 8.4%,
  the vector's zero fill 2.6%), `walkVif1` 5%, `checkpointDue` 4%, `advanceEeTimers` 2-6%, `writeIORegister` 2%.
- **Batch bytes grow without a zero fill** (`vu1thread::Batch::bytes` uses `NoInitAllocator`; `appendSegments`
  copies 8- and 16-byte pieces inline). The fill is gone from the profile, `appendSegments` stays ~9% (it reads
  ~330 MB/s of guest memory). Web, three runs: 56.0 / 54.8 / 54.3 fps, speed 100%: within the noise. Native:
  0 of 413 dumped frames unlike both neighbours.
- **Game code speed on the web: the entry switch is not the problem (tried 2026-12-08, reverted).** Game code is
  ~55% of the game thread's busy time and spread thin (hottest: `native_FUN_0026d7b8` 5.7%, `002998c8` 3.8%,
  `002685b0` 3.3%). Every lifted function starts with `switch (entry)` over all of its instruction addresses (from
  the recompiler's `switch (ctx->pc)`), so a thread switch can resume anywhere; in wasm that makes the control flow
  irreducible. Cutting `0026d7b8`'s switch from 350 cases to the 56 it can really be resumed at (start, return
  addresses, delay-slot entries, pcs left at exits) halved the function's wasm and cut its `local.set`/`tee` from
  9196 to 1855. Test build with every lifted switch cut that way (151k cases -> 77k; the 169 functions with an
  indirect jump kept all; any other entry logged and started at the top, as `default` does): wasm 88.0 -> 84.4 MB,
  but no speed-up. Three runs: 54.7 / 52.2 / 55.2 fps, game thread idle 40 / 35 / 42% (before: 56.0 / 54.8 / 54.3,
  38 / 39 / 37%). A profile run did show 29% less game-code time, but in a lighter view (the camera turn is timed,
  not counted in frames); the fps runs are the fair comparison. TurboFan evidently copes with the switch.
  The logged entries were all outside the function's own range (callers that leave a stale `ctx->pc`), which start
  at the top in both versions. Conclusion: the game code is not slowed by a wasm-specific pattern of the lifter; the
  slow frames are this 4-core machine's limit for the game's heavy frames (~28 ms game thread, ~40 ms VU1 thread).
- **Hand-written `skinPersp`: little to gain (checked 2026-12-08, not built).** Timing every block of the lifted
  program natively (rdtsc per block, 64 captured battle calls x 200): the lighting loop at 0x6f8 (four normals per
  pass, dot products by single-lane adds) 32%, the four-bone blend loop at 0x268 (16 mul/madd for the blended
  matrix, then vertex and normal) 26%, the transform/perspective loop at 0x11e0 17%, the one-bone and colour loops
  at 0x5b8/0x638 10%, the rest spread thin. The matrix work already uses all four lanes, so doing four vertices per
  SIMD register gains nothing there; only the lighting loop (single-lane adds) would get ~2x. Dropping `N()` from
  the whole program saves ~19% on the web (11.6 -> 9.4 us per call in the old bench, with wrong results). Best case
  for a hand version is therefore ~25-30% of `skinPersp`, about 6-8% of the VU1 thread or 2-3 ms of a 40 ms heavy
  frame: not worth weeks of bit-exact work.
- **DMA chains read in place by the VU1 thread: not safe (tried 2026-12-08, reverted).** Idea: hand the VU1 thread
  the list of guest-memory pieces of a VIF1 chain instead of copying them into the batch (`appendSegments`, ~9% of
  the game thread). A check build (each copied piece compared with guest memory again when the VU1 thread runs it)
  found, in the native battle at a steady 60 fps, ~1.4% of the pieces (~0.2% of the bytes) already rewritten:
  1-5.5 ms after the hand-over, inside the same frame, in the game's DMA packet rings (around 0x474000 and
  0x189xxxx; tag halves, 48/208/416/832-byte packets). The game reuses ring space as soon as the transfer reports
  done, which here is at once. Reading in place would need transfers to stay busy until the VU1 thread has read
  them, so the game thread would wait for the VU1 thread inside every frame, the overlap the thread exists for. An
  unsafe test build (read in place, no check) cut the game thread from ~45-49% to ~37-41% busy natively, with the
  same pictures in the checked frames; not worth the wrong data. The copy stays.
- **What the game thread does in heavy frames (2026-12-08).** `PS2X_PROFILE_RAW=<file>` (new, Linux) writes every
  1 kHz game-thread sample with its vertical blank and two callers; with `PS2X_FRAME_TRACE=1` the samples split into
  heavy and normal blanks. Native, first battle with the camera turning, blanks after the state load: heavy blanks
  (game thread >= 12 ms) take 10.8-12.5 ms, normal ones 4.1-5.1 ms, and almost every function is 2.1-2.5x busier,
  including the parts that scale with emulated cycles (EE timers, IOP, cycle accounting). The game simply runs twice
  the code there (more scene objects: `FUN_0016c650` is `SceneObjectMgr_RenderAll` in `config/function_labels.csv`;
  the name is missing from the build because the function is a split). There is no single culprit. Runtime shares
  natively: copying chains into batches 12-13% (`memcpy` in `processPendingTransfers`, ~224 MB/s, of which UNPACK
  ~85%, MPG ~13% with 120-250 microprogram uploads per frame), `walkVif1` 5%, mutex lock/unlock 7%, cycle accounting
  (`checkpointDue` ~2.4 million calls/s, `accountCycles`, `advanceEeTimers`, the IOP's `runEeCycles`) ~10%.
  - REF'd chain data is ~2/3 of the bytes and is rewritten far less than the packet rings, but still sometimes
    (~0.016% of its bytes, inside frames), so it cannot be read in place either.
  - **Scheduler fast paths (kept).** `processPendingEvents()` (twice per guest call, ~310 000 calls/s, 99.9% with
    nothing to do) returns before taking any lock unless an event, a due deadline, a timer interrupt or a reschedule
    is flagged; the DMAC completion drain after every I/O register write checks an atomic before its lock; the IOP's
    4096-cycle carry is kept in the scheduler, so the 2.4 million checkpoints per second no longer call through to
    the IOP (flushed before save states; same behaviour). Same scheduler call counts and pictures as before;
    `PS2X_SCHED_FAST=0` turns all three off. Natively the mutex share fell from 7% to 0.4%. Web, alternating runs,
    battle with the camera turning: game thread idle 39.8 / 37.3 / 41.0% (off: 36.9 / 37.5 / 36.9%), fps
    54.6 / 53.5 / 55.1 (off: 54.7 / 56.2 / 55.7): ~2 points more game-thread idle, fps within the noise.
- **The `[perf] fps` figure was wrong; the game draws 60 and some never reach the screen.** Test state for an
  attack's death effect: slot 1 with enemy 7 (record 0x1301d40) set to 1 HP (+0x130) and moved in front of Sato
  (+0x84 and the model copies at 0x1550f80, 0x1550fc0, 0x1551090, 0x15531f0); F6 then F7 loads it as slot 2, then
  Circle, Circle, R1, Circle. `PS2X_FRAME_TRACE=1` (one `[ft]` line per vertical blank: game-thread and VU1-thread
  busy ms, flips posted and applied, DISPFB1) shows the game flipping DISPFB1 59 times a second throughout,
  in the effect too, with the game thread ~10 ms and the VU1 thread ~8 ms busy per blank.
  - `fps` read the live DISPFB registers from the options overlay on the host thread, so its count jittered with
    when that thread ran (it showed 42-45 in the effect). It now counts what the present latched
    (`GS::presentedDisplayKey()`). Counted that way, the effect runs 56-58 on the web.
  - The present (`latchHostPresentationFrame`) also reads the live registers whenever the host thread gets there.
    Facing the enemies, 44.2 / 48.2 distinct pictures per second reached the screen.
  - Tried: a copy of the display registers taken on the game thread at each vertical blank, used by the present.
    The web showed 55.9 / 54.9 distinct pictures, but it **flickers badly natively**: the copy names buffer B, and
    by the time the GS thread draws the present the VU1 thread has already started the next frame in B. The
    present must stay in GS command order with the drawing. Reverted.
  - **Kept, adaptive: the latch goes through the VU1 queue** (`ps2x::vblatch`, ps2_runtime.cpp;
    `PS2X_VBLANK_LATCH=0` turns it off). Showing every blank's picture caused the speed dips below, so a late blank
    now skips its picture (see "Adaptive latch"). At each vertical blank the game thread queues a call behind everything it posted; on the VU1 thread it
    posts the present's latch into the GS ring (`GS::postPresentationLatch`) at exactly that place, and the host
    thread presents the newest such latch (`GS::finishHostPresentation`, waiting up to 50 ms for it). The slot mutex
    is held through the present, so a newer latch cannot replace the one being shown. Results 2026-12-08:
    - Native (dev SDL3, slot-2 battle view, 23 s each): 59.5 / 59.2 distinct pictures/s, off 57.4 / 57.8. Frame
      dumps (every 2nd picture, 350 frames): no picture unlike both neighbours, no flicker.
    - Web (windowed, facing the enemies, 70 s each): **59.7 / 59.7**, min 54.9 / 56.7; off 48.0 / 48.5, min 35.
      Same pictures.
    - Cost: game speed per second jitters (93% then 104%, mean 99.5%; 24-31% of seconds below 99.5% vs 1-6% off).
      Felt in play: stutter and lag spikes when walking and turning the camera (the user, web), none with it off.
    - Tried, no change to the dips (web, 70 s each, two runs per variant):
      - Release the slot mutex before the present; the present shows the last latch the GS thread ran
        (`HostState::lastLatchRequest`, kept). 22% / 49% of seconds below full, dips to 88%.
      - The VU1 thread no longer waits in `GsCommandThread::latch()` for the previous latch to be consumed (kept,
        only the VU1 thread skips it). 26% / 30%, dips to 85-91%.
      - The GS thread skips a latch's snapshot when a newer latch is already queued. 34% / 26%. Reverted.
    - Frame trace (`PS2X_FRAME_TRACE=1`, on vs off): the slow blanks look the same both ways. The game thread is
      busy (not in the flip wait, 0 ms), the VU1 thread had 20-50 ms of work, the VU1 queue is 3-4 deep. Off had
      131 blanks over 20 ms in 70 s, on 158. So it is not one lock: presenting ~12 more frames a second costs
      enough on this 4-core HD 630 box that heavy frames tip over. Off: 47.7 fps, speed 100%, 12% of seconds
      below full (mostly 97-98%).
    - **Adaptive latch (kept, default).** `postVBlankLatch` skips the picture of a blank that comes more than
      20 ms after the one before (`PS2X_VBLANK_LATCH_LATE_MS`) and tells the host not to wait for it
      (`vblatch::g_handled`). `PS2X_VBLANK_LATCH_BACKLOG=n` also skips when the VU1 queue holds n or more batches;
      off by default. `[perf] skipped=` counts skips. Web battle, 70 s each, camera turning:
      - Late only (default): 54.9 / 56.2 / 56.0 / 55.6 / 56.0 fps, speed 99.9-100%, about 3 skips/s, seconds under
        95% speed 0 / 1 / 0 / 1 / 0.
      - Backlog 2: 51.2 / 50.4 fps (8-9 skips/s). Backlog 3: 47.2 (11/s). Backlog 4: 53.5 / 48.8 (6-11/s). The
        queue depth swings with the scene, so this skips far more than needed.
      - Off (host latch): 47.7 / 47.8 fps, speed 100%.
      - Native (death1.state, 40 s, frames dumped every 2nd picture): 58-60 fps, speed 100%; none of 562 frames is
        unlike both neighbours (no flicker).
  - Also tried, no change: applying held display writes at the present (`deferDisplay` groups).
- **Frames queued to the page are limited to two.** Second report of a near freeze after turning the camera in
  battle; Chromium's cgroup had peaked at 21.8 GB. Headless (castle scene, camera keys held) memory stayed flat
  (page ~900 MB, GPU process ~380 MB), so the cause there is unconfirmed. Suspect: `postFrameToPage` posted every
  frame's ImageBitmap with nothing waiting for the page, so a page main thread behind a saturated 4-core CPU
  queues GPU-backed bitmaps without limit. A counter in wasm memory (`Atomics`) now holds at most two in flight;
  the page decrements it in `ps2xFrame`. Frames not sent are counted in `[gs:gpu:tex] framesNotPosted=` (13 in a
  minute headless).
- **Display.** At first the GS thread's bitmaps went to the page while the host thread pulled them into its proxied
  context with blocking calls to the main thread; the two were not in step, so frames were shown twice or dropped
  (felt like 30–40 fps). Now the page shows each bitmap as it arrives on its own `bitmaprenderer` canvas
  (`#screen`) under SDL's canvas. The host draws only the debug UI on a transparent canvas, and only while it shows
  something; host-drawn CPU frames (movies) still cover the picture. `fitPicture()` keeps the scaling settings,
  and fullscreen takes the `#stage` wrapper. Movies and 2D now reach 60 shown frames/s.
- **Overlay text.** Emscripten's proxied `glTexSubImage2D` copies `width*height` pixels and ignores
  `GL_UNPACK_ROW_LENGTH`, so ImGui glyphs added after the first atlas upload (the frame-rate digits) came out
  scrambled. `host_sdl3_imgui.cpp` uploads those regions packed on the web.
- **3D is still below full speed** (title, story scene, battle: 48–95%). New `[perf]` fields: `gsFull` (game
  thread waiting for room in the GS ring), `gsIdle`, `eeIdle`. In 3D `eeIdle` is 0% and `gsIdle` ~0%: both threads
  are saturated, and the worst dips line up with `gsFull` of 100–320 ms/s, so the GS thread limits most.
  First change: vertex uploads use `glBufferData` with the batch's vertices (new storage per flush) instead of
  `bufferSubData` into a 16 MB buffer that earlier draws still read, which ANGLE/D3D11 handles badly. Next
  measurement: `?PS2X_PERF_LOG=1&PS2X_GS_STATS=1` in Chrome for the GS thread's split (flush, record, decode,
  writebacks).

**B3. WebGL2 differences in the backend (3–5 days).**
- No `GL_EXT_shader_framebuffer_fetch` and no texture barrier: accurate blending uses the destination-copy path that
  NVIDIA/AMD desktop drivers already take. It copies the target before each accurate draw, the cost noted in the
  backend for desktop GL. Measure; if needed, batch accurate draws that do not overlap so they share one copy.
- No compute shaders: the sprite compositor (`kCompositeMain`) stays off, as on GLES 3.0 today. The link stubs in
  `web_main.cpp` already cover its entry points.
- ~~`glMapBufferRange` for vertex uploads~~: done in B2 (`glBufferSubData` on the web).
- Readbacks (`glReadPixels` for local-memory sync, dumps, CPU fallbacks): synchronous in WebGL and slow. Count them
  with `PS2X_GS_STATS=1` in the title, world map and battle; they should be rare by design ("counted fallbacks").
- `glGetString`/`glGetIntegerv`/`glGetError` at runtime: in a worker they are no longer proxied, but cache what is
  queried per frame anyway.
- 16-bit targets, `PS2X_GS_SCALE` 1–4 and the fog/glow quality option: as on GLES 3.0. Default to scale 1 on the web
  and leave the option in the menu (restore the renderer choice the web menu hides today).

**B4. Correctness and speed checks (3–5 days).**
- The GPU backend's own checks against the CPU reference (`PS2X_GS_DUMP`, the frame-diff tools), on the web build in
  headless Chromium (SwiftShader) and in desktop Chrome with a real GPU.
- Speed: `[web:speed]` and the backend's per-second perf log in the title, the world map and a battle. Target: 60 in
  desktop Chrome on a mid-range iGPU. SwiftShader in headless runs will be slower (it renders on the CPU), so speed
  is judged in a real browser. Someone has to run that check, since the app's browser pane has no WebGL.
- Long run: an hour of play without growing memory (bitmaps are transferred, never kept), and no context loss. If
  the browser drops the WebGL context, fall back to the CPU rasterizer and say so in the log.

## C. The GS thread draws straight to the screen (built 2026-12-08, opt-in: `PS2X_WEB_DIRECT=1`)

Every shown frame now takes four steps:
1. The GS thread snapshots the frame (`glCopyTexSubImage2D` into a present slot).
2. It blits the frame into its OffscreenCanvas.
3. It makes an ImageBitmap (`transferToImageBitmap`) and posts it to the page's main thread.
4. The main thread shows it on a `bitmaprenderer` canvas at the next `requestAnimationFrame`.

The host thread also runs its present (`finishHostPresentation`). On a 4-core machine this per-frame work is what
tips heavy frames over when every picture is shown, so it is the cost to cut for slower devices.

- **No explicit commit.** A worker cannot push a canvas frame while it keeps running: `commit()` is gone from
  browsers (Emscripten's `emscripten_webgl_commit_frame` is a no-op). A canvas moved to a worker
  (`transferControlToOffscreen`) shows what was drawn when the worker's task ends.
- **What a worker has.** Checked in Chromium 156: `requestAnimationFrame` exists in a dedicated worker and runs at
  the display rate (61 Hz measured), and `Atomics.waitAsync` exists.
- **The change.**
  1. Move `#screen` to the GS thread.
  2. Turn `GsCommandThread::run()` from a blocking loop into a task that drains the ring and returns to the event
     loop. Reschedule it with a MessageChannel post, which, unlike `setTimeout`, has no 4 ms clamp. When the ring
     is empty, wait with `Atomics.waitAsync` on the write counter instead of `m_sleepCv`.
  3. At a requestAnimationFrame callback, draw the newest snapshot to the default framebuffer.
  This removes the ImageBitmap, the post, and the page's main-thread work. Frames come paced by the display, not
  by the game's 59.94 Hz beating against it.
- **Native is unchanged.** Natively the GS thread already presents straight to its window.
- **Risks.**
  - Producers that wait on the GS thread (`waitFor`, `call()`) keep blocking on their own threads, which is fine.
    The GS thread itself must never block.
  - Each return to the event loop costs a little, so drain whole batches.
  - Resizing and fullscreen move from the page to the worker.
  - Safari has WebGL2 on OffscreenCanvas only from version 17; the CPU renderer stays the fallback.
- **How to measure.** Use the same windowed battle runs (`[perf]` fps / speed / skipped), plus a native frame dump
  for flicker.
- **Built** (gs_gpu_backend.cpp `GsCommandThread`, host_sdl3.cpp `gpuWorkerMakeCurrent`, index.html):
  - With `PS2X_WEB_DIRECT=1`, and when the worker has `Atomics.waitAsync`, `requestAnimationFrame` and
    `MessageChannel`, the GS thread comes from `pthread_create` with
    `emscripten_pthread_attr_settransferredcanvases("#screen")`. Emscripten moves the canvas on the browser's main
    thread, and the GS thread's WebGL2 context is made on it.
  - The page takes `#screen`'s `bitmaprenderer` context only when the first posted bitmap arrives, so the canvas is
    still free to move.
  - `run()` posts the first `tick()` and calls `emscripten_exit_with_live_runtime()`. Each tick runs ring records
    (`runOne()`, shared with the blocking loop) for up to 4 ms, then posts the next tick on a MessageChannel. On an
    empty ring it runs `idle()` and waits with `Atomics.waitAsync` on the write counter's low half for at most
    0.5 ms. `wake()` resolves the wait with `emscripten_futex_wake`.
  - `snapshot()` numbers frames per present slot, and a `requestAnimationFrame` on the GS thread
    (`Replayer::showOnScreen`) blits the oldest unshown frame still in its slot into the canvas.
  - `[perf] drawn=` counts the frames drawn this way.
- **Result, web, windowed battle with the camera turning, 70 s each, alternating:**
  - Direct: 56.0 / 54.5 / 56.1 fps, speed 100%.
  - Bitmaps: 56.1 / 55.3 fps, speed 100%.
  - Same skips (~3/s), GS thread idle ~38-40% and game thread idle ~40% both ways.
  - Chromium's total CPU over 50 s of camera turning: direct 226 / 223 / 232 / 230%, bitmaps 220 / 219 / 219 / 230%.
    These four pairs ran with the desktop locked; fps was unchanged.
  - Picture correct, right way up.
  - On this machine the bitmap hand-off was not a measurable cost, so direct display stays opt-in until it helps
    somewhere (a weaker device, or a browser whose main thread is busy).
- **Native unchanged.** The loop is the same code (`runOne()` / `idle()`).
  - Offscreen SDL driver, death1.state, 35 s: 60 fps, speed 100%, none of 527 dumped frames unlike both neighbours.
  - Caution for native tests: with the desktop locked, a visible window (Wayland) gets ~15 fps whatever the build
    (presents block ~50 ms, with or without vsync). Use `SDL_VIDEO_DRIVER=offscreen`, or check
    `loginctl show-session ... -p LockedHint`.

## D. GPU skinning (started 2026-12-08; `PS2X_GPU_SKIN`, on by default since 2026-12-10, `=0` turns it off)

Goal: the game's skinned meshes (every character in battle) are drawn without running their VU1 program on the CPU:
the GS thread's GPU does the skinning, lighting and projection in a vertex shader.

- **Battles use one skinning program, `skinPersp`** (VU1 microprogram 49, 0x2d88 bytes; no other skin program ran
  in the first battle). It is the biggest single item on the VU1 thread: natively, with the camera turning,
  15 000-55 000 calls per second of ~41 vertices (up to ~920 calls and ~37 000 vertices per frame), up to 29% of
  wall time, i.e. about half of what the VU1 thread does in those frames (~2 950 VU cycles per call).
- **What it does** (annotated from a disassembly; `scratchpad vu/dis.py` prints the operands):
  - Vertex i is 5 qwords at xtop + 5i: position, UV, colour (ints), normal (ints / 128) and a bone word. Each lane of
    the bone word is a float weight whose low 16 bits hold the bone's palette offset (4 x bone); only the low 10 bits
    matter, as VU addresses wrap at 1024 qwords, and the bits above are the weight's mantissa. Zero weights are
    denormals (the index alone): the VU reads them as 0.
  - Palette at qword 696: per bone the X, Y, Z axes and the translation (the program loads translation first and
    uses each row one instruction pair after loading it). Each row is blended over the four bones.
  - Lights from 980 (type in w): 2 ambient, 1 directional (the light matrix at 976..979 brings it to model space;
    N.L clamped at 0), 0 ends the list; types 128-130 (point lights) exist but did not occur. Then colour =
    min(colour, 255) x 1019.
  - Projection variant from the flags at 1023 (setup block, MSCAL at 0; MSCNT continues at 0x2d78 and keeps the
    setup's registers vf28-31, vf2): 548 (fog, ~89% of battle calls), 512 (no fog), 698 (guard-band clipping, ~11%).
    698 transforms every vertex to clip space first; if any is outside the band it clips on the CPU (all of those
    in the battle were outside in x or y, none in z: characters partly off screen).
  - Output: one GIF packet per call at vi14 (tag from 1018: triangle strip, Gouraud, textured, fog, alpha blend;
    ST RGBA XYZF2 per vertex), then vi13 and vi14 swap.
- **Readable C++ version** (`src/lib/gs/gs_skin.h` / `gs_skin.cpp`): bit-exact against the lifted program with the
  VU's rounding (toward zero, FTZ/DAZ), checked on 64 captured calls and on every call of a battle
  (`PS2X_SKIN_REFCHECK=1`: 612 780 calls covered, 0 different; it also times the program). Covered: lighting on,
  no morph, light types 1 and 2, variants 548 and 512, and 698 when no vertex leaves the guard band. Two traps:
  - It must be compiled without multiply-add contraction and not inlined into other code: inlined into the VU1 runner
    (`-march=x86-64-v3`) it gave a different Q (1/w) in the last bit for ~95% of calls. Its own file with
    `fp-contract=off` is exact.
  - The program copies UV with an add, which turns -0 into +0 (one bit in ST).
- **Step 1, built: the work moves off the VU1 thread** (`PS2X_GPU_SKIN=1`). A covered call is not run. The VU1
  thread writes the packet's tag and its last four vertices (the front end replays those for its registers and the
  vertex queue), sets the registers the program leaves (vi13/vi14 swapped, vi15, pc 0x2d78, the setup registers
  after an MSCAL), and kicks the packet as the program would. The front end (`packedTriangleLoop`) then either
  sends a record to the GS thread (`GSGpuBackend::SubmitSkinned`: the call's constants and lights, the palette rows
  it uses, its 5n vertex qwords), which turns it into the same packed loop, or, on any other path, fills the whole
  packet in first (`Pending::fill`), so every path draws exactly what the program would have drawn.
  `PS2X_GPU_SKIN_CHECK=1` appends the VU-memory packet to each record and compares it on the GS thread.
  - Dev builds (`PS2X_ENABLE_AGRESSIVE_LOGS=ON`) never take the packed path, so there the packet is always filled
    in on the VU1 thread. The web build and `out/rel-sdl3` (native, logs off) send records.
  - **Native result** (`out/rel-sdl3`, first battle, camera turning, 2 runs each, seconds 35-75):

    | | fps | VU1 thread | GS thread | game thread | CPU total |
    |---|---|---|---|---|---|
    | program on the VU1 thread | 56.2 / 56.3 | 59% | 58% / 57% | 46% | 173% |
    | `PS2X_GPU_SKIN=1` | 59.7 / 59.3 | 38% / 40% | 55% | 37% / 38% | 138% / 142% |

    86% of skinPersp calls were skipped and every one of them went to the GS thread as a record (no fill-in);
    with the check on, 1.7 million records decoded to exactly the packet the program writes. The GS thread does
    not get busier for doing the skinning: decoding a record costs about what the front end saved on the packet's
    GIF parsing. Pictures are unchanged.
  - **Web result** (Chromium, windowed, same battle and camera turn, seconds 60-120 of each run):

    | | runs | fps | lowest second | seconds below full speed |
    |---|---|---|---|---|
    | program on the VU1 thread | GB1, GB2 | 56.0, 54.5 | 41.5, 40.4 | 11%, 14% |
    | `PS2X_GPU_SKIN=1` | GK1, GK2, GK3, GS2, GS3 | 58.1, 58.3, 57.9, 58.8, 58.3 | 42-52 | 5-10% |

    The game thread idles ~51% instead of ~39%. Every covered call went to the GS thread here too.
  - **Not a GPU skinning problem: black final screenshots.** 2 of the first 6 web runs with `PS2X_GPU_SKIN=1` ended
    on a black screenshot while the game ran on at 60 fps. Runs from before the switch existed did the same (D1, VS1,
    SG1, SG2, SF2: 7 of 67 web runs in all). Sampling the page's picture canvas every 5 s (`scratchpad acc/bright.js`)
    showed it black once, right as the script took its screenshot, and drawn normally 5 s later. It is the test
    script's screen capture sometimes catching the `bitmaprenderer` canvas empty, not a broken picture; runs with
    screenshots every 10 s (GS1, GS2) showed the battle drawn correctly throughout. Tests should not read a black
    final screenshot alone as a failure.
- **Step 2, built: skinning in a shader** (`PS2X_GPU_SKIN_SHADER=1`, needs `PS2X_GPU_SKIN=1`). The GS thread no
  longer decodes a skinned record. It decodes the strip's first triangle only, which `record()` takes to set up the
  draw state, then `Recorder::recordSkinned` turns the whole strip into one draw command of the skinning pass:
  - **Data:** the record goes into an integer texture in the shader's layout (`gs_skin.h appendGpu`: a 24-texel
    header with the setup registers, constants, palette offset, OFX/OFY and lights, then the palette rows and 5
    texels per vertex), plus one slot per triangle corner (vertex texel, header texel).
  - **Pass:** at replay, one transform-feedback draw (`kSkinVertexShader`, `GL_POINTS`, rasterizing off) computes
    every corner as a `GpuVertex` into its own buffer; skinned draw commands read that buffer instead of `verts`
    and merge while their state matches. Draws need a complete framebuffer even with rasterizing off, so the pass
    binds a 1x1 one (the GS thread's context has no surface: the draw failed with `GL_INVALID_FRAMEBUFFER_OPERATION`).
  - **Bounds without the vertices:** the GS thread still needs a box for freshness and GPU-dirty tiles.
    `screenBounds` takes each bone's model-space box of the vertices it weighs, puts it through that bone, scales by
    the smallest and largest weight sum (the index bits in the weights make them miss 1 by up to a few per cent),
    and projects the corners. A negative weight, a corner behind the camera or wrapping coordinates send the record
    down the CPU path (1 record in a battle).
  - **Checks:** `PS2X_GPU_SKIN_SHADER_CHECK=1` reads the pass back (native) and compares it with the CPU decode: 14
    million vertices, positions within 1/16 pixel, colour, fog and alpha exact. `PS2X_GPU_SKIN_CHECK=1` also tests
    every record's vertices against its bounds: 1.7 million records, none outside by more than 0.01 px, with a 1
    pixel margin. The picture matches.
  - **Native result:** no gain over step 1 (59.4/59.3 fps against 58.1/59.4; GS thread 53-54% against 54-58%). The
    GS thread idles half the time in both. Its profile: step 1's skinning and packet decode were ~13% of its samples;
    the shader path removes them but adds the bounds (2.5%), building the data (`appendGpu`, ~0.5%; an earlier
    ~2.5% here was GL driver code, see "Profile trap" below) and more GL driver time
    (ioctl 2.5% -> 6%). On the web, where WebAssembly makes the CPU skinning slower, it should matter more.
  - **Web result** (Chromium, windowed, same battle; HK = step 1 alone, HS = with the shader):

    | | runs | fps | seconds below full speed |
    |---|---|---|---|
    | step 1 | HK3, HK4 | 58.0, 57.9 | 3%, 5% |
    | step 1 + shader | HS4, HS5 | 59.3, 59.2 | 0%, 2% |

    The pass costs the GS thread ~0.2 ms (two integer-texture uploads, new buffer storage, one draw) at ~200
    passes a second. Two traps on the way:
    - `glGetError()` after each pass (meant for the check mode only) is a round trip to the browser's GPU process:
      it took 29% of the GS thread and the game fell to 13-18 fps.
    - Compiling the skinning program at its first use held the page on the previous picture for a few seconds after
      the battle loaded (the GS thread ran on at 60 fps). It is compiled at GL start-up now when the switch is on;
      the battle shows within a second of the load, as without the shader.
- **Step 3, built: variant 698 (guard-band clipping)** with the shader switch on. 698 is about 11% of skinPersp
  calls (5% of the records in this battle), mostly characters at the screen's edges.
  - **What the program does:** it puts every vertex in clip space (CLIP against |w| with the band's scale in
    vf15). A call whose vertices are all outside one plane draws nothing. A call with every vertex inside is drawn
    like 548 (the projection does not care about the sign of w). Otherwise it clips each triangle on the VU
    (Sutherland-Hodgman, near plane w >= 1 and the x/y planes of the band) and kicks the clipped polygons. With the
    game's constants any vertex with w < 0 is outside the near plane.
  - **VU1 thread:** 698 calls are handed over like the others. Where a packet still has to be written (the tail
    the GS front end replays, a fill), `vertexRange` writes the unclipped vertices and sets ADC on every triangle
    that has a vertex outside the band or with w <= 0, so the GS draws only what the program would not have clipped.
  - **GS thread, shader:** the pass writes 698's positions without the 12.4 wrap (screen pixels that may lie far
    outside 0..4096, with z and q from the same w), and GL's own clipping does the program's: the band is far
    larger than the screen, so clipping against the viewport cuts the same pixels.
  - **GS thread, bounds:** `screenBounds` now says one of three things. *Invisible*: every corner of the world box
    is outside one of the band's planes. Each test against |w| is two linear ones, so the corners decide it for
    the whole box, and the record is dropped without decoding a vertex (about 7% of records here: the program
    would have skipped them). *Bounded*: drawn by the pass. *Unbounded*: corners on both sides of the camera or a
    negative weight; these go down the CPU path, which unwraps 698 positions and drops triangles with a vertex at
    w <= 0 (about 1.6% of records, against 6% before the three-way test).
  - **Checks:** 3.1 million records against the lifted program (`PS2X_GPU_SKIN_CHECK=1`), none different; 183
    million pass vertices against the CPU decode, none off (worst 1/16 px); 1.57 million records against their
    bounds, 80 thousand of them 698, none with a vertex outside. VU1 hand-over: 99.65% of skinPersp calls.
  - **Bounds cost:** it is computed once per record now (the GS thread classifies, then passes the box to
    `recordSkinned`), clears only the palette's span of its bone table instead of 1 KB, and reuses the previous
    vertex's bones when the bone word repeats (most strip neighbours). The gain is small: 2.5-3.0% -> 2.1-2.6% of
    the native GS thread's samples. What is left is about 1 us of real work per record.
  - **Profile trap, the GL driver:** `std::vector<unsigned int>::_M_default_append` (~2%) and `__vaDriverInit_1_23`
    (~2%) in the GS thread's native profile are not our code. Mesa's `libgallium` is stripped and exports both
    names, so samples anywhere in its code after them got those names. (The only call of our own copy is in the
    CPU rasterizer, which the GPU renderer does not run; gdb never saw it called in a battle.) The profiler now
    adds the module to names from other files (`... [libgallium-26.0.8-1ubuntu0.3.so]`), and
    `PS2X_PROFILE_OUTER=1` names samples by the function code was inlined into, not the innermost inlined one.
    Before that was found, the texture decoders (`ReadRectRaw`, `DecodeTextureRgba`, `DecodeTextureIndices`)
    and the upload command's vectors were moved to `GSWords` / `GSBytes` (`gs_words.h`, also the skin data's
    type): vectors whose `resize()` does not zero-fill words the decoder writes right after. Correct, but it does
    not show in the profile.
  - **Native result:** 60 fps, GS thread ~48% idle, as before.
  - **Web result:** (same battle, windowed Chromium)

    | | runs | fps | seconds below full speed |
    |---|---|---|---|
    | step 1 | HK9 | 58.7 | 3% |
    | step 1 + shader + 698 | HS9, HS10 | 58.3, 59.0 | 5%, 3% |

    Within the run-to-run spread of step 2's runs (HS4/HS5 59.3/59.2): taking 698 off the VU1 thread does not
    show in fps here. On the web, 0.26% of records still took the CPU path and 11% were dropped as invisible. The
    picture is right, characters at the screen's edges included.

- **On by default in the web build (2026-12-08).** A user-saved battle state (many units grouped together, a tree
  in front of the camera) lagged with the page's defaults, which had skinning off; `skinPersp` was 26% of the VU1
  thread (67% busy). Single runs are noisy (about +-2 fps), so three alternating pairs from that state:

  | | runs | fps | seconds below full speed |
  |---|---|---|---|
  | skinning + shader | A1-A3 | 58.0, 57.2, 58.7 | 6%, 5%, 5% |
  | off (`?PS2X_GPU_SKIN=0`) | B1-B3 | 56.8, 56.9, 56.4 | 14%, 13%, 9% |

  The default lives in the runtime switches table (`ps2_settings.cpp switches()`, web default on, native off), not
  in the page, so the options menu can change it; a `?PS2X_...` parameter in the address still wins.
- **Options menu, Performance tab.** Every runtime switch worth comparing (speed, picture, testing, diagnostics) is
  a checkbox there, saved as `[switches]` in settings.ini; a variable is set only when the choice differs from the
  runtime's default. All apply after a restart (the menu's "Restart now"; on the web it reloads the page).
  Dependencies are declared (the shader needs skinning, skinning needs triangle runs: with `PS2X_GS_RUNS=0` every
  skinned packet is filled in on the VU1 thread).

- **Leak: one posted bitmap per frame (fixed 2026-12-08 by making direct display the web default).** A user's
  Chromium crashed after holding a charge attack for a while. Holding charge was not the cause: from the same state,
  4-minute runs with the browser's process memory logged every 5 s:

  | run | GPU process | page (renderer) |
  |---|---|---|
  | posting bitmaps, charge held | 160 -> 290 MB, steady climb | 860 -> 1000 MB |
  | posting bitmaps, no input | 159 -> 288 MB | 848 -> 994 MB |
  | posting bitmaps, skinning off | 157 -> 254 MB | 827 -> 933 MB |
  | direct display (`PS2X_WEB_DIRECT=1`) | 177 -> 182 MB, flat | 818 -> 929 MB |
  | new default, charge held | 177 -> 184 MB, flat | 858 -> 972 MB |

  About 8 KB of GPU-process memory per frame stayed behind with `transferToImageBitmap` + `bitmaprenderer`
  (Chromium snap 3583), so a long session ran it out of memory. Native grew nothing (texture entries, decodes and
  draws per frame flat while charging). Direct display measured the same fps (57.7 against 57-58) and is now the
  web default (switches table); the bitmap path is left as the fallback where the browser cannot do it.

## E. Host timing: guest time from the host clock (built 2026-12-10, on by default; `PS2X_TIMING=cycles` for the old way)

Before, guest time was a cycle count: every guest call charged 8 cycles and every backward branch 32
(`checkpointDue`, ~650 000-2.4 million calls per second), and each charge advanced the EE timers, the IOP carry and
the time slice. Vertical blanks and alarms fired only once both the cycle count and the host clock had reached them.
That is ~10% of the game thread in heavy frames, and no native port would do it.

- **Now** (`EeScheduler`, `m_hostTiming`): guest time follows the host clock. `checkpointDue` checks one flag and adds
  to a time-slice count. A clock thread (`EeClock`) sets the flag when a vertical blank, alarm or EE timer interrupt
  falls due by host time. The game thread brings `m_eeCycle`, the EE timers and the IOP up to the host clock
  (`syncHostTime`) when the flag is handled, at each time-slice end, on EE timer register reads and writes, and
  after an idle wait.
- **Idle loops.** A safe point charged 16 384 cycles or more (`kIdleHintCycles`; `tools/patch_idle_loops.py` charges
  `DmaQueue_Submit`'s spin that much) sleeps until the next deadline or posted event, as the cycle path did once its
  passes reached the deadline's cycle. Without it the game thread spun at 100%; a 500 us cap on that sleep cost ~4
  points of game-thread CPU in wake-ups.
- **Deterministic runs are unchanged:** movies, `PS2X_DETERMINISTIC` and the TAS tools still count cycles (two
  replays of one movie gave identical hash logs over 710 frames). `PS2X_TIMING=host` set explicitly also applies to
  movie playback, for measuring only. Save states load in either mode.
- **Native result** (`out/rel-sdl3`, offscreen, first battle, camera turning with L held 40 s, seconds 28-62 after
  the load, two runs each, alternating):

  | | fps | lowest second | game thread | VU1 thread | GS thread | total CPU |
  |---|---|---|---|---|---|---|
  | cycle counting | 56.0, 56.6 | 39.5, 46.0 | 51%, 49% | 66%, 64% | 65%, 62% | 192%, 185% |
  | host timing | 57.2, 56.9 | 49.2, 47.7 | 47%, 46% | 60%, 59% | 61%, 60% | 179%, 177% |
  | host timing + `PS2X_GPU_SKIN=1` | 60.0 | 59.9 | 33% | 35% | 51% | 127% |

  GPU skinning is therefore on by default natively too since 2026-12-10 (it was already the web default): the
  runtime takes an unset `PS2X_GPU_SKIN` as on, and the switch's default in `ps2_settings.cpp` is on.

  The boot is ~2 s quicker (memory card check), the logo and opening movies start the same distance apart, and the
  unit tests give the same result as without the change (151 pass; the 4 failures and the crash in the PS2Memory
  suite are older). Not yet measured on the web.
- **Profile after it** (host timing, same scene, 1 kHz, seconds 30-60; the rest of each thread is waiting): game
  thread `memcpy` (VIF1 chain copies) 6%, `walkVif1` 2.8%, the scheduler's whole share ~2% (`checkpointDue` 1.0%),
  then game code spread thin (largest function 2.2%). VU1 thread: `skinPersp` and its inlined vector code ~16%,
  `plainPersp` ~3%, `processVIF1Segments` 5%, `memcpy` ~9%. GS thread: `recordRun` 9.4%, packed decode 3.6%,
  `hashPages` 3.3%, swizzled writes into GS memory (`WriteRowCT32` and friends) ~5%, driver ~4%.
- **Movies spun the game thread** (found on the web, 2026-12-10): two threads yield to each other in a loop during
  movie playback, and with guest time from the host clock the per-yield cycle charge no longer slowed it down (0%
  idle). Each yield is now charged ~170 us against the host clock; 2 ms ahead, or a yield to nobody, sleeps until the
  next event. Native: 83-94% idle during the movies, the same movie timing, battle unchanged.
- **GS memory, tried and dropped:** 94% of uploaded bytes in battle repeat the last upload to the same rectangle, but
  other textures overwrite that memory in between (a shared streaming area), so an upload cannot be skipped. What GS
  memory emulation still costs is ~4% of one core (swizzled writes ~5% and `hashPages` ~3% of the GS thread).
- **VIF/DMA copies:** texture chains (~190 MB/s in battle) were copied into the batch, again into the masked-PATH3
  queue, again into the GS ring. The second copy is gone: a chain gets a buffer of its own in the batch and is
  swapped into the (always empty) queue. Native battle: VU1 thread 35% -> 31%, total CPU ~129% -> ~121%, 60 fps.
  Left: the batch copy (the game may reuse its memory once the transfer counts as done) and the GS ring copy
  (~1% of a core; would need buffers shared between the VU1 and GS threads).
- **`plainPersp` off the VU1 thread** (`PS2X_GPU_PLAIN`, on by default, `=0` turns it off): on the web it was the
  largest item on the VU1 thread (10% of its samples, ~22% of its busy time; natively ~1.6% of a core). It is
  `skinPersp` without bones, so `gs/gs_plain.h` does what D does for skinning: the VU1 thread writes the packet's tag
  and last four vertices and sets the registers, and the GS thread computes the rest from a record. Covered: no
  morphing, light types 1 and 2 or none, the fog path, and the guard-band path when every vertex is inside (~54% of
  battle calls; the rest are mostly clipped meshes and still run the program). Bit-exact: `PS2X_PLAIN_REFCHECK=1`
  compared 835k battle calls, 0 different. Native battle: VU1 thread ~31.5% -> ~27%, GS thread +2, 60 fps.
- **GS ring, what is in it:** ~420 MB/s in battle: texture uploads 186 MB/s, skinned meshes 168, scenery 58, the rest
  small. The mesh records were built in a buffer and copied into the ring; they are now written straight into it (no
  native change measurable; on the web `GsCommandThread::put` was 4.7% of the VU1 thread). Uploads keep their copy:
  skipping it needs buffers shared between the VU1 and GS threads, for a cost natively below what can be measured.
  VIF unpacks already write straight into VU memory.
- **IOP:** every module this game loads is answered natively; the IOP emulator gets no module, no call and runs no
  code. It no longer steps with game time while it has no module of its own (it never showed in a profile). Its
  memory stays: native code keeps data there and save states carry it.
- **Hardware registers:** ~71k writes a second in battle, nearly all scratchpad DMA and D_STAT, each several lookups
  in a hash map (~4% of the game thread's busy time). They now live in a flat table that behaves like the map
  (absent registers stay absent; save states keep their format). Slow 128-bit writes and thread bookkeeping are each
  under 1.5% of the game thread's busy time and were left.
- **Web results for the above** (PS2Recomp 866cb90, 2026-12-10, host timing, A/B with `PS2X_GPU_PLAIN=0` from the URL):
  battle 59.1-59.5 fps either way; with the new path Chromium ~197% CPU instead of ~219%, the game thread ~51% idle
  instead of ~47%, no second below full speed instead of 3%. ~69% of `plainPersp` calls go to the GS thread. VU1
  thread busy 46.8% -> 38.5% (`plainPersp` 10.1% -> 2.3% of its samples, `GsCommandThread::put` 4.7% -> 3.3%);
  GS thread 63.5% -> 66.2% (`plain::vertexRange` 5.3%). Pictures, movies and save states as before.
- **Title screen idle is phase-dependent:** it idles ~40% per second, then for stretches ~78%, so one run's average
  depends on whether it reaches that phase. Six alternating runs of 8b1e4f7 and 866cb90: 42.8% vs 44.4% idle, 209%
  vs 207% CPU, i.e. no change; an earlier single 62.7% run had spent half its window in the idle phase. Compare
  title numbers over several runs.

## Order and decision points

1. A1 (single-thread hoisting): it helps every path, natively too, and is a safe first change.
2. B1 spike: decides whether B is doable on this Emscripten. If yes, B2–B4. If no, try a current emsdk.
3. A2 (bands) in parallel with B, or after it, since it is independent code (`gs_cpu_backend.cpp` vs
   `gs_gpu_backend.cpp` and `host_sdl3.cpp`). With B working, A2 still helps the movie and 2D paths only a little,
   so it matters mostly as the fallback and for native `PS2X_GS=cpu`.

Rules that stay: build niced, test only from 127.0.0.1, one game at a time, nothing of the game committed or
published (`tools/release/check_no_game_data.py --git . PS2Recomp` before any commit).
