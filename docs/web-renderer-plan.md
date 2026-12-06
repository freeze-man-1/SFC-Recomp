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

**B3. WebGL2 differences in the backend (3–5 days).**
- No `GL_EXT_shader_framebuffer_fetch` and no texture barrier: accurate blending uses the destination-copy path that
  NVIDIA/AMD desktop drivers already take. It copies the target before each accurate draw, the cost noted in the
  backend for desktop GL. Measure; if needed, batch accurate draws that do not overlap so they share one copy.
- No compute shaders: the sprite compositor (`kCompositeMain`) stays off, as on GLES 3.0 today. The link stubs in
  `web_main.cpp` already cover its entry points.
- `glMapBufferRange` for vertex uploads: Emscripten emulates write mapping with a heap copy plus `bufferSubData`.
  Switch to `glBufferSubData` directly on the web (one copy less).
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
