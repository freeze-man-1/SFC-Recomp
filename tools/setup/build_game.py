#!/usr/bin/env python3
"""Build the game on this machine from the player's own disc.

The release ships no game code. This script makes it from the player's copy of the game (the SLPM_659.67 file on the
disc), the way tools/regen.sh does for development, then compiles the runtime with it:

  1. configure the PS2Recomp CMake project (and build ps2_recomp unless a prebuilt one is given)
  2. recompile the game's MIPS code to C++                    -> recomp/output/
  3. make the native versions of simple and lifted functions  -> overrides/clean/, overrides/native_auto/
  4. translate the game's VU1 microcode                       -> PS2Recomp/ps2xRuntime/src/lib/vu/programs/
  5. place all of it in the runtime's source tree and build ps2EntryRunner
  6. copy the program (and the FFmpeg libraries, when used) to <out>

Usage: build_game.py --elf <disc folder>/SLPM_659.67 [--out DIR] [--build-dir DIR] [--recomp PATH] [--jobs N] [--clean]
       build_game.py --target android-arm64 --elf <disc folder>/SLPM_659.67 [--lang DIR] [--language CODE] [--out DIR]

--target android-arm64 makes the game for 64-bit ARM Android phones and tablets ("PC builds, phone plays"): steps 1-4
as above, then step 5 compiles it with the Android NDK (tools/setup/android.py; install-ndk downloads it) into a
shared library, and step 6 packs that library, the disc's files and the language builds of --lang into one file for
the phone, <out>/sfc-android.sfcgame (default out: game-android/). The Android app (android/) copies it in. Like the
desktop game it is made from the player's own disc: never publish it.

A build picks up where the last one stopped: steps 2-4 are skipped when they finished before from the same game
program, tools, config and recompiler (<build dir>/sources.stamp), and the compiler only builds what is missing or
changed. --clean starts over.

Progress lines start with "@@" (the launcher shows them): "@@step <n>/<total> <text>", "@@done <program path>" and
"@@error <text>". Everything else is tool output. Needs Python 3.9+, CMake 3.21+ and a C++20 compiler (GCC 13+, Clang
17+ or Visual Studio 2022); Ninja is used when it is installed. On Windows the release carries its own (deps/toolchain:
llvm-mingw, CMake, Ninja, Python; tools/release/fetch_toolchain.py), and that is used whenever it is there.
"""
import argparse
import glob
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import android  # noqa: E402  (tools/setup/android.py)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
PS2RECOMP = os.path.join(ROOT, "PS2Recomp")
FFMPEG_DIR = os.path.join(ROOT, "deps", "ffmpeg")
TOOLCHAIN = os.path.join(ROOT, "deps", "toolchain")
RUNTIME = os.path.join(PS2RECOMP, "ps2xRuntime")
RUNNER = os.path.join(RUNTIME, "src", "runner")
RECOMP_OUT = os.path.join(ROOT, "recomp", "output")
VU1_OUT = os.path.join(RUNTIME, "src", "lib", "vu", "programs")
ELF_NAME = "SLPM_659.67"
ELF_SHA1 = "d4420963b378733bc4dce6e144921c67724ffbc1"  # SLPM_659.67 of SLPM-65967 (launcher/data/slpm_65967.sha1)
WINDOWS = os.name == "nt"
EXE = ".exe" if WINDOWS else ""
# The release's own compiler on Windows (Clang for MinGW-w64), used like GCC or Clang elsewhere.
BUNDLED = WINDOWS and os.path.isfile(os.path.join(TOOLCHAIN, "llvm-mingw", "bin", "clang++.exe"))
CMAKE = "cmake"
STEPS = 6


def step(n, text):
    print(f"@@step {n}/{STEPS} {text}", flush=True)


def fail(text):
    print(f"@@error {text}", flush=True)
    sys.exit(1)


def run(cmd, cwd=None, env=None):
    print("$ " + " ".join(f'"{c}"' if " " in c else c for c in cmd), flush=True)
    r = subprocess.run(cmd, cwd=cwd, env=env)
    if r.returncode != 0:
        fail(f"{os.path.basename(cmd[0])} failed (exit {r.returncode})")


def py(script, *args):
    # -X utf8: UTF-8 files whatever the system's code page (-I would ignore PYTHONUTF8 on older Pythons).
    run([sys.executable, "-P" if sys.version_info >= (3, 11) else "-I", "-X", "utf8", os.path.join(ROOT, "tools", script), *args],
        cwd=ROOT)


def sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def place(src, dst):
    """Puts src at dst: a symbolic link where the system allows one, else a copy (only when it changed)."""
    if os.path.lexists(dst):
        if not WINDOWS and os.path.islink(dst) and os.readlink(dst) == src:
            return
        if WINDOWS and os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(src):
            with open(src, "rb") as a, open(dst, "rb") as b:
                if a.read() == b.read():
                    return
        os.remove(dst)
    if WINDOWS:
        shutil.copy2(src, dst)
    else:
        os.symlink(src, dst)


def remove_placed(directory, source_dirs):
    """Removes what an earlier run placed in directory from source_dirs (links or copies)."""
    for entry in os.listdir(directory):
        p = os.path.join(directory, entry)
        if os.path.islink(p):
            target = os.readlink(p)
            if any(target.startswith(s + os.sep) for s in source_dirs):
                os.remove(p)
        elif WINDOWS and any(os.path.exists(os.path.join(s, entry)) for s in source_dirs):
            os.remove(p)


def fix_future_times(dirs):
    """Dates any file in dirs that is in the future to now.

    A zip stores times without a time zone, so files of a bundle made where the clock reads later (CI runs on UTC)
    unpack dated in the future west of it. CMake's outputs are then always older than its inputs, and Ninja re-runs
    CMake for ever.
    """
    now = time.time()
    fixed = 0
    for d in dirs:
        for dirpath, _, filenames in os.walk(d):
            for name in filenames:
                p = os.path.join(dirpath, name)
                try:
                    if os.lstat(p).st_mtime > now + 60:
                        os.utime(p, (now, now))
                        fixed += 1
                except OSError:
                    pass
    if fixed:
        print(f"{fixed} files were dated in the future (the archive's time zone); dated now", flush=True)


def sources_key(elf_sha1, recomp):
    """What steps 2-4 are made from: the game program, the tools and config, the hand-written overrides and the
    recompiler. Their outputs (overrides/clean, overrides/native_auto, recomp/) are not part of it."""
    h = hashlib.sha1()
    h.update(elf_sha1.encode())
    h.update(open(os.path.abspath(__file__), "rb").read())
    st = os.stat(recomp)
    h.update(f"{os.path.basename(recomp)} {st.st_size} {int(st.st_mtime)}".encode())
    entries = []
    for top in ("tools", "config"):
        for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, top)):
            dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
            entries += [os.path.join(dirpath, n) for n in filenames]
    entries += [p for p in glob.glob(os.path.join(ROOT, "overrides", "*")) if os.path.isfile(p)]
    entries.append(os.path.join(ROOT, "docs", "function-census.csv"))
    for p in sorted(entries):
        if os.path.isfile(p):
            st = os.stat(p)
            h.update(f"{os.path.relpath(p, ROOT)} {st.st_size} {int(st.st_mtime)}\n".encode())
    return h.hexdigest()


def sources_present():
    return bool(glob.glob(os.path.join(RECOMP_OUT, "*.cpp")) and glob.glob(os.path.join(VU1_OUT, "vu1_*.cpp"))
                and os.path.isdir(os.path.join(ROOT, "overrides", "native_auto"))
                and os.path.exists(os.path.join(RUNTIME, "src", "clean")))


def fetchcontent_args():
    args = []
    for src in sorted(glob.glob(os.path.join(ROOT, "deps", "fetchcontent", "*-src"))):
        name = os.path.basename(src)[:-4].upper()
        args.append(f"-DFETCHCONTENT_SOURCE_DIR_{name}={src}")
    raylib = os.path.join(ROOT, "deps", "raylib")
    if os.path.isdir(raylib):
        args.append(f"-DFETCHCONTENT_SOURCE_DIR_RAYLIB={raylib}")
    return args


# What CMake's FetchContent needs (PS2Recomp's CMakeLists): the runtime's sources, and the recompiler's when it is built.
RUNTIME_SOURCES = ("sdl3", "stb", "imgui", "zstd")
RECOMP_SOURCES = ("elfio", "toml11", "fmt", "libdwarf", "rabbitizer")


def check_sources(env, build_recomp):
    """Fails with a clear message when a source CMake needs is neither in deps/fetchcontent nor downloadable (no Git):
    otherwise CMake stops deep inside FetchContent with GIT_EXECUTABLE-NOTFOUND."""
    names = RUNTIME_SOURCES + (RECOMP_SOURCES if build_recomp else ())
    have = {os.path.basename(p)[:-4].lower() for p in glob.glob(os.path.join(ROOT, "deps", "fetchcontent", "*-src"))}
    missing = [n for n in names if n not in have]
    if missing and not shutil.which("git", path=env.get("PATH")):
        fail("The build needs these third-party sources, which are not in deps/fetchcontent: " + ", ".join(missing)
             + ". CMake would download them with Git, which is not installed. Download the full release again "
             "(it carries them), or install Git (https://git-scm.com) and build again.")


def configure(build_dir, env, ffmpeg, build_recomp):
    cmd = ["cmake", "-S", PS2RECOMP, "-B", build_dir, f"-DPS2X_BUILD_RECOMP={'ON' if build_recomp else 'OFF'}",
           "-DPS2X_BUILD_ANALYZER=OFF", "-DPS2X_BUILD_TEST=OFF", "-DPS2X_BUILD_STUDIO=OFF",
           "-DPS2X_HOST_BACKEND=sdl3", f"-DPS2X_ENABLE_FFMPEG={'ON' if ffmpeg else 'OFF'}",
           "-DPS2X_GLOB_CONFIGURE_DEPENDS=OFF",  # configure() runs again after the files are placed
           # Per-frame debug lines and a check in every recompiled function call: they cost speed, most of all on
           # Windows, where the console window shown for them held the game back. PS2X_LOG_FILE still takes a log.
           "-DPS2X_ENABLE_AGRESSIVE_LOGS=OFF", "-DPS2X_SHOW_WINDOWS_CONSOLE=OFF"]
    if ffmpeg and WINDOWS and os.path.isdir(os.path.join(FFMPEG_DIR, "include")):
        cmd.append("-DPS2X_FFMPEG_DIR=" + FFMPEG_DIR.replace("\\", "/"))
    fresh = not os.path.exists(os.path.join(build_dir, "CMakeCache.txt"))
    ninja = shutil.which("ninja", path=env.get("PATH"))
    if fresh and ninja:
        cmd += ["-G", "Ninja"]
    if BUNDLED:
        # As below, plus a self-contained program: libc++ and winpthreads linked in, so only FFmpeg's DLLs go with it.
        if fresh:
            cmd += ["-DCMAKE_C_COMPILER=clang", "-DCMAKE_CXX_COMPILER=clang++"]
        cmd += ["-DCMAKE_BUILD_TYPE=RelWithDebInfo",
                "-DCMAKE_C_FLAGS=-march=x86-64-v3", "-DCMAKE_CXX_FLAGS=-march=x86-64-v3",
                "-DCMAKE_C_FLAGS_RELWITHDEBINFO=-O2 -g0 -DNDEBUG", "-DCMAKE_CXX_FLAGS_RELWITHDEBINFO=-O2 -g0 -DNDEBUG",
                "-DCMAKE_EXE_LINKER_FLAGS=-static"]
    elif WINDOWS:
        cmd += ["-A", "x64"] if not ninja and fresh else []
    else:
        # RelWithDebInfo without line tables: the Release configuration adds link-time optimisation, which takes
        # half an hour and gigabytes of memory for the recompiled code. -march=x86-64-v3 (AVX2) is what the runtime's
        # SSE4.1 intrinsics need with GCC and Clang, as /arch:AVX2 does with MSVC.
        cmd += ["-DCMAKE_BUILD_TYPE=RelWithDebInfo", "-DCMAKE_BUILD_RPATH=$ORIGIN",
                "-DCMAKE_C_FLAGS=-march=x86-64-v3", "-DCMAKE_CXX_FLAGS=-march=x86-64-v3",
                "-DCMAKE_C_FLAGS_RELWITHDEBINFO=-O2 -g0 -DNDEBUG", "-DCMAKE_CXX_FLAGS_RELWITHDEBINFO=-O2 -g0 -DNDEBUG"]
    run([CMAKE] + cmd[1:] + fetchcontent_args(), env=env)


def build(build_dir, target, jobs, env):
    cmd = [CMAKE, "--build", build_dir, "--target", target, "--parallel", str(jobs)]
    if WINDOWS and not BUNDLED:
        cmd += ["--config", "RelWithDebInfo"]
    run(cmd, env=env)


def find_program(build_dir, name):
    for p in glob.glob(os.path.join(build_dir, "**", name + EXE), recursive=True):
        if os.path.isfile(p):
            return p
    return None


def make_sources(local_elf, recomp):
    """Steps 2-4: the C++ made from the game, placed in the runtime's source tree."""
    step(2, "Recompiling the game's code to C++")
    toml_in = os.path.join(ROOT, "config", "SLPM_659.67.final.toml")
    toml_out = os.path.join(ROOT, "recomp", "SLPM_659.67.build.toml")
    text = open(toml_in, encoding="utf-8").read()
    def setting(name, value):
        nonlocal text
        text, n = re.subn(rf'^{name} = .*$', lambda _: f'{name} = "{value}"', text, count=1, flags=re.M)
        if n != 1:
            fail(f"{toml_in}: no {name} line")
    setting("input", local_elf.replace("\\", "/"))
    setting("ghidra_output", os.path.join(ROOT, "config", "SLPM_659.67_functions.final.csv").replace("\\", "/"))
    setting("output", RECOMP_OUT.replace("\\", "/") + "/")
    os.makedirs(os.path.dirname(toml_out), exist_ok=True)
    open(toml_out, "w", encoding="utf-8").write(text)
    os.makedirs(RUNNER, exist_ok=True)
    remove_placed(RUNNER, [RECOMP_OUT, os.path.join(ROOT, "overrides")])
    shutil.rmtree(RECOMP_OUT, ignore_errors=True)
    os.makedirs(RECOMP_OUT)
    with open(os.path.join(ROOT, "recomp", "recomp.log"), "w", encoding="utf-8") as log:
        r = subprocess.run([recomp, toml_out], cwd=os.path.join(ROOT, "recomp"), stdout=log, stderr=subprocess.STDOUT)
    if r.returncode != 0:
        fail(f"ps2_recomp failed (exit {r.returncode}); see recomp/recomp.log")
    py("patch_idle_loops.py", RECOMP_OUT)
    generated = glob.glob(os.path.join(RECOMP_OUT, "*.cpp"))
    print(f"{len(generated)} files generated", flush=True)

    step(3, "Making native versions of the game's functions")
    for f in generated:
        place(f, os.path.join(RUNNER, os.path.basename(f)))
    for h in ("ps2_recompiled_functions.h", "ps2_recompiled_stubs.h"):
        place(os.path.join(RECOMP_OUT, h), os.path.join(RUNTIME, "include", h))
    # docs/function-census.csv (committed) is the census leaves.py starts from, as in a development regen.
    py("native/leaves.py")
    clean_link = os.path.join(RUNTIME, "src", "clean")
    if WINDOWS:
        shutil.rmtree(clean_link, ignore_errors=True)
        shutil.copytree(os.path.join(ROOT, "overrides", "clean"), clean_link)
    else:
        if os.path.lexists(clean_link):
            os.remove(clean_link)
        os.symlink(os.path.join(ROOT, "overrides", "clean"), clean_link)
    py("native/lift.py")
    for f in glob.glob(os.path.join(ROOT, "overrides", "*.cpp")) + glob.glob(os.path.join(ROOT, "overrides", "*.h")):
        place(f, os.path.join(RUNNER, os.path.basename(f)))
    for f in glob.glob(os.path.join(ROOT, "overrides", "native_auto", "*")):
        place(f, os.path.join(RUNNER, os.path.basename(f)))

    step(4, "Translating the game's VU1 microcode")
    py("vu1/lift_all.py", local_elf, VU1_OUT)


def android_ffmpeg(ndk, jobs):
    """The movies' decoder for Android: deps/ffmpeg-android (the release carries it), else built here when this
    system can (FFmpeg's configure needs a POSIX shell and make). None: the movies are skipped."""
    d = os.path.join(ROOT, "deps", "ffmpeg-android")
    if os.path.isfile(os.path.join(d, "lib", "libavcodec.a")):
        return d
    if WINDOWS or not shutil.which("make"):
        print("no FFmpeg for Android (deps/ffmpeg-android): the game's movies will be skipped on the phone", flush=True)
        return None
    cmd = [sys.executable, os.path.join(ROOT, "tools", "release", "build_ffmpeg.py"), "--android", ndk, "--jobs", str(jobs)]
    tarball = os.path.join(ROOT, "deps", "ffmpeg", "src", "ffmpeg-7.1.tar.xz")
    if os.path.isfile(tarball):
        cmd += ["--tarball", tarball]
    run(cmd)
    return d


def configure_android(build_dir, env, ndk, ffmpeg_dir):
    """The cross-compile for Android: the same sources, the NDK's compiler, SDL3 as the app's shared library."""
    check_sources(env, build_recomp=False)
    ffmpeg = [f"-DPS2X_ENABLE_FFMPEG=ON", f"-DPS2X_FFMPEG_DIR={ffmpeg_dir}".replace("\\", "/")] if ffmpeg_dir else ["-DPS2X_ENABLE_FFMPEG=OFF"]
    cmd = [CMAKE, "-S", PS2RECOMP, "-B", build_dir] + android.cmake_args(ndk) + ffmpeg + [
        "-DPS2X_BUILD_RECOMP=OFF", "-DPS2X_BUILD_ANALYZER=OFF", "-DPS2X_BUILD_TEST=OFF", "-DPS2X_BUILD_STUDIO=OFF",
        "-DPS2X_HOST_BACKEND=sdl3", "-DPS2X_GLOB_CONFIGURE_DEPENDS=OFF",
        "-DPS2X_ENABLE_AGRESSIVE_LOGS=OFF", "-DCMAKE_BUILD_TYPE=RelWithDebInfo",
        "-DCMAKE_C_FLAGS_RELWITHDEBINFO=-O2 -g0 -DNDEBUG", "-DCMAKE_CXX_FLAGS_RELWITHDEBINFO=-O2 -g0 -DNDEBUG"]
    if not os.path.exists(os.path.join(build_dir, "CMakeCache.txt")):
        if shutil.which("ninja", path=env.get("PATH")):
            cmd += ["-G", "Ninja"]
        elif WINDOWS:
            fail("The Android build needs Ninja (the release carries it in deps/toolchain)")
        else:
            cmd += ["-G", "Unix Makefiles"]
    run(cmd + fetchcontent_args(), env=env)


def android_finish(build_dir, ndk, elf, out, lang_dir, language, t0):
    """Step 6 for Android: the stripped library and the disc's files in one file for the phone."""
    step(6, "Packing the game file for the phone")
    lib = None
    for p in glob.glob(os.path.join(build_dir, "**", android.LIBRARY), recursive=True):
        lib = p
    if not lib:
        fail(f"{android.LIBRARY} was not built")
    staging = os.path.join(build_dir, "package")
    os.makedirs(staging, exist_ok=True)
    stripped = os.path.join(staging, android.LIBRARY)
    strip = android.strip_tool(ndk)
    if strip:
        run([strip, "--strip-unneeded", "-o", stripped, lib])
    else:
        shutil.copy2(lib, stripped)
    out = os.path.abspath(out)
    dest = os.path.join(out, "sfc-android.sfcgame")
    m = android.pack(stripped, os.path.dirname(elf), dest, lang_dir, language)
    print(f"{m['files']} files, {m['bytes'] // 1000000} MB; language {m['language']}", flush=True)
    print(f"built in {int(time.time() - t0) // 60} min", flush=True)
    print(f"@@done {dest}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--elf", required=True, help=f"the game's {ELF_NAME} (in the disc folder)")
    ap.add_argument("--target", choices=["native", "android-arm64"], default="native",
                    help="native: this computer (default); android-arm64: the game file for an Android phone")
    ap.add_argument("--out", help="where the finished program goes (default: game/, or game-android/ for Android)")
    ap.add_argument("--build-dir", help="default: build/game, or build/game-android-arm64 for Android")
    ap.add_argument("--lang", help="Android: the language folder whose builds go along (the launcher's)")
    ap.add_argument("--language", help="Android: the language the phone starts in (default: ja, the original Japanese)")
    ap.add_argument("--reuse-sources", action="store_true",
                    help="Android, for development: use the C++ already placed in PS2Recomp (tools/regen.sh's) as it is")
    ap.add_argument("--recomp", help="a prebuilt ps2_recomp (the release has one in bin/)")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--skip-elf-check", action="store_true", help="build from a different revision of the ELF")
    ap.add_argument("--clean", action="store_true", help="redo every step instead of continuing the last build")
    a = ap.parse_args()
    t0 = time.time()
    to_android = a.target == "android-arm64"
    if not a.out:
        a.out = os.path.join(ROOT, "game-android" if to_android else "game")
    if not a.build_dir:
        a.build_dir = os.path.join(ROOT, "build", "game-android-arm64" if to_android else "game")
    if os.environ.get("SFC_LAUNCHER") and hasattr(os, "setpgrp"):
        os.setpgrp()  # the launcher's Cancel kills this process group: CMake, Ninja and the compilers with it
    # The scripts it starts read and write UTF-8 files. They say so in their open() calls, and this keeps any that do
    # not from using the system's code page (cp1252 and the like on Windows: "'charmap' codec can't decode").
    os.environ["PYTHONUTF8"] = "1"

    elf = os.path.abspath(a.elf)
    if not os.path.isfile(elf):
        fail(f"{elf} not found")
    elf_sha1 = sha1(elf)
    if not a.skip_elf_check and elf_sha1 != ELF_SHA1:
        fail(f"{elf} is not the SLPM-65967 game program this build expects (SHA-1 {ELF_SHA1})")
    env = dict(os.environ)
    if BUNDLED:
        tools = [os.path.join(TOOLCHAIN, "llvm-mingw", "bin"), os.path.join(TOOLCHAIN, "cmake", "bin"),
                 os.path.join(TOOLCHAIN, "ninja")]
        env["PATH"] = os.pathsep.join(tools + [env.get("PATH", "")])
        env.pop("CC", None)
        env.pop("CXX", None)
        print(f"using the bundled toolchain in {TOOLCHAIN}", flush=True)
    global CMAKE
    CMAKE = shutil.which("cmake", path=env.get("PATH"))  # by full path: Windows looks up programs in our own PATH
    if not CMAKE:
        fail("cmake is not installed (see the README's build requirements)")
    if not to_android and platform.machine().lower() not in ("x86_64", "amd64"):
        fail("the runtime needs an x86-64 processor with AVX2")
    ndk = None
    if to_android:
        ndk = android.find_ndk()
        if not ndk:
            fail("The Android NDK is not installed (tools/setup/android.py install-ndk downloads it).")
        print(f"using the Android NDK in {ndk}", flush=True)

    # The scripts read the ELF from iso/ (tools/native/leaf.py, tools/fill_gaps.py).
    os.makedirs(os.path.join(ROOT, "iso"), exist_ok=True)
    local_elf = os.path.join(ROOT, "iso", ELF_NAME)
    if not os.path.exists(local_elf) or sha1(local_elf) != sha1(elf):
        shutil.copy2(elf, local_elf)

    # Movies need FFmpeg: deps/ffmpeg, the release's own LGPL build (tools/release/build_ffmpeg.py). Without it, on
    # Windows CMake downloads a prebuilt one and elsewhere the system's development packages are used (libavcodec-dev
    # libavformat-dev libswscale-dev libswresample-dev or the like). With neither, the movies are skipped.
    ffmpeg_pc = os.path.join(FFMPEG_DIR, "lib", "pkgconfig")
    if os.path.isdir(ffmpeg_pc):
        env["PKG_CONFIG_PATH"] = ffmpeg_pc + (os.pathsep + env["PKG_CONFIG_PATH"] if env.get("PKG_CONFIG_PATH") else "")
    ffmpeg = WINDOWS or (shutil.which("pkg-config") is not None and subprocess.run(
        ["pkg-config", "--exists", "libavcodec", "libavformat", "libavutil", "libswscale", "libswresample"], env=env).returncode == 0)
    if not ffmpeg:
        print("FFmpeg development files not found: the game's movies will be skipped", flush=True)
    build_dir = os.path.abspath(a.build_dir)
    fix_future_times([os.path.join(ROOT, d) for d in ("PS2Recomp", "deps", "tools", "config", "overrides", "docs")])
    # The sources are shared by both targets (they are placed in PS2Recomp's tree): one stamp, in the desktop build.
    host_build_dir = os.path.join(ROOT, "build", "game") if to_android else build_dir
    stamp = os.path.join(host_build_dir, "sources.stamp")
    if a.clean:
        shutil.rmtree(build_dir, ignore_errors=True)
        if os.path.exists(stamp):
            os.remove(stamp)

    if to_android and a.reuse_sources:
        if not sources_present():
            fail("--reuse-sources: no recompiled sources in PS2Recomp (run tools/regen.sh or a normal build first)")
        step(5, "Compiling for Android, 64-bit ARM (this takes a while)")
        configure_android(build_dir, env, ndk, android_ffmpeg(ndk, a.jobs))
        build(build_dir, "ps2EntryRunner", a.jobs, env)
        return android_finish(build_dir, ndk, elf, a.out, a.lang, a.language, t0)

    step(1, "Configuring the build")
    recomp = a.recomp or (os.path.join(ROOT, "bin", "ps2_recomp" + EXE) if os.path.isfile(os.path.join(ROOT, "bin", "ps2_recomp" + EXE)) else None)
    if not recomp and os.path.isdir(os.path.join(ROOT, "bin")):
        print(f"bin/ps2_recomp{EXE} is missing (an antivirus may have removed it): building the recompiler from source "
              "instead, which takes a few minutes more", flush=True)
    check_sources(env, build_recomp=not recomp)
    configure(host_build_dir, env, ffmpeg, build_recomp=not recomp)
    if not recomp:
        build(host_build_dir, "ps2_recomp", a.jobs, env)
        recomp = find_program(host_build_dir, "ps2_recomp")
        if not recomp:
            fail("ps2_recomp was not built")

    key = sources_key(elf_sha1, recomp)
    if os.path.exists(stamp) and open(stamp, encoding="utf-8").read().strip() == key and sources_present():
        print("steps 2-4 were done before from the same files: continuing with the compile", flush=True)
    else:
        if os.path.exists(stamp):
            os.remove(stamp)
        make_sources(local_elf, recomp)
        os.makedirs(host_build_dir, exist_ok=True)
        with open(stamp, "w", encoding="utf-8") as f:
            f.write(key + "\n")

    if to_android:
        step(5, "Compiling for Android, 64-bit ARM (this takes a while)")
        configure_android(build_dir, env, ndk, android_ffmpeg(ndk, a.jobs))
        build(build_dir, "ps2EntryRunner", a.jobs, env)
        return android_finish(build_dir, ndk, elf, a.out, a.lang, a.language, t0)

    step(5, "Compiling (this takes a while)")
    configure(build_dir, env, ffmpeg, build_recomp=not a.recomp and not os.path.isfile(os.path.join(ROOT, "bin", "ps2_recomp" + EXE)))  # again: the lifted files are listed while configuring
    build(build_dir, "ps2EntryRunner", a.jobs, env)
    program = find_program(build_dir, "ps2EntryRunner")
    if not program:
        fail("ps2EntryRunner was not built")

    step(6, "Installing")
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    dest = os.path.join(out, "sfc-game" + EXE)
    shutil.copy2(program, dest)
    for lib in glob.glob(os.path.join(os.path.dirname(program), "*.dll")):
        shutil.copy2(lib, out)
    icon = os.path.join(ROOT, "launcher", "data", "icon.bmp")  # the window icon (the host loads it if present)
    if os.path.isfile(icon):
        shutil.copy2(icon, os.path.join(out, "icon.bmp"))
    if ffmpeg and not WINDOWS and os.path.isdir(ffmpeg_pc):
        libdir = os.path.join(FFMPEG_DIR, "lib")
        for lib in glob.glob(os.path.join(libdir, "lib*.so*")) + glob.glob(os.path.join(libdir, "lib*.dylib")):
            shutil.copy2(lib, out, follow_symlinks=False)
    print(f"built in {int(time.time() - t0) // 60} min", flush=True)
    print(f"@@done {dest}", flush=True)


if __name__ == "__main__":
    main()
