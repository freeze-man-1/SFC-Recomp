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

## Order and decision points

1. A1 (single-thread hoisting): it helps every path, natively too, and is a safe first change.
2. B1 spike: decides whether B is doable on this Emscripten. If yes, B2–B4. If no, try a current emsdk.
3. A2 (bands) in parallel with B, or after it, since it is independent code (`gs_cpu_backend.cpp` vs
   `gs_gpu_backend.cpp` and `host_sdl3.cpp`). With B working, A2 still helps the movie and 2D paths only a little,
   so it matters mostly as the fallback and for native `PS2X_GS=cpu`.

Rules that stay: build niced, test only from 127.0.0.1, one game at a time, nothing of the game committed or
published (`tools/release/check_no_game_data.py --git . PS2Recomp` before any commit).
