#!/usr/bin/env python3
"""Fail when a tree that is about to be published holds anything of the game.

Usage: check_no_game_data.py DIR [DIR ...]       every file under each DIR (a release bundle, a checkout)
       check_no_game_data.py --git REPO [...]    the files git tracks in each REPO (what a push publishes)

Nothing made from the game may ship, in the repositories or in the CI artifacts:
  - the disc's files: any file whose SHA-1 is one of the disc's (launcher/data/slpm_65967.sha1), disc images, the
    game program, IOP modules, save states, memory cards
  - code made from the game's code: recompiled functions (<name>_0x<address>.cpp, ps2_recompiled_*.h, a filled
    register_functions.cpp), lifted native functions (sfc_native_auto*, overrides/native_auto, overrides/clean except
    its hand-written hand.h / hand.tsv / memory.h), translated VU1 programs (vu1_*.cpp, program_list.inc)
  - the game's text: translation catalogs (*.po, *.pot) and built language packs (lang/<code>/build)
Exit status 1 lists each offending file and why.
"""
import hashlib
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MANIFEST = os.path.join(ROOT, "launcher", "data", "slpm_65967.sha1")

NAME_RULES = [
    (re.compile(r"(^|/)SLPM_659\.67$", re.I), "the game program"),
    (re.compile(r"\.(iso|bin|img|mdf|nrg|cso|chd|zso|gz)$", re.I), "disc image or game binary"),
    (re.compile(r"\.(irx|dat|str|pak|pss|xbf|afs)$", re.I), "game data file type"),
    (re.compile(r"\.(state|ps2|mcd|mc2)$", re.I), "save state or memory card"),
    (re.compile(r"(^|/)mc[01]/"), "memory card folder"),
    (re.compile(r"\.pot?$", re.I), "translation catalog (quotes the game's script)"),
    (re.compile(r"\.sfclang$", re.I), "language pack (published on its own, never with the release)"),
    (re.compile(r"\.sfcgame$", re.I), "Android game file (made from the player's disc)"),
    (re.compile(r"(^|/)libsfcgame\.so$"), "the game compiled for Android"),
    (re.compile(r"(^|/)lang/[^/]+/build/"), "built language pack"),
    (re.compile(r"_0x[0-9a-f]{5,8}\.(cpp|h|inc)$", re.I), "recompiled game function"),
    (re.compile(r"(^|/)ps2_recompiled_(functions|stubs)\.(h|cpp)$"), "recompiled function table"),
    (re.compile(r"(^|/)sfc_native_auto[^/]*$"), "lifted game function"),
    (re.compile(r"(^|/)sfc_lifted\.txt$"), "lifted game function list"),
    (re.compile(r"(^|/)overrides/native_auto/"), "lifted game function"),
    (re.compile(r"(^|/)vu/programs/vu1_[^/]+\.cpp$"), "translated VU1 program"),
    (re.compile(r"(^|/)vu/programs/program_list\.inc$"), "translated VU1 program list"),
    (re.compile(r"^(recomp|ghidra|disc|iso|runs|states|tas)/"), "local game or run folder"),
]
CLEAN_KEEP = {"hand.h", "hand.tsv", "memory.h"}  # hand-written; the rest of overrides/clean is generated
SKIP_DIRS = {".git", "__pycache__", "node_modules"}


def disc_hashes():
    out = {}
    if not os.path.exists(MANIFEST):
        sys.exit(f"missing {MANIFEST}")
    for line in open(MANIFEST, encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        sha, size, path = line.rstrip("\n").split(" ", 2)
        out.setdefault(int(size), {})[sha] = path
    return out


def sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


THIRD_PARTY = re.compile(r"(^|/)deps/(fetchcontent|ffmpeg|toolchain)/")
GAME_SPECIFIC = {"the game program", "recompiled game function", "recompiled function table", "lifted game function",
                 "lifted game function list", "translated VU1 program", "translated VU1 program list"}


def problems(rel, full, hashes):
    rel = rel.replace("\\", "/")
    found = []
    third_party = bool(THIRD_PARTY.search(rel))  # other projects' sources: only the game's own names and hashes count
    for rule, why in NAME_RULES:
        if rule.search(rel) and (not third_party or why in GAME_SPECIFIC):
            found.append(why)
            break
    parts = rel.split("/")
    if "clean" in parts and parts[-1] not in CLEAN_KEEP:
        i = parts.index("clean")
        if i > 0 and parts[i - 1] in ("overrides", "src"):
            found.append("simple game function made by leaves.py")
    if parts[-1] == "register_functions.cpp" and os.path.getsize(full) > 4096:
        found.append("filled recompiled function table")
    size = os.path.getsize(full)
    if size in hashes:
        digest = sha1(full)
        if digest in hashes[size]:
            found.append(f"a file of the disc ({hashes[size][digest]})")
    return found


def files_of_dir(d):
    for base, dirs, names in os.walk(d):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for n in names:
            full = os.path.join(base, n)
            if os.path.islink(full):
                continue
            yield os.path.relpath(full, d), full


def files_of_git(repo):
    out = subprocess.run(["git", "-C", repo, "ls-files", "-z"], check=True, capture_output=True).stdout
    for rel in out.decode("utf-8").split("\0"):
        full = os.path.join(repo, rel)
        if rel and os.path.isfile(full) and not os.path.islink(full):
            yield rel, full


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    hashes = disc_hashes()
    git = False
    bad = 0
    count = 0
    for arg in argv:
        if arg == "--git":
            git = True
            continue
        for rel, full in (files_of_git(arg) if git else files_of_dir(arg)):
            count += 1
            for why in problems(rel, full, hashes):
                print(f"{os.path.join(arg, rel)}: {why}")
                bad += 1
    if bad:
        print(f"{bad} problem(s) in {count} files: remove them before publishing.")
        return 1
    print(f"ok: {count} files, nothing of the game")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
