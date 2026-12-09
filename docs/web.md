# Web build (WebAssembly): feasibility notes

Status: **experimental, local only.** On 2026-12-06 the web build booted to the title screen in Chromium, served from
127.0.0.1, with the boot movies playing (FFmpeg built for wasm) and the keyboard opening the title menu. See "Result"
at the end.

The web build is the same runtime and the same recompiled game, compiled with Emscripten instead of GCC/Clang, and
run in a browser. Like the native game it can only be made on the player's own machine from the player's own disc:
the build output contains the recompiled game code, so **it must never be published, pushed, or deployed to any host
(GitHub Pages included)**. Serve it from 127.0.0.1 only (`tools/web/serve.py` binds there and nowhere else). Nothing
under `PS2Recomp/out/web/` may be committed.

## How to build and run

Movies: FFmpeg for the browser is built once in release CI (`build_web.sh ffmpeg`, job `ffmpeg-wasm`) and both
bundles carry it in `deps/ffmpeg-wasm` (relative pkg-config files, `BUILD.txt` with the configure line, source in
`deps/ffmpeg/src`). `build_web.sh` links that copy when it is there (`PS2X_WEB_FFMPEG_DIR` points elsewhere) and only
builds FFmpeg itself in a checkout without it, which needs `make`: on Windows, Git's bash has none, so there the
movies depend on the prebuilt copy.

Players: the launcher does all of this (**5. Web version**, `tools/web/make_web.py`): it finds or downloads
Emscripten, runs `build_web.sh`, and starts `serve.py --disc DISC --lang LANGDIR --language CODE` on 127.0.0.1 when
**Play in browser** is pressed (restarting it when the language changed).

Languages: a pack is built against the disc on the desktop (Pillow redraws the menu words), so the browser only gets
the result. `serve.py --lang` offers the chosen language's `<code>/build` and `language.ini`, plus `ja` (sharp
Japanese letters), at `/lang/` with `/lang-manifest.json`, and nothing else from that folder (no `.po`). **Copy from
local server** copies them to OPFS `lang/` after the disc and writes `lang/settings.ini` (`language = <code>`);
**Import language folder…** does the same from a picked `lang/<code>` folder. `web_main.cpp` sets
`PS2X_LANG_DIR=/opfs/lang`, so the game and the options' language list (F10 > Game) find them; a choice made there
comes first. Tested in Chrome with English: 194 MB copied, the camp menu in English at 59 fps.

Requirements: Emscripten (tested with the Debian/Ubuntu `emscripten` package, 3.1.69), CMake 3.21+, and a source
tree prepared by `tools/setup/build_game.py` or `tools/regen.sh` (the recompiled code placed in
`PS2Recomp/ps2xRuntime/src/runner`, the VU1 programs in `src/lib/vu/programs`). A Chromium-based browser (Chrome,
Edge) is the target; Firefox should work but is untested.

```bash
tools/web/build_web.sh            # configure + build -> PS2Recomp/out/web/site/
```

```bash
tools/web/serve.py                # http://127.0.0.1:8642/
```

Without WebGL in the browser at hand (the Claude app's browser pane has none), `tools/web/headless_test.py` runs it in
a headless Chromium with software WebGL2 (SwiftShader): it copies the disc via `serve.py --disc disc`, starts the game,
can press keys, and writes screenshots and the log to `runs/web-<time>/`.

```bash
tools/web/serve.py --disc disc &
tools/web/headless_test.py --movies --secs 330 --shot-every 15 --press Enter@200,Enter@230,Enter@260,Enter@290
```

On the page: **Choose disc folder…** (the extracted disc, the folder holding `SLPM_659.67`) copies the files into
the browser's Origin Private File System once (they never leave the machine), then **Start**. URL parameters starting
with `PS2X_` become environment variables (for example `?PS2X_GS_STATS=1`); `?gs=` picks the GS backend: the GPU renderer
(WebGL2, the default) or `?gs=cpu` for the CPU rasterizer.

In the game: arrows move, Enter is START, **F10** opens the runtime's options menu (display, audio, controls, game;
the gamepad's Guide button too), and `` ` `` fast-forwards. The menu says which renderer is running; it is chosen by
the page address, not in the menu. "Restart now" saves the settings and reloads the page, which then starts the game again.

Saves: memory cards live in the browser at `/opfs/saves/mc0` and `mc1` (`PS2X_MC_DIR`, set by `web_main.cpp`), apart
from the disc copy, so **Remove disc copy** keeps them. **Export saves (.zip)** downloads both cards as a zip
(`mc0/<save folder>/…`). **Import .zip…** takes such a zip (stored or deflated), and **Import folder…** takes a
native `mc0` folder (`disc/mc0` of the desktop build) or a single save folder such as `BISLPM-65967SAVEFILE`. Import
asks before replacing a save, and only while the game is stopped (reload the page first). The native `disc/mc0` is
never written: import copies files into the browser.

Files:

| File | What it is |
| --- | --- |
| `tools/web/build_web.sh` | builds FFmpeg for wasm (once), patches a copy of SDL3, emcmake configure + build into `PS2Recomp/out/web`, copies the page next to the output |
| `tools/web/ps2_web_compat.h` | force-included in every file: `_mm_setcsr` (no-op) and `_mm_blend_epi32` for wasm |
| `tools/web/web_main.cpp` | `main()`: mounts OPFS at `/opfs` (WASMFS, with a retry around an Emscripten race), sets `XDG_CONFIG_HOME` and `PS2X_MC_DIR=/opfs/saves/mc0`, prints `[web:speed]` every 5 s, calls the runtime's main; GLES 3.1 link stubs |
| `tools/web/index.html` | the page: disc folder → OPFS copy, start, save import/export (zip or folder), log |
| `tools/web/serve.py` | static server on 127.0.0.1 with the COOP/COEP headers SharedArrayBuffer needs; `--disc` for tests |
| `tools/web/headless_test.py` | headless Chromium (SwiftShader WebGL2) driver: copy, start, key presses, screenshots |

Runtime changes (PS2Recomp, `ps2xRuntime`): an `if(EMSCRIPTEN)` block at the end of `CMakeLists.txt`
(`PS2X_WEB_MAIN`, `PS2X_WEB_LINK_FLAGS`, `.js` output, `src/main.cpp`'s `main` renamed to `ps2x_web_real_main`,
`sfc_register.cpp` kept out of unity batches), and `host_sdl3.cpp` calls `emscripten_webgl_commit_frame()` after each
swap and names the step that failed when the window or context cannot be made. For speed, saves and the menu (all
guarded so the native build behaves as before, except where noted):

- `include/runtime/ps2_host_file.h` (new): cached positioned reads, used by the CD reads in
  `Kernel/Stubs/Helpers/Support.h` and by `overrides/sfc_fs.cpp` and `overrides/sfc_audio_bind.cpp`. Native builds
  also keep the files open now, instead of reopening them per read.
- `gs_cpu_backend.{h,cpp}`: the per-primitive texel region and the SSE4.1 bilinear blend (bit-identical; SSE4.1 is
  used natively too when the compiler targets it). `gs_local_memory_detail.h`: `lerpChannel` without `lround`.
- The debug UI is on (`PS2X_WEB_DEBUG_UI=OFF` turns it off), for the F10 options menu. `host_sdl3_options.cpp`
  names the renderer instead of offering a choice on the web. In `ps2_settings.cpp`, `restartProcess` reloads the page instead of `execv`.
  `src/main.cpp` includes `ee_scheduler.h`, which the precompiled header provides in native builds.

SDL3: `build_web.sh` copies `deps/fetchcontent/sdl3-src` to `PS2Recomp/out/web/sdl3-web-src` and turns the
Emscripten backend's plain `EM_ASM` blocks into `MAIN_THREAD_EM_ASM` (SDL 3.2.8 runs them on the calling thread,
where `window` and `Module.SDL3` do not exist when SDL is driven from a pthread), and registers SDL's DOM event
callbacks on the browser's main thread (see the input deadlock below). `deps/` is not changed.

FFmpeg: `build_web.sh` builds `deps/ffmpeg-src` (7.1) once into `PS2Recomp/out/web/ffmpeg` with the same minimal LGPL
configuration as `tools/release/build_ffmpeg.py` (MPEG-1/2 video decoder, PS demuxer, swscale, swresample), as static
libraries compiled with `-pthread`, no asm, FFmpeg's own threads off (one movie thread uses it). `PS2X_WEB_FFMPEG=0`
builds without it.

Build times on this machine (4 cores, `nice`, 3 jobs): full build 16–29 min (the game code dominates; FFmpeg adds a
few minutes once); relink ~30 s at `-O1`. The output is a
79 MB `.wasm` plus a 450 KB `.js`. `wasm-opt -O2` at link time (`PS2X_WEB_LINK_OPT=2`) takes 34 minutes niced
(one to one and a half cores, 1.6 GB, no progress output; it is not stuck) and gives a 76 MB `.wasm` instead of 84 MB.
The default is still `-O1` for quick relinks; the code itself is compiled at `-O2`.

## Design choices

- **Threads.** The runtime blocks in loops (host present loop, game thread, IOP, audio), so `main()` runs on a pthread
  (`-sPROXY_TO_PTHREAD`) and the browser's main thread stays free. Threads need `SharedArrayBuffer`, which needs a
  cross-origin isolated page: `Cross-Origin-Opener-Policy: same-origin` + `Cross-Origin-Embedder-Policy:
  require-corp` (served by `serve.py`).
- **Exceptions.** The EE scheduler switches guest threads by throwing `EeDispatcherTransfer`, so the build uses native
  wasm exceptions (`-fwasm-exceptions`, all current browsers). Emscripten's default (catching disabled) would abort.
- **SIMD.** The runtime and the generated code use SSE2–SSE4.1 only (no `_mm256_*` anywhere), which Emscripten maps to
  wasm SIMD128 (`-msimd128 -msse4.1`). The AVX2 requirement of the native release comes from compiler flags
  (`-march=x86-64-v3`, `/arch:AVX2`), not from the code; the one AVX2 intrinsic (`_mm_blend_epi32` in the VIF
  unpacker) has an SSE4.1 equivalent in the compat header.
- **Display.** WebGL cannot share a context between threads. The GPU GS backend's command thread therefore owns its
  own WebGL2 context on an OffscreenCanvas and sends each displayed frame to the page as an `ImageBitmap`; the host
  uploads the newest one (see [web-renderer-plan.md](web-renderer-plan.md), B2). With `?gs=cpu` the CPU rasterizer
  runs instead and the host uploads its frames. The host thread never returns to the browser, so its WebGL context is proxied to
  the main thread with an offscreen back buffer (`-sOFFSCREEN_FRAMEBUFFER`) and each frame is committed explicitly.
- **Disc files.** 3.0 GB (MOVIE 2.2 GB, JAPPACK 731 MB, RESOURCE 73 MB; the largest single file is 173 MB). Serving
  them over HTTP would both be slow and put the disc on a web server, so the page copies the player's own disc folder
  into OPFS, and WASMFS's OPFS backend gives the runtime ordinary random-access file I/O on it (sync access handles
  on the worker). Memory cards (next to the ELF, `/opfs/disc/mc0`) and settings (`/opfs/config`) persist there too.
  Chrome's OPFS quota is a share of free disk, so 3 GB fits on most machines. A missing movie stalls the boot (the first
  logo movie is retried forever), so the page's **no movies** box stores every `MOVIE/*.PSS` as a 2 KB one-frame black
  MPEG-2 movie instead (made with FFmpeg for the page, nothing from the game): the game plays it, sees it end, and
  goes on as after a skip. That takes the copy from 3.0 GB to about 0.8 GB. Tested natively and in Chrome: logos,
  title, title intro and a new game into chapter 1. Copying again without the box restores the real movies (the
  page compares sizes).
- **Memory.** 1 GB initial, growable to 4 GB (wasm32 limit). PS2 RAM (32 MB), GS VRAM and the VU memories are plain
  `new[]` allocations; nothing reserves large address ranges.

## Blockers and gaps, with estimates

What blocked a first build and how it was solved (all done):

| Item | Fix |
| --- | --- |
| `_mm_setcsr` missing (VU1 round-toward-zero / FTZ) | no-op in `ps2_web_compat.h` (accuracy note below) |
| `_mm_blend_epi32` (AVX2) in the VIF unpacker | SSE4.1 `_mm_blend_epi16` macro in `ps2_web_compat.h` |
| `glBindImageTexture` / `glDispatchCompute` / `glMemoryBarrier` (GLES 3.1) | link stubs in `web_main.cpp`; the compute path only runs on 3.1 contexts |
| one unity batch (with `sfc_register.cpp`) took 25 min in clang's wasm backend | `sfc_register.cpp` out of unity builds for Emscripten |
| SDL3 `EM_ASM` touching `window` from the pthread | main-thread `EM_ASM` in the patched SDL3 copy |
| shared GL context for the GS thread ("Cannot create multiple webgl contexts per window") | runtime already falls back; CPU GS (`PS2X_GS=cpu`) |
| missing `MOVIE/` files stall the boot (logo movie retried forever) | copy them, or tick **no movies** for one-frame placeholders |
| no movie decoder (blank movies at disc speed, ~4 min to the title) | FFmpeg 7.1 cross-built for wasm by `build_web.sh` |
| **first key press froze the page**: Emscripten 3.1.69 delivers DOM events to a pthread with `emscripten_proxy_sync` (`html5/callback.c`), and the host thread SDL was started on never returns to the browser to run it, so the main thread waits forever | SDL's DOM callbacks registered with `EM_CALLBACK_THREAD_CONTEXT_MAIN_RUNTIME_THREAD` in the patched SDL3 copy: the handlers run on the main thread and only push SDL events |
| **boot hung in about one start in three** before the first log line: Emscripten 3.1.69's `ProxyWorker` (`wasmfs/thread_utils.h`, started by the OPFS backend) declares its `std::thread` before the flag/mutex/condition variable the thread signals, so the constructor can reset the flag after the thread set it and wait forever | `web_main.cpp` creates the OPFS backend on a helper thread and retries after 3 s (seen needing up to 4 attempts) |

What still stands between this and a playable web version, with rough estimates (one person familiar with the
runtime):

| # | Item | What it takes | Estimate |
| --- | --- | --- | --- |
| 1 | **Speed / GPU GS.** ~~The CPU GS rasterizer was the only GS on the web.~~ Done (B2 in [web-renderer-plan.md](web-renderer-plan.md)): the GPU backend runs on its own WebGL2 context on the GS command thread and posts frames to the page. Left: B3/B4 (accurate blending without framebuffer fetch, readback counts, checks against the CPU reference, speed in a real browser). | B3–B4 in the plan | 1–2 weeks |
| 2 | **Proxied WebGL.** ~~Every GL call from the host thread is proxied to the main thread.~~ Solved for the GS: its context is owned by the GS thread and not proxied. Only the host's one upload and blit per frame stay proxied. | — | done |
| 3 | **Movie speed and sound.** Movies decode and show (FFmpeg, single-threaded, no SIMD asm); how close to real time they run in a hardware-accelerated browser, and whether movie audio stays in sync, is not measured. | Measure in desktop Chrome; if slow, enable FFmpeg's threads (`--enable-pthreads`, needs the pthread pool sized for it). | 1–2 days |
| 4 | **Floating point.** Wasm has no rounding modes or flush-to-zero: VU1 code that runs with round-toward-zero and FTZ/DAZ now runs with round-to-nearest, denormals kept. Last-bit differences in VU1 results (vertex positions, lighting); the EE side does not change the rounding mode. | Emulate RZ in the VU1 native programs and interpreter where it matters (`ps2x::vu1` float ops via integer fix-up after each op, as PCSX2's "clamping" code does), or accept the drift. Compare GS dumps against the native build to decide. | 2–5 days, or accept |
| 5 | **Input.** Keyboard works (Enter = START opened the title menu). Gamepads are untested; SDL3's Emscripten joystick backend reads `navigator.getGamepads()`, which workers do not have, so they most likely do not work while SDL runs on a pthread. | Poll gamepads on the main thread and pass the state through shared memory (or `MAIN_THREAD_EM_ASM`) into the pad snapshot. | 1–2 days |
| 6 | **Audio.** SDL3 uses a `ScriptProcessorNode` on the main thread that calls into wasm; it starts (`audio=emscripten` in the log; not listened to), but it competes with proxied GL and DOM work there, so it can crackle. | An `AudioWorklet` fed from a SharedArrayBuffer ring written by the audio thread (Emscripten's Wasm Audio Worklets). | 2–3 days |
| 7 | **Disc import.** The page copies the extracted disc folder into OPFS (3 GB; a few minutes). Players usually have an `.iso`. | Read the ISO 9660 image in the page (the launcher already has the logic in Python) and stream its files into OPFS, or mount the `.iso` itself as one OPFS file behind a small ISO reader in `web_main.cpp`. | 1–2 days |
| 8 | **Build pipeline.** The web build reuses the native tree prepared by `build_game.py` (recompiled code, lifted functions, VU1 programs). | A `--web` mode in `build_game.py` that runs steps 1–4, then `tools/web/build_web.sh`, and puts `site/` in the output folder with `serve.py`. Emscripten would have to be installed by the player (emsdk), which is a heavy requirement. | 1 day |
| 9 | ~~Saves.~~ Done: cards in `/opfs/saves`, zip export, zip or folder import (see How to build and run). Settings (`/opfs/config`) persist but are not exported. | — | — |
| 10 | **Size and startup.** 79 MB wasm compiled on every load (Chrome caches compiled code after a few loads). | `wasm-opt -O2` on a machine with more time, or `-Oz` for size; serve with compression. | hours |
| 11 | **Emscripten version.** 3.1.69 (Debian package) has the two thread bugs worked around above. | Try a current emsdk: the workarounds may become unnecessary, and newer versions have better OffscreenCanvas and JSPI support (useful for #2). | 1 day |

Browser support: needs cross-origin isolation (SharedArrayBuffer), wasm SIMD, wasm exceptions, OPFS, and WebGL2.
Current Chrome/Edge/Firefox have all of them; Safari lacks `createWritable` on the main thread for the copy step
(the page would need to write from a worker). Memory: 1 GB at start; the wasm32 ceiling is 4 GB.

## Speed

Measured as guest vblanks per second (60 = full speed; the page logs `[web:speed]` every 5 s) in headless Chromium
with SwiftShader on this 4-core machine, profiled through the DevTools protocol (`--profiling-funcs` keeps the wasm
function names).

| Part of the boot | Before | After |
| --- | --- | --- |
| Logo movies (IFLOGO, NLLOGO, XPEC, 2202900) | 11–29 | 58–60 |
| 3D intro between XPEC and 2202900 | ~12 | 12–15 |
| Title screen (3D background, after START) | — | ~5.5 |

What changed:

- **Disc reads** (the game thread spent ~35% waiting on them during movies). Emscripten's OPFS backend opens a
  read-only file as a Blob, so every read was an asynchronous `blob.slice().arrayBuffer()` round trip, and the CD and
  file-server code opened, read and closed the file for each request. `include/runtime/ps2_host_file.h`
  (`ps2x::hostfile::readAt`) keeps up to six files open with a 256 KB buffer, and opens them read-write on the web
  (a synchronous access handle; nothing is written). It is used by the CD sector reads (`Support.h`, movies), the
  file server (`overrides/sfc_fs.cpp`) and sound bank loads (`overrides/sfc_audio_bind.cpp`). Waiting fell from 35%
  to under 1%.
- **Texture sampling in the CPU GS** (about half the game thread). `GSCpuBackend::PrepareTextureRegion` decodes the
  texel rectangle a sprite or triangle can sample once (CLUT, TEXA and swizzle applied) when the primitive takes at
  least as many samples. Bilinear filtering then reads an array instead of decoding four texels per pixel, and
  samples outside the rectangle decode as before. The bilinear blend does its four channels with SSE4.1 (wasm SIMD),
  using the same float operations as `lerpChannel`: the same result on 20 million random inputs, native and wasm.
  `lerpChannel` itself adds 0.5 and truncates instead of calling `lround`.

What is left: in 3D scenes the game thread is 100% busy in the rasterizer (`WritePixel` ~26–35%, `SampleTexture`
~25–30%, `DrawTriangle` ~20%). The title screen draws large textured triangles with heavy overdraw into a 16-bit
frame. A multi-threaded or span-based CPU rasterizer might give 2–4x on four cores; full speed needs the GPU
renderer (item 1), which is now the web default: in the same headless Chromium the title screen runs at 24–34
vblank/s with it, against ~5.5 here (SwiftShader renders on the CPU too; a real GPU should do better). The browser's main thread spends ~25–55% in `getParameter` calls, from `blitOffscreenFramebuffer`
saving GL state at each `emscripten_webgl_commit_frame`. That is SwiftShader's cost on the presenting side and
does not slow the game thread. It may be much smaller with a real GPU, which has not been measured.

## Result

**The game boots to the title screen in a browser, with movies and keyboard input.** Runs of 2026-12-06 (headless
Chromium 156, SwiftShader WebGL2, served from 127.0.0.1, disc copied into OPFS):

- The log shows the same boot as the native game: ELF loaded, 7736 lifted functions, native audio / file server / IOP
  modules, memory card found, then the boot movies IFLOGO, NLLOGO, XPEC, 2202900 and 2200000.
- With FFmpeg: the Idea Factory logo movie plays (picture at 60 s), the RenderWare logo is drawn by the CPU GS, the
  title screen comes up, and Enter (START) opens the title menu — New Game, Continue, Option, Gallery (screenshot at
  330 s, after Enter at 200/230/260/290 s).
- Without FFmpeg (first build): the same boot with blank movies, title at ~240 s.

Later runs (same day, after the speed work): **F10** opens the options menu over the game (Display tab shown, arrows
move), and a save imported from a zip of the native `disc/mc0` shows in the game's load screen (Continue → all five
files with their chapters and play times).

Not tested: playing past the title menu (New Game, the world map, a battle), sound (headless, nothing listened to),
speed in a hardware-accelerated browser (SwiftShader renders WebGL on the CPU, and the GS is on the CPU too), gamepads,
browsers other than Chromium, and the folder picker path of the page (the tests copy through `serve.py --disc`).
