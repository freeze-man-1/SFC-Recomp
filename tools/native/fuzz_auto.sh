#!/usr/bin/env bash
# Compare every lifted function with its original. Usage: tools/native/fuzz_auto.sh [runs per function]
# COVER=1 also reports how much of the originals the inputs reach (per function in $TMPDIR/sfc-fuzz-auto/cover_by_function.txt).
# With COVER=1 a guided search (GUIDED seconds per function) then goes for the blocks the random inputs missed. For code no input of a whole function
# reaches: fuzz_entries.py <missing.txt> <dir>, RECOMP_DIR=<dir> AUTO_DIR=<dir2> lift.py, then this script with the same two variables.
set -euo pipefail; export LC_ALL=C
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"; RT="$ROOT/PS2Recomp/ps2xRuntime"; A="${AUTO_DIR:-$ROOT/overrides/native_auto}"; REC="${RECOMP_DIR:-$ROOT/recomp/output}"; OUT="${TMPDIR:-/tmp}/sfc-fuzz-auto"; rm -rf "$OUT"; mkdir -p "$OUT"
CLEAN="$ROOT/overrides/clean/index.tsv"; : > "$OUT/clean_list.inc"; WRAP=()
python3 -P "$ROOT/tools/native/leaf.py" --switch-tables > "$OUT/fixed.inc"
if [ -z "${AUTO_DIR:-}" ] && [ -f "$CLEAN" ]; then # clean functions drop scratch registers: both sides get fixed values in them instead
  mkdir -p "$OUT/auto/native_auto"; ln -s "$ROOT/overrides/clean" "$OUT/auto/clean"; A="$OUT/auto/native_auto"; SFC_SCRUB=1 AUTO_DIR="$A" RECOMP_DIR="$REC" python3 -P "$ROOT/tools/native/lift.py" > /dev/null
  python3 -P "$ROOT/tools/native/fuzz_wrap.py" "$OUT" "$A"
  mapfile -t WRAP < "$OUT/wrap.args"
fi
touch "$OUT/clean_syms"
grep -ohE 'SFC_ORIGINAL\([A-Za-z0-9_]+_0x[0-9a-f]+\)' "$A"/*.cpp | sed -E 's/.*\((.*)\)/\1/' | { grep -vxFf "$OUT/clean_syms" || true; } | split -l 60 - "$OUT/part."
[ -s "$OUT/clean_syms" ] && split -l 60 "$OUT/clean_syms" "$OUT/part.clean."
for p in "$OUT"/part.*; do while read -r s; do echo "#include \"$REC/$s.cpp\""; done < "$p" > "$p.cpp"; done
F=(g++ -std=c++20 -O1 -fno-pie -march=x86-64-v3 -w -fwrapv -I"$OUT" -I"$ROOT/tools/native/fuzz_auto" -I"$A" -I"$RT/include" -I"$RT/src/lib" -I"$RT/src/lib/Kernel" -I"$REC" -I"$RT/../ps2xIOP/include")
C=""; [ -n "${COVER:-}" ] && { C="-fsanitize-coverage=trace-pc,trace-cmp -fno-reorder-blocks-and-partition -g1"; F+=(-DFZ_COVER); }; export OUT C
printf '%s\n' "$OUT"/part.*.cpp "$A"/*.cpp "$ROOT/tools/native/fuzz_auto/main.cpp" | xargs -P "${JOBS:-$(nproc)}" -I{} sh -c 'case {} in *part.*) c=$C;; *) c=;; esac; "$@" $c -c {} -o "$OUT/$(basename {}).o"' _ "${F[@]}"
# functions jumped to directly that are not in the lifted set: recorded stand-ins
(echo '#include "ps2_runtime.h"'; echo 'void fzOutside(uint8_t *, R5900Context *, uint32_t);'
 comm -23 <(nm -u "$OUT"/*.o | awk '/ U /{print $2}' | sort -u) <(nm --defined-only "$OUT"/*.o | awk 'NF==3{print $3}' | sort -u) | c++filt | { grep -E '^[A-Za-z0-9_]+_0x[0-9a-f]+\(unsigned char\*' || true; } | sed -E 's/\(.*//' |
 while read -r s; do echo "void $s(uint8_t *m, R5900Context *c, PS2Runtime *) { fzOutside(m, c, 0x${s##*_0x}u); }"; done) > "$OUT/stubs.cc"
"${F[@]}" -c "$OUT/stubs.cc" -o "$OUT/stubs.o"
[ -f "$OUT/wrap.cc" ] && "${F[@]}" -c "$OUT/wrap.cc" -o "$OUT/wrap.o"
[ -f "$OUT/hand_ports.cc" ] && "${F[@]}" -c "$OUT/hand_ports.cc" -o "$OUT/hand_ports.o"
g++ -no-pie ${WRAP[@]+"${WRAP[@]}"} "$OUT"/*.o -o "$OUT/fuzz"; sed -nE 's#.*= [A-Za-z0-9_]+_0x([0-9a-f]+); // 0x([0-9a-f]+)#\1 \2#p' "$REC/register_functions.cpp" > "$OUT/resume.txt"
ulimit -s 262144 || true; cd "$OUT"; s=0; python3 -P "$ROOT/tools/native/fuzz_hints.py" "$OUT"
P=${JOBS:-$(nproc)}; pids=(); for i in $(seq 0 $((P - 1))); do FZ_PART=$i/$P "$OUT/fuzz" "${1:-2000}" "$OUT/resume.txt" > "$OUT/res.$i" & pids+=($!); done
for p in "${pids[@]}"; do wait $p || s=1; done; cat "$OUT"/res.*
if [ -n "$C" ]; then python3 -P "$ROOT/tools/native/fuzz_cover.py" "$OUT"
  # search for inputs that reach the blocks the random ones did not, comparing every one of them
  pids=(); for i in $(seq 0 $((P - 1))); do FZ_GUIDED="${GUIDED:-30}" FZ_PART=$i/$P FZ_OUT=g$i "$OUT/fuzz" 1 "$OUT/resume.txt" > "$OUT/guided.$i" & pids+=($!); done
  for p in "${pids[@]}"; do wait $p || s=1; done; grep -hv ' reached ' "$OUT"/guided.? || true; python3 -P "$ROOT/tools/native/fuzz_cover.py" "$OUT"; fi
exit $s
