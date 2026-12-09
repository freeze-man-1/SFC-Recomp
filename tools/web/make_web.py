#!/usr/bin/env python3
"""Make the web version of the game on this machine, from the game already built from the player's own disc.

The launcher's "Make web version" runs this after the game is built (tools/setup/build_game.py places the C++ made
from the player's disc in PS2Recomp's source tree; this compiles that tree once more, for the browser, with
Emscripten). Like the native game, the result holds code made from the game: it stays on this computer and is only
ever served from 127.0.0.1 (tools/web/serve.py). Never publish it.

Usage:
  make_web.py check            prints "@@done <emcc>" when Emscripten is found, else "@@error ..." (exit 2)
  make_web.py install-emsdk    downloads Emscripten's SDK into deps/emsdk (git and about 1 GB; the player asked)
  make_web.py build            compiles; "@@done <site folder>" at the end

Emscripten is looked for in PS2X_EMSDK or EMSDK, deps/emsdk (what install-emsdk makes), then on PATH. The build
itself is tools/web/build_web.sh, so it needs bash (Linux and macOS have it; on Windows, Git for Windows' bash).
Progress lines start with "@@", as in build_game.py.
"""
import glob
import os
import shutil
import subprocess
import sys
import tarfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RUNTIME = os.path.join(ROOT, "PS2Recomp", "ps2xRuntime")
SITE = os.path.join(ROOT, "PS2Recomp", "out", "web", "site")
EMSDK_LOCAL = os.path.join(ROOT, "deps", "emsdk")
EMSDK_VERSION = "3.1.69"  # what the web build is tested with
WINDOWS = os.name == "nt"


def say(kind, text):
    print(f"@@{kind} {text}", flush=True)


def fail(text, code=1):
    say("error", text)
    sys.exit(code)


def emsdk_dirs():
    for d in (os.environ.get("PS2X_EMSDK"), os.environ.get("EMSDK"), EMSDK_LOCAL):
        if d and os.path.isdir(os.path.join(d, "upstream", "emscripten")):
            yield d


def tool_env():
    """PATH with Emscripten's tools first, when they come from an emsdk folder."""
    env = dict(os.environ)
    for d in emsdk_dirs():
        extra = [os.path.join(d, "upstream", "emscripten"), os.path.join(d, "upstream", "bin")]
        nodes = sorted(glob.glob(os.path.join(d, "node", "*", "bin")))
        extra += nodes[-1:]
        env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
        env["EMSDK"] = d
        break
    return env


def find_emcc(env):
    return shutil.which("emcc.bat" if WINDOWS else "emcc", path=env.get("PATH")) or shutil.which("emcc", path=env.get("PATH"))


def find_bash():
    if not WINDOWS:
        return shutil.which("bash")
    for p in (shutil.which("bash"),
              os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "bin", "bash.exe"),
              os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Git", "bin", "bash.exe")):
        if p and os.path.isfile(p) and "system32" not in p.lower():  # System32\bash.exe is WSL, a different machine
            return p
    return None


def sources_present():
    return bool(glob.glob(os.path.join(RUNTIME, "src", "runner", "*.cpp"))
                and glob.glob(os.path.join(RUNTIME, "src", "lib", "vu", "programs", "vu1_*.cpp")))


def check():
    env = tool_env()
    emcc = find_emcc(env)
    if not emcc:
        fail("Emscripten (the compiler for the browser) is not installed.", 2)
    if not find_bash():
        fail("The web build needs bash. On Windows, install Git for Windows (git-scm.com), then try again.", 2)
    say("done", emcc)


def install_emsdk():
    git = shutil.which("git")
    if not git:
        fail("Installing Emscripten needs git (git-scm.com). Or install Emscripten yourself and set EMSDK.")
    say("step", f"1/2 Downloading Emscripten's SDK to {EMSDK_LOCAL}")
    if not os.path.isdir(os.path.join(EMSDK_LOCAL, ".git")):
        os.makedirs(os.path.dirname(EMSDK_LOCAL), exist_ok=True)
        r = subprocess.run([git, "clone", "--depth", "1", "https://github.com/emscripten-core/emsdk.git", EMSDK_LOCAL])
        if r.returncode:
            fail(f"git clone failed (exit {r.returncode})")
    say("step", f"2/2 Installing Emscripten {EMSDK_VERSION} (about 1 GB)")
    tool = [os.path.join(EMSDK_LOCAL, "emsdk.bat")] if WINDOWS else [os.path.join(EMSDK_LOCAL, "emsdk")]
    for args in (["install", EMSDK_VERSION], ["activate", EMSDK_VERSION]):
        r = subprocess.run(tool + args, cwd=EMSDK_LOCAL)
        if r.returncode:
            fail(f"emsdk {args[0]} failed (exit {r.returncode})")
    say("done", EMSDK_LOCAL)


def ffmpeg_source(env):
    """deps/ffmpeg-src in a checkout; in the release, the source tarball that comes with deps/ffmpeg."""
    if os.path.isfile(os.path.join(ROOT, "deps", "ffmpeg-src", "configure")):
        return
    tars = sorted(glob.glob(os.path.join(ROOT, "deps", "ffmpeg", "src", "ffmpeg-*.tar.*")))
    if not tars:
        print("no FFmpeg source: the web version's movies will be skipped", flush=True)
        env["PS2X_WEB_FFMPEG"] = "0"
        return
    dst = os.path.join(ROOT, "PS2Recomp", "out", "web", "ffmpeg-src")
    if not os.path.isfile(os.path.join(dst, "configure")):
        tmp = dst + ".tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        with tarfile.open(tars[-1]) as t:
            t.extractall(tmp, filter="data") if hasattr(tarfile, "data_filter") else t.extractall(tmp)
        (inner,) = [os.path.join(tmp, d) for d in os.listdir(tmp)]
        shutil.rmtree(dst, ignore_errors=True)
        os.replace(inner, dst)
        shutil.rmtree(tmp, ignore_errors=True)
    env["PS2X_WEB_FFMPEG_SRC"] = dst


def build():
    if os.environ.get("SFC_LAUNCHER") and hasattr(os, "setpgrp"):
        os.setpgrp()  # the launcher's Cancel kills this process group
    if not sources_present():
        fail("Build the game first (step 2): the web version is compiled from the same code.")
    env = tool_env()
    if not find_emcc(env):
        fail("Emscripten (the compiler for the browser) is not installed.", 2)
    bash = find_bash()
    if not bash:
        fail("The web build needs bash. On Windows, install Git for Windows (git-scm.com), then try again.", 2)
    prebuilt = os.path.isfile(os.path.join(ROOT, "deps", "ffmpeg-wasm", "lib", "libavcodec.a"))
    if WINDOWS and not prebuilt:
        # The release carries the decoder already built (deps/ffmpeg-wasm); building it here would need make,
        # which Git's bash does not have.
        print("no prebuilt FFmpeg for the browser (deps/ffmpeg-wasm): the web version's movies will be skipped", flush=True)
        env.setdefault("PS2X_WEB_FFMPEG", "0")
    env.setdefault("PS2X_JOBS", str(max(1, (os.cpu_count() or 2) - 1)))
    say("step", "1/2 Preparing the movie decoder")
    if not prebuilt and env.get("PS2X_WEB_FFMPEG") != "0":
        ffmpeg_source(env)
    say("step", "2/2 Compiling the game for the browser")
    script = os.path.join(ROOT, "tools", "web", "build_web.sh")
    r = subprocess.run([bash, script.replace("\\", "/") if WINDOWS else script, "all"], cwd=ROOT, env=env)
    if r.returncode or not os.path.isfile(os.path.join(SITE, "ps2EntryRunner.wasm")):
        fail(f"The web build failed (exit {r.returncode}); see the log.")
    say("done", SITE)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    {"check": check, "install-emsdk": install_emsdk, "build": build}.get(cmd, lambda: fail(__doc__.strip(), 2))()


if __name__ == "__main__":
    main()
