#!/usr/bin/env bash
# Record or play back an input movie in a deterministic run (docs/tas.md).
#
#   tools/tas.sh record <name>   play from power-on; your inputs go to tas/<name>.mov (F5/F7 re-record)
#   tools/tas.sh play   <name>   replay tas/<name>.mov from power-on, then hand the pad back to you
#   tools/tas.sh extend <name>   replay tas/<name>.mov, then keep recording onto the end of it
#   tools/tas.sh check  <name>   replay unpaced (no sound) and write tas/<name>.hashes, one RAM hash per frame
#
# English and 2x picture by default; override with PS2X_LANG / PS2X_GS_SCALE.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODE="${1:-}"
NAME="${2:-}"
if [[ -z "$MODE" || -z "$NAME" ]]; then
  sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
fi
BIN="$ROOT/PS2Recomp/out/dev-sdl3/ps2xRuntime/ps2EntryRunner"
MOV="$ROOT/tas/$NAME.mov"
mkdir -p "$ROOT/tas"

export PS2X_GS="${PS2X_GS:-gpu}"
export PS2X_LANG="${PS2X_LANG:-en}"
export PS2X_GS_SCALE="${PS2X_GS_SCALE:-2}"
export PS2X_DETERMINISTIC=1

case "$MODE" in
  record)
    if [[ -e "$MOV" ]]; then
      echo "$MOV exists; use another name, or 'extend' to add to it" >&2
      exit 1
    fi
    export PS2X_MOVIE_RECORD="$MOV" ;;
  play)
    export PS2X_MOVIE_PLAY="$MOV" ;;
  extend)
    cp "$MOV" "$MOV.bak"
    export PS2X_MOVIE_PLAY="$MOV.bak" PS2X_MOVIE_RECORD="$MOV" ;;
  check)
    export PS2X_MOVIE_PLAY="$MOV" PS2X_DET_PACE=0 PS2X_MOVIE_HASHLOG="$ROOT/tas/$NAME.hashes" ;;
  *)
    echo "unknown mode: $MODE" >&2
    exit 2 ;;
esac
# Every run starts from power-on with an empty memory card (the card is part of the run) in its own folder, and keeps
# its F5/F7 slots beside the movie instead of in states/.
WORK="$ROOT/tas/$NAME.run"
rm -rf "$WORK"
mkdir -p "$WORK"
export PS2X_STATE_DIR="$ROOT/tas/$NAME.states"
mkdir -p "$PS2X_STATE_DIR"
cd "$WORK"
exec "$BIN" "$ROOT/disc/SLPM_659.67"
