#!/usr/bin/env bash
# Feasibility build: the runtime + this machine's recompiled game for the browser (Emscripten / WebAssembly).
#
# Usage: tools/web/build_web.sh [configure|build|all] [extra cmake --build args]
#        tools/web/build_web.sh ffmpeg OUT_DIR    only the movie decoder below, as a portable folder (release CI)
#   Output: PS2Recomp/out/web/site/{index.html,ps2EntryRunner.js,ps2EntryRunner.wasm}  (never publish these: they hold the game code)
#
# Needs emcc/em++/emcmake on PATH (tested with Emscripten 3.1.69) and a source tree already prepared by
# tools/setup/build_game.py or tools/regen.sh (recomp/output placed in PS2Recomp/ps2xRuntime/src/runner).
# See docs/web.md for what works, what does not, and how to serve it (127.0.0.1 only, COOP/COEP headers).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WHAT="${1:-all}"; shift || true
BUILD_DIR="$ROOT/PS2Recomp/out/web"
JOBS="${PS2X_JOBS:-3}"
GEN=Unix\ Makefiles; command -v ninja >/dev/null && GEN=Ninja

FC_ARGS=()
for s in "$ROOT"/deps/fetchcontent/*-src; do
  n="$(basename "$s" -src | tr '[:lower:]' '[:upper:]')"
  FC_ARGS+=("-DFETCHCONTENT_SOURCE_DIR_${n}=${s}")
done

# SSE intrinsics (the runtime and the generated code use SSE2..SSE4.1, no AVX) map to wasm SIMD128.
SIMD="-msimd128 -msse4.1"
CFLAGS="$SIMD -pthread -fwasm-exceptions -O2 -g0 -DNDEBUG -include $ROOT/tools/web/ps2_web_compat.h"

# Link: main() on a pthread (the runtime's host loop blocks), the GL context proxied to the browser's main thread
# (the host thread never returns to the browser, so it renders to an offscreen back buffer and commits each frame),
# The GPU renderer's GS thread owns its own WebGL2 context on an OffscreenCanvas (OFFSCREENCANVAS_SUPPORT lets a
# pthread's canvas lookup find it; OFFSCREENCANVASES_TO_PTHREAD="", set in ps2xRuntime's CMakeLists.txt because the quotes don't survive
# separate_arguments, keeps #canvas on the page for SDL's proxied context). See docs/web-renderer-plan.md.
# WASMFS so the OPFS backend can hold the disc, native wasm exceptions (the EE scheduler transfers with throw).
LDFLAGS="-pthread -fwasm-exceptions -O${PS2X_WEB_LINK_OPT:-1} \
 -sPROXY_TO_PTHREAD=1 -sPTHREAD_POOL_SIZE=12 -sDEFAULT_PTHREAD_STACK_SIZE=8MB -sSTACK_SIZE=16MB \
 -sINITIAL_MEMORY=1024MB -sALLOW_MEMORY_GROWTH=1 -sMAXIMUM_MEMORY=4GB \
 -sWASMFS=1 -sFORCE_FILESYSTEM=1 \
 -sMIN_WEBGL_VERSION=2 -sMAX_WEBGL_VERSION=2 -sFULL_ES3=1 -sOFFSCREEN_FRAMEBUFFER=1 -sGL_ENABLE_GET_PROC_ADDRESS=1 \
 -sOFFSCREENCANVAS_SUPPORT=1 \
 -sENVIRONMENT=web,worker -sEXIT_RUNTIME=0 -sASSERTIONS=${PS2X_WEB_ASSERTIONS:-0} --profiling-funcs \
 -sEXPORTED_RUNTIME_METHODS=ENV -sINVOKE_RUN=1"

# SDL 3.2.8's Emscripten backend runs some JS (EM_ASM) on the calling thread that only works on the browser's main
# thread (window, Module.SDL3). The runtime calls SDL from a pthread, so a copy of SDL3 in the build dir gets those
# blocks moved to the main thread (MAIN_THREAD_EM_ASM*). deps/ stays untouched.
patch_sdl3() {
  local src="$ROOT/deps/fetchcontent/sdl3-src" dst="$BUILD_DIR/sdl3-web-src"
  if [[ ! -f "$dst/.ps2x-web-patched" ]]; then
    mkdir -p "$BUILD_DIR"
    cp -a "$src/." "$dst/"
    find "$dst/src/video/emscripten" "$dst/src/audio/emscripten" "$dst/src/locale/emscripten" \
         "$dst/src/misc/emscripten" "$dst/src/video/SDL_video.c" -name "*.c" -print0 |
      xargs -0 sed -i -E 's/(^|[^_A-Z])EM_ASM(_INT|_DOUBLE|_PTR)?\(/\1MAIN_THREAD_EM_ASM\2(/g; s/(^|[^_A-Z])EM_ASM(_INT|_DOUBLE|_PTR)?\(\{/\1MAIN_THREAD_EM_ASM\2({/g'
    touch "$dst/.ps2x-web-patched"
  fi
  # DOM event callbacks registered from a pthread are delivered with a *synchronous* proxy to that thread
  # (emscripten_proxy_sync in html5/callback.c). The host thread never returns to the browser, so it never runs them
  # and the main thread waits forever on the first key press. SDL's callbacks run on the main thread instead.
  if [[ ! -f "$dst/.ps2x-web-patched-callbacks" ]]; then
    python3 - "$dst/src/video/emscripten/SDL_emscriptenevents.c" <<'PY'
import re, sys
path = sys.argv[1]
src = open(path).read()
names = sorted(set(re.findall(r"\b(emscripten_set_[a-z_]+_callback)\(", src)))
block = ["", "/* ps2x web: SDL's DOM callbacks run on the browser's main thread (see tools/web/build_web.sh). */"]
for n in names:
    block.append(f"#undef {n}")
    block.append(f"#define {n}(...) {n}_on_thread(__VA_ARGS__, EM_CALLBACK_THREAD_CONTEXT_MAIN_RUNTIME_THREAD)")
anchor = "#include <emscripten/html5.h>"
assert anchor in src, "html5.h include not found"
src = src.replace(anchor, anchor + "\n" + "\n".join(block) + "\n", 1)
open(path, "w").write(src)
print("patched", len(names), "callback registrations")
PY
    touch "$dst/.ps2x-web-patched-callbacks"
  fi
  # With OFFSCREENCANVAS_SUPPORT, Emscripten no longer gives a proxied context an offscreen back buffer by itself.
  # Without one, every proxied GL call is its own task on the main thread and the page could show half-drawn
  # frames; with one, host_sdl3.cpp's emscripten_webgl_commit_frame() shows whole frames.
  if [[ ! -f "$dst/.ps2x-web-patched-backbuffer" ]]; then
    python3 - "$dst/src/video/emscripten/SDL_emscriptenopengles.c" <<'PY'
import sys
path = sys.argv[1]
src = open(path).read()
anchor = "    attribs.antialias = _this->gl_config.multisamplebuffers == 1;\n"
assert anchor in src, "antialias line not found"
src = src.replace(anchor, anchor + "    attribs.renderViaOffscreenBackBuffer = 1; /* ps2x web, see tools/web/build_web.sh */\n"
                                   "    attribs.preserveDrawingBuffer = 1;\n", 1)
open(path, "w").write(src)
print("patched the WebGL back buffer")
PY
    touch "$dst/.ps2x-web-patched-backbuffer"
  fi
  FC_ARGS+=("-DFETCHCONTENT_SOURCE_DIR_SDL3=$dst")
}

# FFmpeg for the movies: the same minimal LGPL build as tools/release/build_ffmpeg.py (MPEG-1/2 video decoder, PS
# demuxer, swscale, swresample), from deps/ffmpeg-src, as static wasm libraries compiled with -pthread so they can be
# linked into the threaded build. FFmpeg's own threads are off: one movie thread uses it at a time.
# PS2X_WEB_FFMPEG=0 builds without it (movies then play as blank frames at disc speed).
# WebAssembly libraries are the same on every host, so the release carries them already built (deps/ffmpeg-wasm,
# made by "build_web.sh ffmpeg" in CI; source in deps/ffmpeg/src): a player's build only links them, and Windows,
# whose Git bash has no make for FFmpeg's configure, gets the movies too. Without that folder they are built here.
FFMPEG_SRC="${PS2X_WEB_FFMPEG_SRC:-$ROOT/deps/ffmpeg-src}"
FFMPEG_OUT="$BUILD_DIR/ffmpeg"
FFMPEG_PREBUILT="${PS2X_WEB_FFMPEG_DIR:-$ROOT/deps/ffmpeg-wasm}"
if [[ "$WHAT" == ffmpeg ]]; then
  FFMPEG_OUT="$(mkdir -p "${1:?usage: build_web.sh ffmpeg OUT_DIR}" && cd "$1" && pwd)"
elif [[ -f "$FFMPEG_PREBUILT/lib/libavcodec.a" ]]; then
  FFMPEG_OUT="$FFMPEG_PREBUILT"
fi
build_ffmpeg() {
  [[ -f "$FFMPEG_OUT/lib/libavcodec.a" ]] && return 0
  [[ -x "$FFMPEG_SRC/configure" ]] || { echo "no FFmpeg source in $FFMPEG_SRC: building without movies" >&2; return 1; }
  local b="$BUILD_DIR/ffmpeg-build"
  [[ "$WHAT" == ffmpeg ]] && b="$BUILD_DIR/ffmpeg-portable-build" # its own configure (another --prefix)
  mkdir -p "$b"
  (cd "$b" && emconfigure "$FFMPEG_SRC/configure" --prefix="$FFMPEG_OUT" \
     --enable-cross-compile --target-os=none --arch=x86_32 --cc=emcc --cxx=em++ --ar=emar --ranlib=emranlib \
     --nm="$(command -v llvm-nm || command -v llvm-nm-19 || command -v emnm)" \
     --enable-static --disable-shared --disable-asm --disable-inline-asm --disable-x86asm --disable-stripping \
     --disable-debug --disable-programs --disable-doc --disable-autodetect --disable-network --disable-avdevice \
     --disable-avfilter --disable-everything \
     --enable-decoder=mpeg2video,mpeg1video --enable-parser=mpegvideo --enable-demuxer=mpegps --enable-protocol=file \
     --enable-swscale --enable-swresample --disable-pthreads --disable-w32threads --disable-os2threads \
     --extra-cflags="-pthread -O2 -msimd128" --extra-ldflags="-pthread" > configure.out &&
   nice -n 19 make -j"$JOBS" > make.out && make install > install.out)
}
if [[ "$WHAT" == ffmpeg ]]; then
  [[ -x "$FFMPEG_SRC/configure" ]] || { echo "no FFmpeg source in $FFMPEG_SRC (set PS2X_WEB_FFMPEG_SRC)" >&2; exit 1; }
  build_ffmpeg
  # pkg-config files that work wherever the folder is unpacked.
  sed -i -E 's|^prefix=.*|prefix=${pcfiledir}/../..|; s|^libdir=.*|libdir=${prefix}/lib|; s|^includedir=.*|includedir=${prefix}/include|' \
    "$FFMPEG_OUT"/lib/pkgconfig/*.pc
  { echo "FFmpeg $(cat "$FFMPEG_SRC/VERSION" 2>/dev/null || cat "$FFMPEG_SRC/RELEASE") for WebAssembly, LGPL 2.1 or later."
    echo "Built by tools/web/build_web.sh ffmpeg with $(emcc --version | head -1)."
    echo "Only the MPEG-1/2 video decoder and parser, the MPEG-PS demuxer, the file protocol, libswscale and"
    echo "libswresample. Configure line:"
    sed -n 's/^#define FFMPEG_CONFIGURATION //p' "$BUILD_DIR/ffmpeg-portable-build/config.h"
    echo "Source: the same unchanged tarball as deps/ffmpeg/src (tools/release/build_ffmpeg.py)."; } > "$FFMPEG_OUT/BUILD.txt"
  cp -f "$FFMPEG_SRC/COPYING.LGPLv2.1" "$FFMPEG_OUT/" 2>/dev/null || true
  echo "built: $FFMPEG_OUT"
  exit 0
fi

FFMPEG=OFF
if [[ "${PS2X_WEB_FFMPEG:-1}" != 0 ]] && build_ffmpeg; then
  FFMPEG=ON
  export PKG_CONFIG_PATH="$FFMPEG_OUT/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
  # pkg-config's -l flags reach the linker without a path (the toolchain only searches its sysroot).
  LDFLAGS="$LDFLAGS -L$FFMPEG_OUT/lib"
fi

if [[ "$WHAT" == configure || "$WHAT" == all ]]; then
  patch_sdl3
  emcmake cmake -S "$ROOT/PS2Recomp" -B "$BUILD_DIR" -G "$GEN" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_C_FLAGS="$CFLAGS" -DCMAKE_CXX_FLAGS="$CFLAGS" \
    -DCMAKE_C_FLAGS_RELEASE="" -DCMAKE_CXX_FLAGS_RELEASE="" \
    -DCMAKE_INTERPROCEDURAL_OPTIMIZATION=OFF \
    -DPS2X_BUILD_RECOMP=OFF -DPS2X_BUILD_ANALYZER=OFF -DPS2X_BUILD_TEST=OFF -DPS2X_BUILD_STUDIO=OFF \
    -DPS2X_GLOB_CONFIGURE_DEPENDS=OFF \
    -DPS2X_HOST_BACKEND=sdl3 -DPS2X_ENABLE_FFMPEG=$FFMPEG -DPS2X_ENABLE_DEBUG_UI=${PS2X_WEB_DEBUG_UI:-ON} \
    -DPS2X_ENABLE_SCCACHE=OFF -DPS2X_ENABLE_RUNNER_PCH=ON \
    -DPS2X_ENABLE_AGRESSIVE_LOGS=OFF -DPS2X_SHOW_WINDOWS_CONSOLE=OFF \
    -DPS2X_WEB_MAIN="$ROOT/tools/web/web_main.cpp" -DPS2X_WEB_LINK_FLAGS="$LDFLAGS" \
    "${FC_ARGS[@]}"
fi

if [[ "$WHAT" == build || "$WHAT" == all ]]; then
  nice -n 19 cmake --build "$BUILD_DIR" -j"$JOBS" --target ps2EntryRunner "$@"
  OUT="$ROOT/PS2Recomp/out/web/site"
  mkdir -p "$OUT"
  cp -f "$BUILD_DIR"/ps2xRuntime/ps2EntryRunner.js "$BUILD_DIR"/ps2xRuntime/ps2EntryRunner.wasm "$ROOT/tools/web/index.html" "$OUT/"
  echo "built: $OUT (serve with tools/web/serve.py; 127.0.0.1 only, never publish it)"
fi
