#!/usr/bin/env python3
"""Assemble a release bundle: the launcher, the recompiler, and the sources the player's machine builds the game from.

Usage: make_bundle.py --out DIR --launcher EXE --recomp EXE [--deps DIR] [--ffmpeg DIR] [--ffmpeg-wasm DIR] [--ffmpeg-android DIR] [--toolchain DIR]
                      [--archive NAME]

  DIR/sfc-launcher[.exe], DIR/data/slpm_65967.sha1   the start-up screen and the disc's known hashes
  DIR/data/icon.bmp                                 its window icon
  DIR/recomplauncher.json                           how RecompLauncher sets up and starts the game
  DIR/bin/ps2_recomp[.exe]                          the MIPS-to-C++ recompiler
  DIR/tools, config, overrides, docs/function-census.csv
                                                    this repository's files (what git tracks or would track)
  DIR/PS2Recomp/                                    the runtime's sources (what git tracks there)
  DIR/deps/fetchcontent/<name>-src                  third-party sources CMake would otherwise download (--deps: a
                                                    folder of *-src directories, e.g. a build's _deps)
  DIR/deps/ffmpeg/                                  the LGPL FFmpeg for the movies, with its license and source
                                                    (--ffmpeg: what tools/release/build_ffmpeg.py installed)
  DIR/deps/ffmpeg-wasm/                             the same FFmpeg for the browser version (--ffmpeg-wasm: what
                                                    tools/web/build_web.sh ffmpeg made; its source is deps/ffmpeg's)
  DIR/deps/ffmpeg-android/                          the same FFmpeg as static libraries for the Android game file
                                                    (--ffmpeg-android: what build_ffmpeg.py --android made)
  DIR/deps/toolchain/                               Windows: the compiler, CMake, Ninja and Python the launcher builds
                                                    with (--toolchain: what tools/release/fetch_toolchain.py made)

Nothing of the game is copied: files made from it are left out by name, and tools/release/check_no_game_data.py checks
the result (this script runs it and fails when it finds anything). --archive also writes NAME.zip (Windows) or
NAME.tar.gz next to DIR.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_no_game_data as check  # noqa: E402

# This repository: only what the player's build needs, plus the documents.
OWN_PREFIXES = ("tools/", "config/", "overrides/", "lang/README.md", "lang/settings.ini", "README", "LICENSE",
                "docs/function-census.csv", "docs/release.md", "launcher/data/")
OWN_SKIP = ("tools/tas", "tools/b1_plan", "config/analyzer/")
# PS2Recomp: everything it tracks except other platforms' ports and tools the build does not use.
FORK_SKIP = ("android/", "vita/", "ps2xStudio/", "ps2xRuntime/vita/", ".github/")


def listed(repo, others):
    cmd = ["git", "-C", repo, "ls-files", "-z", "--cached"] + (["--others", "--exclude-standard"] if others else [])
    out = subprocess.run(cmd, check=True, capture_output=True).stdout.decode("utf-8")
    return sorted({p for p in out.split("\0") if p})


def copy_tree_files(src_root, rels, dst_root, hashes):
    copied = 0
    for rel in rels:
        src = os.path.join(src_root, rel)
        if not os.path.isfile(src) or os.path.islink(src):
            continue  # deleted in the working tree, or a link to generated code
        if check.problems(rel, src, hashes):
            continue  # made from the game: never shipped
        dst = os.path.join(dst_root, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
    return copied


def write_zip(path, folder):
    """A zip of folder (under its own name), every entry dated a day ago.

    Zip times have no time zone: an entry written at the build machine's clock (UTC on CI) unpacks as that local time,
    hours in the future for a player west of UTC. CMake's outputs are then always older than its inputs and Ninja
    re-runs CMake for ever. A day in the past is in the past everywhere.
    """
    stamp = time.gmtime(time.time() - 86400)[:6]
    parent = os.path.dirname(folder)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for dirpath, dirnames, filenames in os.walk(folder):
            dirnames.sort()
            rel_dir = os.path.relpath(dirpath, parent).replace(os.sep, "/")
            info = zipfile.ZipInfo(rel_dir + "/", stamp)
            info.external_attr = (0o40755 << 16) | 0x10
            z.writestr(info, b"")
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                info = zipfile.ZipInfo(f"{rel_dir}/{name}", stamp)
                info.external_attr = (0o100755 if os.access(full, os.X_OK) else 0o100644) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(full, "rb") as src, z.open(info, "w", force_zip64=True) as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--launcher", required=True)
    ap.add_argument("--recomp", required=True)
    ap.add_argument("--deps", action="append", default=[], help="folder of <name>-src dirs (repeatable)")
    ap.add_argument("--deps-names", default="sdl3,stb,imgui,zstd,elfio,toml11,fmt,libdwarf,rabbitizer",
                    help="which of them to carry (comma-separated): the runtime's, and the recompiler's, which "
                         "build_game.py needs when bin/ps2_recomp is missing (an antivirus may remove it)")
    ap.add_argument("--ffmpeg", help="an FFmpeg install made by build_ffmpeg.py")
    ap.add_argument("--ffmpeg-wasm", help="the WebAssembly FFmpeg made by tools/web/build_web.sh ffmpeg (browser movies)")
    ap.add_argument("--ffmpeg-android", help="the Android FFmpeg made by tools/release/build_ffmpeg.py --android (phone movies)")
    ap.add_argument("--toolchain", help="a toolchain made by fetch_toolchain.py (Windows)")
    ap.add_argument("--archive")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out)
    hashes = check.disc_hashes()

    own = [p for p in listed(ROOT, True) if p.startswith(OWN_PREFIXES) and not p.startswith(OWN_SKIP)]
    n_own = copy_tree_files(ROOT, own, out, hashes)
    fork_root = os.path.join(ROOT, "PS2Recomp")
    fork = [p for p in listed(fork_root, True) if not p.startswith(FORK_SKIP)]
    n_fork = copy_tree_files(fork_root, fork, os.path.join(out, "PS2Recomp"), hashes)

    exe = ".exe" if a.launcher.lower().endswith(".exe") else ""
    shutil.copy2(a.launcher, os.path.join(out, "sfc-launcher" + exe))
    # RecompLauncher reads it from the top of the release (inside the archive's one folder).
    shutil.copy2(os.path.join(ROOT, "recomplauncher.json"), os.path.join(out, "recomplauncher.json"))
    os.makedirs(os.path.join(out, "data"), exist_ok=True)
    shutil.copy2(check.MANIFEST, os.path.join(out, "data", "slpm_65967.sha1"))
    shutil.copy2(os.path.join(ROOT, "launcher", "data", "icon.bmp"), os.path.join(out, "data", "icon.bmp"))
    os.makedirs(os.path.join(out, "bin"), exist_ok=True)
    shutil.copy2(a.recomp, os.path.join(out, "bin", "ps2_recomp" + exe))

    n_deps = 0
    wanted = {n.strip().lower() + "-src" for n in a.deps_names.split(",") if n.strip()}
    for d in a.deps:
        for name in sorted(os.listdir(d)):
            src = os.path.join(d, name)
            if name.lower() in wanted and os.path.isdir(src):
                dst = os.path.join(out, "deps", "fetchcontent", name.lower())
                if not os.path.exists(dst):
                    shutil.copytree(src, dst, symlinks=True, ignore=shutil.ignore_patterns(".git"))
                    n_deps += 1
    if a.ffmpeg:
        if not os.path.isfile(os.path.join(a.ffmpeg, "BUILD.txt")):
            sys.exit(f"{a.ffmpeg}: not made by tools/release/build_ffmpeg.py (no BUILD.txt)")
        shutil.copytree(a.ffmpeg, os.path.join(out, "deps", "ffmpeg"), symlinks=True)
    if a.ffmpeg_android:
        if not os.path.isfile(os.path.join(a.ffmpeg_android, "BUILD.txt")):
            sys.exit(f"{a.ffmpeg_android}: not made by tools/release/build_ffmpeg.py --android (no BUILD.txt)")
        shutil.copytree(a.ffmpeg_android, os.path.join(out, "deps", "ffmpeg-android"), symlinks=True)
    if a.ffmpeg_wasm:
        if not os.path.isfile(os.path.join(a.ffmpeg_wasm, "BUILD.txt")):
            sys.exit(f"{a.ffmpeg_wasm}: not made by tools/web/build_web.sh ffmpeg (no BUILD.txt)")
        # Headers, static libraries, pkg-config files, license; not the examples under share/.
        shutil.copytree(a.ffmpeg_wasm, os.path.join(out, "deps", "ffmpeg-wasm"), symlinks=True,
                        ignore=lambda d, names: ["share"] if os.path.samefile(d, a.ffmpeg_wasm) else [])
    if a.toolchain:
        if not os.path.isfile(os.path.join(a.toolchain, "README.txt")):
            sys.exit(f"{a.toolchain}: not made by tools/release/fetch_toolchain.py (no README.txt)")
        shutil.copytree(a.toolchain, os.path.join(out, "deps", "toolchain"), symlinks=True)
    print(f"bundle {out}: {n_own} own files, {n_fork} runtime files, {n_deps} third-party sources"
          + (", FFmpeg" if a.ffmpeg else "") + (", FFmpeg (WebAssembly)" if a.ffmpeg_wasm else "")
          + (", FFmpeg (Android)" if a.ffmpeg_android else "") + (", toolchain" if a.toolchain else ""))

    if check.main([out]) != 0:
        sys.exit("the bundle holds game data: not publishing it")

    if a.archive:
        base = os.path.join(os.path.dirname(out), a.archive)
        if exe:
            write_zip(base + ".zip", out)
            print(f"wrote {base}.zip")
        else:
            with tarfile.open(base + ".tar.gz", "w:gz") as tar:
                tar.add(out, arcname=os.path.basename(out))
            print(f"wrote {base}.tar.gz")


if __name__ == "__main__":
    main()
