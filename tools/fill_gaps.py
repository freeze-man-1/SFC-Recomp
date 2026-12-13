#!/usr/bin/env python3
"""Recover code that Ghidra did not turn into functions.

1. Gaps: ranges of .text covered by no CSV row are split into functions at
   `jr $ra` + delay-slot + nop-padding boundaries.
2. Data pointers: aligned words in .data/.rodata/.sdata/.lit4 that point into .text
   and are not already a function start become entry-point hints
   (callback tables, vtables, jump-through-pointer targets).

Reads  config/SLPM_659.67_functions.named.csv and config/SLPM_659.67.merged.toml
Writes config/SLPM_659.67_functions.final.csv and config/SLPM_659.67.final.toml
"""
import bisect
import csv
import pathlib
import re
import struct

ROOT = pathlib.Path(__file__).resolve().parent.parent
CFG = ROOT / "config"
ELF = ROOT / "iso" / "SLPM_659.67"
IN_CSV = CFG / "SLPM_659.67_functions.named.csv"
IN_TOML = CFG / "SLPM_659.67.merged.toml"
LABELS = CFG / "function_labels.csv"
SPLITS = CFG / "function_splits.csv"
OUT_CSV = CFG / "SLPM_659.67_functions.final.csv"
OUT_TOML = CFG / "SLPM_659.67.final.toml"

JR_RA = 0x03E00008
NOP = 0x00000000


BRANCH_OPS = {4, 5, 6, 7, 20, 21, 22, 23}          # beq bne blez bgtz + likely forms
REGIMM_BRANCH_RT = {0, 1, 2, 3, 16, 17, 18, 19}     # bltz bgez bltzl bgezl + al forms


def branch_target(pc, ins):
    op = ins >> 26
    if op in BRANCH_OPS or (op == 1 and ((ins >> 16) & 0x1F) in REGIMM_BRANCH_RT) \
            or (op == 0x11 and ((ins >> 21) & 0x1F) == 8):      # COP1 bc1f/bc1t
        imm = ins & 0xFFFF
        if imm & 0x8000:
            imm -= 0x10000
        return pc + 4 + imm * 4
    if op == 2:  # j (intra-function tail jumps)
        return ((pc + 4) & 0xF0000000) | ((ins & 0x03FFFFFF) << 2)
    return None


def sections(data):
    shoff, = struct.unpack_from("<I", data, 0x20)
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 0x2E)
    hdrs = [struct.unpack_from("<IIIIIIIIII", data, shoff + i * shentsize) for i in range(shnum)]
    stroff = hdrs[shstrndx][4]
    out = {}
    for h in hdrs:
        name = data[stroff + h[0]:data.index(b"\0", stroff + h[0])].decode()
        out[name] = {"type": h[1], "addr": h[3], "off": h[4], "size": h[5]}
    return out


def main():
    data = ELF.read_bytes()
    secs = sections(data)
    text = secs[".text"]
    t0, t1 = text["addr"], text["addr"] + text["size"]

    def word(addr):
        return struct.unpack_from("<I", data, text["off"] + (addr - t0))[0]

    rows = list(csv.DictReader(IN_CSV.open()))
    intervals = sorted((int(r["Start"], 16), int(r["End"], 16)) for r in rows)
    starts = {int(r["Start"], 16) for r in rows}

    # Merge coverage, then find holes inside .text.
    covered = []
    for s, e in intervals:
        if covered and s <= covered[-1][1]:
            covered[-1][1] = max(covered[-1][1], e)
        else:
            covered.append([s, e])
    gaps, cur = [], t0
    for s, e in covered:
        if s > cur and cur < t1:
            gaps.append((cur, min(s, t1)))
        cur = max(cur, e)
    if cur < t1:
        gaps.append((cur, t1))

    new_funcs = []
    for g0, g1 in gaps:
        a = g0
        while a < g1:
            while a < g1 and word(a) == NOP:
                a += 4
            if a >= g1:
                break
            f0 = a
            furthest = a  # furthest forward branch target seen in this piece
            while a < g1:
                ins = word(a)
                t = branch_target(a, ins)
                if t is not None and f0 <= t < g1:
                    furthest = max(furthest, t)
                if ins == JR_RA and furthest <= a + 8:
                    a += 8  # include delay slot; nothing earlier branches past here
                    break
                a += 4
            new_funcs.append((f0, min(a, g1)))

    # Data pointers into .text.
    fn_starts = sorted(starts | {f for f, _ in new_funcs})
    hints = set()
    for name in (".data", ".rodata", ".sdata", ".lit4", ".gcc_except_table"):
        s = secs.get(name)
        if not s or s["type"] == 8:  # NOBITS
            continue
        for i in range(0, s["size"] - 3, 4):
            v, = struct.unpack_from("<I", data, s["off"] + i)
            if t0 <= v < t1 and v % 4 == 0 and v not in starts:
                # must land inside a real instruction stream, not on padding
                if word(v) != NOP:
                    hints.add(v)
    hints -= {f for f, _ in new_funcs}

    # Write CSV. merge_config.py already validated the labels and applied them to Ghidra's rows.
    labels = {int(r["Address"], 16): r["Label"] for r in csv.DictReader(LABELS.open())}
    for f0, f1 in new_funcs:
        rows.append({"Name": labels.get(f0, f"FUN_{f0:08x}"), "Start": f"0x{f0:08X}", "End": f"0x{f1:08X}", "Size": str(f1 - f0)})
    # Functions Ghidra merged into the one before (tools/native/splits.py has the proof of each).
    have = {int(r["Start"], 16): r for r in rows}
    splits = [int(r["Start"], 16) for r in csv.DictReader(SPLITS.open())] if SPLITS.exists() else []
    for a in splits:
        if a in have and not have[a]["Name"].startswith(("entry_", "LAB_", "caseD_", "switchD_")):
            continue
        rows[:] = [r for r in rows if int(r["Start"], 16) != a]
        for r in rows:  # the function before ends here
            if int(r["Start"], 16) < a < int(r["End"], 16) and not r["Name"].startswith(("entry_", "LAB_", "caseD_", "switchD_")):
                r["End"] = f"0x{a:08X}"; r["Size"] = str(a - int(r["Start"], 16))
        rows.append({"Name": labels.get(a, f"FUN_{a:08x}"), "Start": f"0x{a:08X}", "End": f"0x{a + 8:08X}", "Size": "8"})  # extended below
        hints.discard(a)
    print(f"functions split off: {len(splits)}")
    rows.sort(key=lambda r: (int(r["Start"], 16), r["Name"]))

    # Ghidra often ends a function at a `jr $reg` switch and exports the remaining body as
    # separate entry_/LAB_ label rows; branches from the head into that tail then target the
    # middle of a label row (e.g. FUN_001a2968: b 0x1a2a40 -> missing-target on resume).
    # Extend every real function to the next real function start (labels stay entry points).
    label_prefixes = ("entry_", "LAB_", "caseD_", "switchD_")
    real = [r for r in rows if not r["Name"].startswith(label_prefixes)
            and t0 <= int(r["Start"], 16) < t1]
    real_starts = sorted({int(r["Start"], 16) for r in real})
    extended = 0
    for r in real:
        s, e = int(r["Start"], 16), int(r["End"], 16)
        i = bisect.bisect_right(real_starts, s)
        nxt = real_starts[i] if i < len(real_starts) else t1
        if nxt > e:
            r["End"] = f"0x{nxt:08X}"
            r["Size"] = str(nxt - s)
            extended += 1
    print(f"real functions extended to next function start: {extended}")

    # Label rows nested in a real function would be emitted as separate truncated fragments
    # whose out-of-range branches return mid-function PCs nobody registered. Drop them and
    # pass their addresses as entry hints instead: the recompiler turns hints inside a
    # decoded function into resume cases of the owning function.
    owner_ranges = sorted((int(r["Start"], 16), int(r["End"], 16)) for r in real)
    owner_starts = [s for s, _ in owner_ranges]
    kept, nested = [], 0
    for r in rows:
        a = int(r["Start"], 16)
        if r["Name"].startswith(label_prefixes):
            i = bisect.bisect_right(owner_starts, a) - 1
            if i >= 0 and owner_ranges[i][0] < a < owner_ranges[i][1]:
                hints.add(a)
                nested += 1
                continue
        kept.append(r)
    rows = kept
    print(f"nested label rows converted to owner entry hints: {nested}")
    with OUT_CSV.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["Name", "Start", "End", "Size"])
        w.writeheader()
        w.writerows(rows)

    # Write TOML: point at the final CSV and append entry hints.
    text_toml = IN_TOML.read_text(encoding="utf-8")
    text_toml = re.sub(r'^ghidra_output = .*$', f'ghidra_output = "{OUT_CSV}"', text_toml, count=1, flags=re.M)
    m = re.search(r"^entry_points = \[\n", text_toml, re.M)
    extra = "".join(f'  "entry_{h:08x}@0x{h:08X}",\n' for h in sorted(hints))
    text_toml = text_toml[:m.end()] + extra + text_toml[m.end():]
    OUT_TOML.write_text(text_toml, encoding="utf-8")

    gap_bytes = sum(e - s for s, e in gaps)
    print(f".text {t0:#x}-{t1:#x}: {len(gaps)} gaps, {gap_bytes} bytes uncovered")
    print(f"new functions from gaps: {len(new_funcs)}")
    print(f"data-pointer entry hints (not already function starts): {len(hints)}")
    print(f"0x29a0e0 recovered: {any(f == 0x29a0e0 for f, _ in new_funcs) or 0x29a0e0 in hints}")
    print(f"wrote {OUT_CSV}\nwrote {OUT_TOML}")


if __name__ == "__main__":
    main()
