#!/usr/bin/env bash
# Build and run the native-port fuzz test. Usage: tools/native/fuzz.sh [runs per function]
# The list of originals comes from the port table in overrides/sfc_native*.cpp.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"; RT="$ROOT/PS2Recomp/ps2xRuntime"; OUT="${TMPDIR:-/tmp}/sfc-native-fuzz"; mkdir -p "$OUT"
SRC=(); : > "$OUT/originals.inc"
for a in $(grep -ohE '^ +\{0x[0-9A-F]+u, &native' "$ROOT"/overrides/sfc_native*.cpp | grep -oiE '0x[0-9A-F]+' | tr A-F a-f | sed s/0x//); do
  f="$(ls "$ROOT"/recomp/output/*_0x$a.cpp 2>/dev/null | grep -v /entry_ | head -1 || true)"; [[ -n "$f" ]] || continue
  SRC+=("$f"); n="$(basename "$f" .cpp)"; n="$(grep -oE "^void [A-Za-z0-9_]*0x$a\(" "$f" | head -1 | sed 's/void //; s/(//')"; echo "{0x$a,$n}," >> "$OUT/originals.inc"
done
g++ -std=c++20 -DSFC_NO_AUTO -O1 -g1 -march=x86-64-v3 -w -I"$OUT" -I"$RT/include" -I"$RT/src/lib" -I"$RT/src/lib/Kernel" -I"$ROOT/recomp/output" -I"$RT/../ps2xIOP/include" \
  "$ROOT/tools/native/fuzz.cpp" "$RT/src/lib/ps2_guest_memory.cpp" "$ROOT"/overrides/sfc_native*.cpp "${SRC[@]}" -o "$OUT/fuzz"
"$OUT/fuzz" "${1:-200000}"
