#!/usr/bin/env bash
# Run the recompiled game for a fixed time and collect a log + periodic frame dumps.
#
# Usage: [PS2X_HOST=sdl3|raylib] [PS2X_GS=gpu|cpu] [PS2X_AUDIO_WAV=out.wav] [PS2X_FRAME_DUMP_EVERY=n pictures] tools/run_game.sh [seconds=60] [dev|release]
# Output: runs/<timestamp>/{boot.log,frames/*.png}
# Language: lang/settings.ini, or PS2X_LANG=en for one run (see lang/README.md).
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SECS="${1:-60}"
MODE="${2:-dev}"
case "$MODE" in
  dev)     BIN="$ROOT/PS2Recomp/out/dev/ps2xRuntime/ps2EntryRunner" ;;
  release) BIN="$ROOT/PS2Recomp/out/build/ps2xRuntime/ps2EntryRunner" ;;
  *) echo "unknown mode: $MODE" >&2; exit 2 ;;
esac
if [[ "${PS2X_HOST:-sdl3}" == sdl3 ]]; then
  BIN="${BIN/\/out\/dev\//\/out\/dev-sdl3\/}"
  BIN="${BIN/\/out\/build\//\/out\/build-sdl3\/}"
fi

RUN="$ROOT/runs/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$RUN/frames"
ln -sfn "$RUN" "$ROOT/runs/latest"

cd "$RUN"
# GPU rasterizer by default (the CPU one is slower); PS2X_GS=cpu to compare.
export PS2X_GS="${PS2X_GS:-gpu}"
# Screenshots only when asked for: they make the GPU copy every picture back.
[[ -n "${PS2X_FRAME_DUMP_EVERY:-}" ]] && export PS2X_FRAME_DUMP_DIR="$RUN/frames"
  timeout --signal=INT --kill-after=5 "$SECS" "$BIN" "$ROOT/disc/SLPM_659.67" > boot.log 2>&1
CODE=$?
echo "exit=$CODE log=$RUN/boot.log frames=$(ls "$RUN/frames" | wc -l)"
