#!/usr/bin/env bash
# Configure + build PS2Recomp's ps2EntryRunner with the recompiled Spectral Force Chronicle code.
#
# Usage: [PS2X_HOST=raylib|sdl3] tools/build_runtime.sh [dev|release] [extra cmake --build args]
#   dev     (default) RelWithDebInfo, no LTO, -g1 line tables -> out/dev     (fast relinks for triage)
#   release Release with LTO (ReleaseMode.cmake)                -> out/build  (~30 min link)
#   PS2X_HOST=sdl3 selects the SDL3 host layer; its build dirs get a -sdl3 suffix
#   (out/dev-sdl3, out/build-sdl3) so both backends can be kept built side by side.
#
# Notes:
# - FetchContent sources are reused from deps/ (no re-download).
# - -march=x86-64-v3 mirrors the MSVC /arch:AVX2 setting in ps2xRuntime/cmake/ReleaseMode.cmake;
#   without it GCC fails on SSE4.1 intrinsics (_mm_extract_epi64) in ps2_memory.cpp.
# - FFmpeg: a minimal shared build (mpeg2video decoder + swscale, n7.1) lives in deps/ffmpeg;
#   it is picked up via PKG_CONFIG_PATH. Without it, movies fall back to stub frames.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODE="${1:-dev}"; shift || true
cd "$ROOT/PS2Recomp"

case "$MODE" in
  dev)     BUILD_DIR=out/dev;   BUILD_TYPE=RelWithDebInfo ;;
  release) BUILD_DIR=out/build; BUILD_TYPE=Release ;;
  *) echo "unknown mode: $MODE (dev|release)" >&2; exit 2 ;;
esac
HOST="${PS2X_HOST:-raylib}"
case "$HOST" in
  raylib) ;;
  sdl3)   BUILD_DIR="$BUILD_DIR-sdl3" ;;
  *) echo "unknown PS2X_HOST: $HOST (raylib|sdl3)" >&2; exit 2 ;;
esac

FC_ARGS=()
for s in "$ROOT"/deps/fetchcontent/*-src; do
  n="$(basename "$s" -src | tr '[:lower:]' '[:upper:]')"
  FC_ARGS+=("-DFETCHCONTENT_SOURCE_DIR_${n}=${s}")
done
FC_ARGS+=("-DFETCHCONTENT_SOURCE_DIR_RAYLIB=$ROOT/deps/raylib")

FFMPEG=OFF
if [[ -d "$ROOT/deps/ffmpeg/lib/pkgconfig" ]]; then
  export PKG_CONFIG_PATH="$ROOT/deps/ffmpeg/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
  FFMPEG=ON
fi

cmake -S . -B "$BUILD_DIR" \
  -DCMAKE_BUILD_TYPE="$BUILD_TYPE" \
  -DCMAKE_C_FLAGS="-march=x86-64-v3" \
  -DCMAKE_CXX_FLAGS="-march=x86-64-v3" \
  -DCMAKE_C_FLAGS_RELWITHDEBINFO="-O2 -g1 -DNDEBUG" \
  -DCMAKE_CXX_FLAGS_RELWITHDEBINFO="-O2 -g1 -DNDEBUG" \
  -DPS2X_ENABLE_FFMPEG="$FFMPEG" \
  -DPS2X_HOST_BACKEND="$HOST" \
  "${FC_ARGS[@]}"

cmake --build "$BUILD_DIR" -j"${PS2X_JOBS:-$(nproc)}" --target ps2EntryRunner "$@"
echo "built: $ROOT/PS2Recomp/$BUILD_DIR/ps2xRuntime/ps2EntryRunner"
