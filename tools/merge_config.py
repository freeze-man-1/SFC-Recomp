#!/usr/bin/env python3
"""Merge the Ghidra-exported PS2Recomp config with ps2_analyzer's SCE SDK matches.

Inputs:
  config/SLPM_659.67.toml            (Ghidra export: syscall-wrapper stubs)
  config/SLPM_659.67_functions.csv   (Ghidra function boundaries)
  config/function_labels.csv         (hand-checked readable names, see load_labels)
  config/analyzer/analyzer.toml      (ps2_analyzer: SDK stubs, named entry points, mmio, jump tables)
Outputs:
  config/SLPM_659.67.merged.toml     (config fed to ps2_recomp)
  config/SLPM_659.67_functions.named.csv (Ghidra CSV with SDK names applied)
"""
import csv
import pathlib
import re
import sys
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
CFG = ROOT / "config"
GHIDRA_TOML = CFG / "SLPM_659.67.toml"
GHIDRA_CSV = CFG / "SLPM_659.67_functions.csv"
ANALYZER_TOML = CFG / "analyzer" / "analyzer.toml"
LABELS = CFG / "function_labels.csv"
CALL_LIST = ROOT / "PS2Recomp" / "ps2xRuntime" / "include" / "ps2_call_list.h"
OUT_TOML = CFG / "SLPM_659.67.merged.toml"
OUT_CSV = CFG / "SLPM_659.67_functions.named.csv"
OUT_DIR = ROOT / "recomp" / "output"


def parse_binding(s):
    name, _, addr = s.partition("@")
    return name, (int(addr, 16) if addr else None)


def toml_array(key, items):
    body = "".join(f'  "{i}",\n' for i in items)
    return f"{key} = [\n{body}]"


def replace_array(text, key, items):
    pat = re.compile(rf"^{key} = \[.*?^\]", re.S | re.M)
    new, n = pat.subn(lambda _m: toml_array(key, items), text, count=1)
    if n != 1:
        sys.exit(f"could not find array '{key}' in analyzer toml")
    return new


def replace_scalar(text, key, value):
    pat = re.compile(rf'^{key} = .*$', re.M)
    new, n = pat.subn(f"{key} = {value}", text, count=1)
    if n != 1:
        sys.exit(f"could not find key '{key}' in analyzer toml")
    return new


def load_labels(taken):
    """Readable names for game functions: {address: label}.

    ps2_recomp replaces any function whose *name* matches a runtime HLE handler, so a label
    must never equal one (with or without leading underscores) or clash with another name.
    """
    hle = set(re.findall(r"X\((\w+)\)", CALL_LIST.read_text(encoding="utf-8")))
    labels, used = {}, {}
    for r in csv.DictReader(LABELS.open()):
        addr, label = int(r["Address"], 16), r["Label"]
        if not re.fullmatch(r"[A-Za-z]\w*", label) or label.startswith(("entry_", "FUN_", "sub_", "LAB_", "DAT_")):
            sys.exit(f"label {addr:#x}: bad name {label!r}")
        if label.lstrip("_") in {h.lstrip("_") for h in hle}:
            sys.exit(f"label {addr:#x}: {label} is a runtime HLE handler; it would replace the function")
        if label in taken or label in used or addr in labels:
            sys.exit(f"label {addr:#x}: {label} is already used")
        labels[addr] = label
        used[label] = addr
    return labels


def main():
    g = tomllib.loads(GHIDRA_TOML.read_text(encoding="utf-8"))["general"]
    a_text = ANALYZER_TOML.read_text(encoding="utf-8")
    a = tomllib.loads(a_text)["general"]

    # Stubs: Ghidra syscall wrappers win on address conflicts.
    stubs, seen = [], {}
    for src, entries in (("ghidra", g.get("stubs", [])), ("analyzer", a.get("stubs", []))):
        for s in entries:
            name, addr = parse_binding(s)
            key = addr if addr is not None else name
            if key in seen:
                if seen[key] != name:
                    print(f"conflict @{key:#x}: keep {seen[key]}, drop {src}:{name}")
                continue
            seen[key] = name
            stubs.append(s)

    # Names from every analyzer binding (stubs + entry points), keyed by address.
    names = {}
    for s in a.get("stubs", []) + a.get("entry_points", []):
        name, addr = parse_binding(s)
        if addr is not None:
            names.setdefault(addr, name)
    for s in g.get("stubs", []):
        name, addr = parse_binding(s)
        if addr is not None:
            names[addr] = name

    # Apply names to Ghidra's CSV; report SDK matches Ghidra didn't see as a function start.
    rows = list(csv.DictReader(GHIDRA_CSV.open()))
    starts = {int(r["Start"], 16) for r in rows}
    renamed = 0
    for r in rows:
        n = names.get(int(r["Start"], 16))
        if n and r["Name"] != n:
            r["Name"] = n
            renamed += 1
    # Readable labels only fill in functions that still carry Ghidra's placeholder name.
    labels = load_labels({r["Name"] for r in rows})
    labelled = 0
    for r in rows:
        n = labels.get(int(r["Start"], 16))
        if n and r["Name"].startswith("FUN_"):
            r["Name"] = n
            labelled += 1
    print(f"readable labels applied: {labelled} / {len(labels)}")
    missing = sorted(a for a in names if a not in starts)
    with OUT_CSV.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["Name", "Start", "End", "Size"])
        w.writeheader()
        w.writerows(rows)

    text = a_text
    text = replace_array(text, "stubs", stubs)
    text = replace_scalar(text, "ghidra_output", f'"{OUT_CSV}"')
    text = replace_scalar(text, "output", f'"{OUT_DIR}/"')
    OUT_TOML.write_text(text, encoding="utf-8")

    print(f"stubs: {len(stubs)} (ghidra {len(g.get('stubs', []))}, analyzer {len(a.get('stubs', []))})")
    print(f"CSV functions renamed with SDK names: {renamed} / {len(names)} named addresses")
    print(f"named addresses not a Ghidra function start: {len(missing)}")
    for m in missing[:20]:
        print(f"  {m:#010x} {names[m]}")
    print(f"wrote {OUT_TOML}\nwrote {OUT_CSV}")


if __name__ == "__main__":
    main()
