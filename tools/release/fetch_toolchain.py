#!/usr/bin/env python3
"""Fetch the open-source build tools the Windows release carries, so players need no Visual Studio or installs.

Usage: fetch_toolchain.py [--out DIR] [--cache DIR]

Every download is pinned to one release and checked against its SHA-256. DIR (default deps/toolchain) gets:

  llvm-mingw/   Clang, LLD and libc++ with the MinGW-w64 runtime (x86-64 target only; the other targets are left out)
  cmake/        CMake
  ninja/        Ninja (ninja.exe, COPYING)
  python/       Python (the python.org NuGet build: a plain install, with no ._pth file), with Pillow and numpy in
                its site-packages for the language tools (menu pictures, letters and sharp text)
  README.txt    what each one is, its version, license and source

Run on any OS (it only downloads and unzips). tools/release/make_bundle.py --toolchain DIR copies it into the bundle;
tools/setup/build_game.py and the launcher use it when they find it.
"""
import argparse
import hashlib
import os
import shutil
import sys
import urllib.request
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

LLVM_MINGW = "20261117"
CMAKE = "4.5.1"
NINJA = "1.13.2"
PYTHON = "3.13.17"
PILLOW = "12.3.0"
NUMPY = "2.5.5"

# name, url, sha256, folder in the zip to take (None: the whole zip), destination folder
DOWNLOADS = [
    ("llvm-mingw",
     f"https://github.com/mstorsjo/llvm-mingw/releases/download/{LLVM_MINGW}/llvm-mingw-{LLVM_MINGW}-ucrt-x86_64.zip",
     "4d002e330a0f703625aa5ccbc37e96f8f824413e163bfc7336774aabd2c3a412",
     f"llvm-mingw-{LLVM_MINGW}-ucrt-x86_64/", "llvm-mingw"),
    ("cmake",
     f"https://github.com/Kitware/CMake/releases/download/v{CMAKE}/cmake-{CMAKE}-windows-x86_64.zip",
     "bfe6eadb245dc8213e0d3feea316b520cb2aae92f5667ffd76059ba6b05c430c",
     f"cmake-{CMAKE}-windows-x86_64/", "cmake"),
    ("ninja",
     f"https://github.com/ninja-build/ninja/releases/download/v{NINJA}/ninja-win.zip",
     "07fc8261b42b20e71d1720b39068c2e14ffcee6396b76fb7a795fb460b78dc65",
     None, "ninja"),
    ("python",
     f"https://api.nuget.org/v3-flatcontainer/python/{PYTHON}/python.{PYTHON}.nupkg",
     "dce409744b088f94c6e37ba41f8100c384c27e029e843237364c602d30d475e5",
     "tools/", "python"),
]
# Wheels for the bundled Python (cp313, win_amd64), unzipped into its site-packages. tools/lang uses them to redraw
# the menu pictures and the letters and to make the high-resolution glyphs; without them those stay as the game has them.
WHEELS = [
    ("pillow",
     "https://files.pythonhosted.org/packages/a6/9b/7a58e61d62be561da3a356fe2384d4059a6345fc130e23ef1c36a5b81d24/"
     f"pillow-{PILLOW}-cp313-cp313-win_amd64.whl",
     "1cca606cd25738df4ed873d5ad46bbdb3d83b5cbca291f6b4ff13a4df6b0bbe8"),
    ("numpy",
     "https://files.pythonhosted.org/packages/45/74/bb9161943fb65caf24e4bb04c788f5c7815e6cb78ac595e7f46781033c82/"
     f"numpy-{NUMPY}-cp313-cp313-win_amd64.whl",
     "e0608d1585557b68dcb6a70a41654f7536567960afad79d91752d2863b242b68"),
]
# Ninja's zip holds only ninja.exe; its license (Apache 2.0) goes with it.
NINJA_COPYING = (f"https://raw.githubusercontent.com/ninja-build/ninja/v{NINJA}/COPYING",
                 "eb7e9ab9690124c5c9f42bdc81383d886a3dede26345b6ed15bbad7caf81f7ea")
# llvm-mingw targets that are not needed to build for x86-64 Windows.
LLVM_MINGW_OTHER_TARGETS = ("i686-w64-mingw32", "armv7-w64-mingw32", "aarch64-w64-mingw32", "arm64ec-w64-mingw32")

README = f"""The tools the launcher builds the game with. Each is the unchanged release named here, fetched by
tools/release/fetch_toolchain.py and checked against its SHA-256 (listed in that script).

llvm-mingw {LLVM_MINGW} (ucrt, x86_64)   https://github.com/mstorsjo/llvm-mingw
    Clang, LLD, libc++ and compiler-rt: Apache 2.0 with LLVM exceptions. MinGW-w64 headers and runtime: ZPL 2.1 and
    public domain; winpthreads: MIT. See llvm-mingw/LICENSE.TXT and the license files inside. Only the x86-64
    Windows target is kept; the i686, ARMv7, ARM64 and ARM64EC libraries of the release are left out.
    Source: https://github.com/mstorsjo/llvm-mingw/releases/tag/{LLVM_MINGW} (and the LLVM and MinGW-w64 sources
    it names).
CMake {CMAKE}   https://cmake.org   BSD 3-Clause (cmake/doc/cmake-*/Copyright.txt, with its bundled libraries' licenses)
    Source: https://github.com/Kitware/CMake/releases/tag/v{CMAKE}
Ninja {NINJA}   https://ninja-build.org   Apache 2.0 (ninja/COPYING)
    Source: https://github.com/ninja-build/ninja/releases/tag/v{NINJA}
Python {PYTHON}   https://www.python.org   PSF License (python/LICENSE.txt)
    The NuGet build from https://www.nuget.org/packages/python/{PYTHON}; source at https://www.python.org/downloads/
Pillow {PILLOW}   https://python-pillow.github.io   MIT-CMU (HPND) License
    The win_amd64 wheel from https://pypi.org/project/pillow/{PILLOW}/, in python/Lib/site-packages. It carries
    libjpeg-turbo, libpng, zlib, libtiff, libwebp, FreeType (used under the FreeType License), HarfBuzz, Little CMS,
    OpenJPEG and others, all under permissive licenses; the full texts are in
    python/Lib/site-packages/pillow-{PILLOW}.dist-info. Source: https://github.com/python-pillow/Pillow/tree/{PILLOW}
numpy {NUMPY}   https://numpy.org   BSD 3-Clause
    The win_amd64 wheel from https://pypi.org/project/numpy/{NUMPY}/, in python/Lib/site-packages. It carries
    OpenBLAS with LAPACK (BSD 3-Clause), the GCC runtime (GPL 3 with the GCC Runtime Library Exception) and
    Microsoft's C++ runtime (msvcp140, which Microsoft lets programs redistribute). The license texts are in
    python/Lib/site-packages/numpy-{NUMPY}.dist-info. Source: https://github.com/numpy/numpy/tree/v{NUMPY}

None of them is changed. They run only on your PC, to build the game from your own disc.
"""


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(url, digest, dest):
    if os.path.isfile(dest) and sha256(dest) == digest:
        return dest
    print(f"downloading {url}", flush=True)
    part = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "sfc-recomp-release"})
    with urllib.request.urlopen(req, timeout=120) as r, open(part, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    got = sha256(part)
    if got != digest:
        os.remove(part)
        sys.exit(f"{url}: SHA-256 {got}, expected {digest}")
    os.replace(part, dest)
    return dest


def unpack(archive, prefix, dest, skip=()):
    """Extract the members under prefix (all of them when None) into dest, without the prefix."""
    n = 0
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            name = info.filename
            if prefix:
                if not name.startswith(prefix):
                    continue
                name = name[len(prefix):]
            parts = [p for p in name.split("/") if p]
            if not parts or any(p in ("..", ".") or ":" in p for p in parts):
                continue
            if any(p in skip for p in parts[:2]):
                continue
            target = os.path.join(dest, *parts)
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            n += 1
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.path.join(ROOT, "deps", "toolchain"))
    ap.add_argument("--cache", default=os.path.join(ROOT, "build", "toolchain-downloads"),
                    help="where the downloaded archives are kept")
    a = ap.parse_args()
    out, cache = os.path.abspath(a.out), os.path.abspath(a.cache)
    os.makedirs(cache, exist_ok=True)
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out)

    for name, url, digest, prefix, folder in DOWNLOADS:
        archive = fetch(url, digest, os.path.join(cache, url.rsplit("/", 1)[1]))
        skip = LLVM_MINGW_OTHER_TARGETS if name == "llvm-mingw" else ()
        n = unpack(archive, prefix, os.path.join(out, folder), skip)
        print(f"{name}: {n} files", flush=True)
    copying = fetch(NINJA_COPYING[0], NINJA_COPYING[1], os.path.join(cache, "ninja-COPYING"))
    shutil.copy2(copying, os.path.join(out, "ninja", "COPYING"))
    # The NuGet package's pip is not needed to build, and would only invite installing things into the bundle.
    for p in ("Lib/site-packages/pip", "Scripts"):
        shutil.rmtree(os.path.join(out, "python", p), ignore_errors=True)
    # A wheel is a zip laid out as site-packages; unzipping it is what pip does for these two (no scripts to make).
    site = os.path.join(out, "python", "Lib", "site-packages")
    for name, url, digest in WHEELS:
        wheel = fetch(url, digest, os.path.join(cache, url.rsplit("/", 1)[1]))
        print(f"{name}: {unpack(wheel, None, site)} files", flush=True)

    for exe in ("llvm-mingw/bin/clang++.exe", "cmake/bin/cmake.exe", "ninja/ninja.exe", "python/python.exe",
                "python/Lib/site-packages/PIL/Image.py", "python/Lib/site-packages/numpy/__init__.py"):
        if not os.path.isfile(os.path.join(out, exe)):
            sys.exit(f"{exe} is missing from {out}")
    with open(os.path.join(out, "README.txt"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write(README)
    print(f"toolchain in {out}", flush=True)


if __name__ == "__main__":
    main()
