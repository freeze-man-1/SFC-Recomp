#!/usr/bin/env bash
# Regenerate the recompiled C++ from the config and refresh the runtime's source links.
#   1. tools/merge_config.py   Ghidra export + ps2_analyzer SDK matches -> *.merged.toml / *.named.csv
#   2. tools/fill_gaps.py      recover missed functions, extend truncated ones -> *.final.toml / *.final.csv
#   3. ps2_recomp              -> recomp/output/
#   4. symlink recomp/output/*.cpp + headers + overrides/*.cpp into ps2xRuntime
# Then run tools/build_runtime.sh.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RT="$ROOT/PS2Recomp/ps2xRuntime"
OUT="$ROOT/recomp/output"
RECOMP="$ROOT/PS2Recomp/out/dev-sdl3/ps2xRecomp/ps2_recomp"
cmake --build "$ROOT/PS2Recomp/out/dev-sdl3" --target ps2_recomp -j3 > /dev/null # before anything is deleted
[[ -x "$RECOMP" ]] || { echo "no $RECOMP" >&2; exit 1; }

python3 -I "$ROOT/tools/merge_config.py"
python3 -I "$ROOT/tools/fill_gaps.py"

find "$RT/src/runner" -maxdepth 1 -type l -lname "$OUT/*" -delete
rm -rf "$OUT" && mkdir -p "$OUT"
( cd "$ROOT/recomp" && "$RECOMP" "$ROOT/config/SLPM_659.67.final.toml" > recomp.log 2>&1 )
python3 -I "$ROOT/tools/patch_idle_loops.py" "$OUT"
grep -E 'Warnings:' "$ROOT/recomp/recomp.log" || true

find "$OUT" -maxdepth 1 -name '*.cpp' -exec ln -sf -t "$RT/src/runner" {} +
ln -sf "$OUT/ps2_recompiled_functions.h" "$OUT/ps2_recompiled_stubs.h" "$RT/include/"
python3 -P "$ROOT/tools/native/census.py" > /dev/null
python3 -P "$ROOT/tools/native/leaves.py" # simple functions as plain C++ (overrides/clean), which lift.py then calls
ln -sfn "$ROOT/overrides/clean" "$RT/src/clean"
python3 -P "$ROOT/tools/native/lift.py"
rm -f "$RT"/src/runner/sfc_native_auto* "$RT"/src/runner/sfc_native_inline.h "$RT"/src/runner/sfc_*.inc
for f in "$ROOT"/overrides/*.cpp "$ROOT"/overrides/*.h; do ln -sf "$f" "$RT/src/runner/"; done
ln -sf "$ROOT"/overrides/native_auto/* "$RT/src/runner/"
python3 -P "$ROOT/tools/native/census.py" > /dev/null || true # docs/function-census.csv
echo "generated: $(ls "$OUT" | wc -l) files"
