#!/usr/bin/env python3
"""Build the small LGPL FFmpeg the game's movies need, and install it to deps/ffmpeg.

Usage: build_ffmpeg.py [--out DIR] [--tarball FILE] [--work DIR] [--jobs N] [--windows | --android NDK]

The movies are MPEG-2 video in MPEG program streams, so only the MPEG-1/2 video decoder, its parser, the PS demuxer,
the file protocol, libswscale and libswresample are built. Nothing GPL or non-free is enabled (configure's default is
LGPL 2.1 or later) and no outside library is linked (--disable-autodetect).

  DIR/include, DIR/lib (Linux: lib*.so*; Windows: lib*.dll.a), DIR/bin (Windows: *.dll)
  DIR/lib/pkgconfig/*.pc       prefix=${pcfiledir}/../.. so the folder can be moved
  DIR/LICENSE.md, COPYING.LGPLv2.1, BUILD.txt   FFmpeg's license, and how this copy was built
  DIR/src/ffmpeg-<ver>.tar.xz  the exact source it was built from (the LGPL asks for it to go with the libraries)

On Linux it needs a C compiler and make. On Windows it builds with llvm-mingw, the compiler the release carries
(deps/toolchain, from tools/release/fetch_toolchain.py; otherwise llvm-mingw's bin folder must be on PATH), under
MSYS2's bash and make. SFC_BASH names MSYS2's bash.exe when the first one on PATH is not it. --windows cross-builds the
Windows libraries on Linux, with llvm-mingw's bin folder on PATH.

--android NDK cross-builds static libraries (DIR/lib/lib*.a, position-independent) for 64-bit ARM Android with that
Android NDK, into deps/ffmpeg-android by default; the Android game library links them in
(tools/setup/build_game.py --target android-arm64). It needs make and a POSIX shell (Linux or macOS).
"""
import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
VERSION = "7.1"
TARBALL = f"ffmpeg-{VERSION}.tar.xz"
URL = f"https://ffmpeg.org/releases/{TARBALL}"
SHA256 = "40973d44970dbc83ef302b0609f2e74982be2d85916dd2ee7472d30678a7abe6"
WINDOWS = platform.system() == "Windows"
TOOLCHAIN_BIN = os.path.join(ROOT, "deps", "toolchain", "llvm-mingw", "bin")
# Clang for MinGW-w64: DLLs in bin/, import libraries (lib*.dll.a) in lib/. -static links compiler-rt and winpthreads
# into the DLLs, so they need nothing but Windows itself.
MINGW_FLAGS = ["--target-os=mingw32", "--arch=x86_64", "--ar=llvm-ar", "--nm=llvm-nm", "--ranlib=llvm-ranlib",
               "--strip=llvm-strip", "--extra-ldflags=-static"]

FLAGS = [
    "--enable-shared", "--disable-static",
    "--disable-programs", "--disable-doc", "--disable-x86asm", "--disable-autodetect", "--disable-network",
    "--disable-avdevice", "--disable-avfilter",
    "--disable-everything",
    "--enable-decoder=mpeg2video,mpeg1video", "--enable-parser=mpegvideo", "--enable-demuxer=mpegps",
    "--enable-protocol=file", "--enable-swscale", "--enable-swresample",
]
LIBS = ("avcodec", "avformat", "avutil", "swscale", "swresample")
ANDROID_API = 26  # the Android app's minSdk (tools/setup/android.py API_LEVEL)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(dest):
    if os.path.isfile(dest) and sha256(dest) == SHA256:
        return
    print(f"downloading {URL}", flush=True)
    part = dest + ".part"
    with urllib.request.urlopen(URL) as r, open(part, "wb") as f:
        shutil.copyfileobj(r, f)
    if sha256(part) != SHA256:
        os.remove(part)
        sys.exit(f"{URL}: SHA-256 is not {SHA256}")
    os.replace(part, dest)


def posix(path):
    """A path MSYS2's bash and FFmpeg's configure both read (C:/x/y)."""
    return path.replace("\\", "/")


def find_bash():
    """MSYS2's bash. Windows looks in System32 before PATH, where bash.exe is WSL's launcher."""
    if os.environ.get('SFC_BASH'):
        return os.environ['SFC_BASH']
    system32 = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'System32').lower()
    for d in os.environ.get('PATH', '').split(os.pathsep):
        p = os.path.join(d, 'bash.exe')
        if os.path.isfile(p) and not os.path.abspath(p).lower().startswith(system32):
            return p
    sys.exit("MSYS2's bash.exe was not found (set SFC_BASH to its path)")


def run(cmd, cwd, env=None):
    print("+ " + " ".join(cmd), flush=True)
    if subprocess.run(cmd, cwd=cwd, env=env).returncode != 0:
        sys.exit(f"failed: {' '.join(cmd)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", help="default: deps/ffmpeg (deps/ffmpeg-android with --android)")
    ap.add_argument("--tarball", help=f"a downloaded {TARBALL} (checked against its SHA-256)")
    ap.add_argument("--work", help="default: build/ffmpeg (build/ffmpeg-android with --android)")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--windows", action="store_true", help="cross-build for Windows (on Linux, llvm-mingw on PATH)")
    ap.add_argument("--android", metavar="NDK", help="cross-build static libraries for 64-bit ARM Android with this NDK")
    ap.add_argument("--fetch-only", metavar="DIR", help="only download and unpack the checked source into DIR/ffmpeg-<ver> "
                    "(the WebAssembly build in tools/web/build_web.sh uses it)")
    a = ap.parse_args()
    if a.android:
        a.out = a.out or os.path.join(ROOT, "deps", "ffmpeg-android")
        a.work = a.work or os.path.join(ROOT, "build", "ffmpeg-android")
    out = os.path.abspath(a.out or os.path.join(ROOT, "deps", "ffmpeg"))
    work = os.path.abspath(a.work or os.path.join(ROOT, "build", "ffmpeg"))
    os.makedirs(work, exist_ok=True)

    tarball = os.path.abspath(a.tarball) if a.tarball else os.path.join(work, TARBALL)
    if a.tarball:
        if sha256(tarball) != SHA256:
            sys.exit(f"{tarball}: SHA-256 is not {SHA256}")
    else:
        fetch(tarball)

    src = os.path.join(work, f"ffmpeg-{VERSION}")
    if os.path.exists(src):
        shutil.rmtree(src)
    with tarfile.open(tarball) as tar:
        tar.extractall(work, filter="data") if hasattr(tarfile, "data_filter") else tar.extractall(work)
    if a.fetch_only:
        dst = os.path.join(os.path.abspath(a.fetch_only), f"ffmpeg-{VERSION}")
        if os.path.abspath(dst) != os.path.abspath(src):
            shutil.rmtree(dst, ignore_errors=True)
            shutil.move(src, dst)
        print(dst)
        return
    if os.path.exists(out):
        shutil.rmtree(out)

    flags = [f"--prefix={posix(out)}"] + FLAGS
    if a.android:
        tag = {"Linux": "linux-x86_64", "Darwin": "darwin-x86_64"}.get(platform.system())
        if not tag:
            sys.exit("--android: build on Linux or macOS (FFmpeg's configure needs a POSIX shell and make)")
        bin_dir = os.path.join(os.path.abspath(a.android), "toolchains", "llvm", "prebuilt", tag, "bin")
        cc = os.path.join(bin_dir, f"aarch64-linux-android{ANDROID_API}-clang")
        if not os.path.isfile(cc):
            sys.exit(f"--android: {cc} not found (is {a.android} an Android NDK?)")
        flags = [f for f in flags if f not in ("--enable-shared", "--disable-static")]
        flags += ["--enable-static", "--disable-shared", "--enable-pic", "--enable-cross-compile",
                  "--target-os=android", "--arch=aarch64", "--cpu=armv8-a", f"--cc={cc}", f"--cxx={cc}++",
                  f"--ar={bin_dir}/llvm-ar", f"--nm={bin_dir}/llvm-nm", f"--ranlib={bin_dir}/llvm-ranlib",
                  f"--strip={bin_dir}/llvm-strip"]
        run(["./configure"] + flags, src)
        run(["make", f"-j{a.jobs}"], src)
        run(["make", "install"], src)
    elif WINDOWS:
        flags += MINGW_FLAGS + ["--cc=clang", "--cxx=clang++"]
        env = dict(os.environ)
        if os.path.isdir(TOOLCHAIN_BIN):
            env["PATH"] = TOOLCHAIN_BIN + os.pathsep + env.get("PATH", "")
        bash = find_bash()
        run([bash, "./configure"] + flags, src, env)
        run([bash, "-c", f"make -j{a.jobs}"], src, env)
        run([bash, "-c", "make install"], src, env)
    elif a.windows:
        flags += MINGW_FLAGS + ["--enable-cross-compile", "--cross-prefix=x86_64-w64-mingw32-",
                                "--cc=x86_64-w64-mingw32-clang", "--cxx=x86_64-w64-mingw32-clang++"]
        run(["./configure"] + flags, src)
        run(["make", f"-j{a.jobs}"], src)
        run(["make", "install"], src)
    else:
        run(["./configure"] + flags, src)
        run(["make", f"-j{a.jobs}"], src)
        run(["make", "install"], src)

    # Relocatable pkg-config files: the bundle is unpacked anywhere.
    pc_dir = os.path.join(out, "lib", "pkgconfig")
    for name in os.listdir(pc_dir) if os.path.isdir(pc_dir) else []:
        p = os.path.join(pc_dir, name)
        lines = open(p, encoding="utf-8").read().split("\n")
        lines = ["prefix=${pcfiledir}/../.." if ln.startswith("prefix=") else ln.replace(posix(out), "${prefix}")
                 for ln in lines]
        open(p, "w", encoding="utf-8", newline="\n").write("\n".join(lines))
    shutil.rmtree(os.path.join(out, "share"), ignore_errors=True)  # examples

    for name in ("LICENSE.md", "COPYING.LGPLv2.1"):
        shutil.copy2(os.path.join(src, name), os.path.join(out, name))
    os.makedirs(os.path.join(out, "src"), exist_ok=True)
    shutil.copy2(tarball, os.path.join(out, "src", TARBALL))
    with open(os.path.join(out, "BUILD.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(f"FFmpeg {VERSION}, LGPL 2.1 or later (LICENSE.md, COPYING.LGPLv2.1).\n"
                f"Source: src/{TARBALL} (also {URL}, SHA-256 {SHA256}), unchanged.\n"
                f"Built by tools/release/build_ffmpeg.py with:\n  ./configure {' '.join(flags[1:])}\n"
                "To use your own build, replace these libraries with ones built from the same version.\n")

    installed = [f for d in ("lib", "bin") if os.path.isdir(os.path.join(out, d)) for f in os.listdir(os.path.join(out, d))]
    missing = [n for n in LIBS if not any(f.startswith(("lib" + n + ".", n + ".", n + "-")) for f in installed)]
    if missing:
        sys.exit(f"not installed: {', '.join(missing)}")
    print(f"FFmpeg {VERSION} installed in {out}", flush=True)


if __name__ == "__main__":
    main()
