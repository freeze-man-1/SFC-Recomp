#!/usr/bin/env python3
"""Build the small LGPL FFmpeg the game's movies need, and install it to deps/ffmpeg.

Usage: build_ffmpeg.py [--out DIR] [--tarball FILE] [--work DIR] [--jobs N]

The movies are MPEG-2 video in MPEG program streams, so only the MPEG-1/2 video decoder, its parser, the PS demuxer,
the file protocol, libswscale and libswresample are built. Nothing GPL or non-free is enabled (configure's default is
LGPL 2.1 or later) and no outside library is linked (--disable-autodetect).

  DIR/include, DIR/lib (Linux: lib*.so*; Windows: *.lib), DIR/bin (Windows: *.dll)
  DIR/lib/pkgconfig/*.pc       prefix=${pcfiledir}/../.. so the folder can be moved
  DIR/LICENSE.md, COPYING.LGPLv2.1, BUILD.txt   FFmpeg's license, and how this copy was built
  DIR/src/ffmpeg-<ver>.tar.xz  the exact source it was built from (the LGPL asks for it to go with the libraries)

On Linux it needs a C compiler and make. On Windows it builds with MSVC: run it from a shell with the Visual Studio
environment (vcvars64 / "x64 Native Tools") and MSYS2's bash and make on the PATH, with MSYS2's link.exe out of the way
so MSVC's is found. SFC_BASH names MSYS2's bash.exe when the first one on PATH is not it.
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

FLAGS = [
    "--enable-shared", "--disable-static",
    "--disable-programs", "--disable-doc", "--disable-x86asm", "--disable-autodetect", "--disable-network",
    "--disable-avdevice", "--disable-avfilter",
    "--disable-everything",
    "--enable-decoder=mpeg2video,mpeg1video", "--enable-parser=mpegvideo", "--enable-demuxer=mpegps",
    "--enable-protocol=file", "--enable-swscale", "--enable-swresample",
]
LIBS = ("avcodec", "avformat", "avutil", "swscale", "swresample")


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


def run(cmd, cwd):
    print("+ " + " ".join(cmd), flush=True)
    if subprocess.run(cmd, cwd=cwd).returncode != 0:
        sys.exit(f"failed: {' '.join(cmd)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.path.join(ROOT, "deps", "ffmpeg"))
    ap.add_argument("--tarball", help=f"a downloaded {TARBALL} (checked against its SHA-256)")
    ap.add_argument("--work", default=os.path.join(ROOT, "build", "ffmpeg"))
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    a = ap.parse_args()
    out, work = os.path.abspath(a.out), os.path.abspath(a.work)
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
    if os.path.exists(out):
        shutil.rmtree(out)

    flags = [f"--prefix={posix(out)}"] + FLAGS
    if WINDOWS:
        # MSVC: import libraries go to lib/, DLLs to bin/.
        flags += ["--toolchain=msvc", "--target-os=win64", "--arch=x86_64"]
        bash = find_bash()
        run([bash, "./configure"] + flags, src)
        run([bash, "-c", f"make -j{a.jobs}"], src)
        run([bash, "-c", "make install"], src)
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
