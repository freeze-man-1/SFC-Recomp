#!/usr/bin/env python3
"""The Android side of the game build: the NDK, and the game file for the phone.

"PC builds, phone plays": the Android app (android/, built by CI) holds no game code. This computer compiles the game
for 64-bit ARM Android from the player's own disc (tools/setup/build_game.py --target android-arm64, which calls the
functions here) and packs one file for the phone: the game library, the disc's files and the language builds. Like the
desktop game, that file is made from the player's copy: it stays with the player and is never published.

Usage:
  android.py check                 "@@done <NDK folder>" when the Android NDK is found, else "@@error ..." (exit 2)
  android.py install-ndk           downloads the NDK from Google into deps/android-ndk (the player asked; ~750 MB)
  android.py info FILE             prints what a game file holds (its manifest)

The NDK is looked for in PS2X_ANDROID_NDK, ANDROID_NDK_HOME, ANDROID_NDK_ROOT, deps/android-ndk (install-ndk's), then
the Android SDK's ndk/ folder (ANDROID_HOME, ANDROID_SDK_ROOT, the default SDK folder). Progress lines start with "@@",
as in build_game.py.

The game file (.sfcgame) is an uncompressed tar archive in the ustar format, read by the app as it copies it in
(android/app/src/main/java/.../GameFileInstaller.java):
  sfc-android.json       first: what is in it (FORMAT, ABI, sizes, the language to start in)
  lib/libsfcgame.so      the game: PS2Recomp's runtime and the code made from the player's disc
  disc/...               the disc's files (the list in launcher/data/slpm_65967.sha1)
  lang/<code>/...        language builds (language.ini, pack.ini, build/), when there are any
"""
import glob
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
NDK_LOCAL = os.path.join(ROOT, "deps", "android-ndk")
NDK_RELEASE = "r28c"
NDK_REVISION = "28.2.13676358"
# From https://dl.google.com/android/repository/repository2-3.xml (ndk;28.2.13676358): (file, size, SHA-1).
NDK_ARCHIVES = {
    "linux": ("android-ndk-r28c-linux.zip", 722261334, "a7b54a5de87fecd125a17d54f73c446199e72a64"),
    "windows": ("android-ndk-r28c-windows.zip", 748118221, "086bba43ff2f5eb0e387b15c8278bb4e0d89ba1d"),
    "darwin": ("android-ndk-r28c-darwin.zip", 952495160, "fc20a6bf15a30fb3428c9b60a7308793a362dc6d"),
}
NDK_URL = "https://dl.google.com/android/repository/"
NDK_LICENSE = "https://developer.android.com/studio/terms"

ABI = "arm64-v8a"
API_LEVEL = 26          # Android 8.0: the app's minSdk (android/app/build.gradle)
FORMAT = 1              # the game file's layout; the app accepts the formats it knows (GameFileInstaller.FORMAT)
SDL_VERSION = "3.2.8"   # the app's libSDL3.so must be this release or a later 3.x (android/app/build.gradle)
MANIFEST = "sfc-android.json"
LIBRARY = "libsfcgame.so"
DISC_LIST = os.path.join(ROOT, "launcher", "data", "slpm_65967.sha1")
WINDOWS = os.name == "nt"


def say(kind, text):
    print(f"@@{kind} {text}", flush=True)


def fail(text, code=1):
    say("error", text)
    sys.exit(code)


def host_os():
    return "windows" if WINDOWS else "darwin" if sys.platform == "darwin" else "linux"


def _ndk_ok(d):
    return bool(d) and os.path.isfile(os.path.join(d, "build", "cmake", "android.toolchain.cmake"))


def _ndk_version(d):
    try:
        for line in open(os.path.join(d, "source.properties"), encoding="utf-8"):
            if line.startswith("Pkg.Revision"):
                return tuple(int(x) for x in line.split("=", 1)[1].strip().split("-")[0].split("."))
    except (OSError, ValueError):
        pass
    return (0,)


def find_ndk():
    """The NDK folder, or None. r27 or later (16 KB pages, C++20)."""
    for var in ("PS2X_ANDROID_NDK", "ANDROID_NDK_HOME", "ANDROID_NDK_ROOT"):
        d = os.environ.get(var)
        if _ndk_ok(d):
            return d
    local = os.path.join(NDK_LOCAL, f"android-ndk-{NDK_RELEASE}")
    if _ndk_ok(local):
        return local
    sdks = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")]
    home = os.path.expanduser("~")
    sdks += [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk") if WINDOWS else
             os.path.join(home, "Library", "Android", "sdk") if sys.platform == "darwin" else os.path.join(home, "Android", "Sdk")]
    found = [d for s in sdks if s for d in glob.glob(os.path.join(s, "ndk", "*")) if _ndk_ok(d) and _ndk_version(d) >= (27,)]
    found.sort(key=_ndk_version)
    return found[-1] if found else None


def check():
    ndk = find_ndk()
    if not ndk:
        fail("The Android NDK (the compiler for Android) is not installed.", 2)
    if not WINDOWS and not shutil.which("ninja") and not shutil.which("make"):
        fail("The Android build needs Ninja or make (for example: sudo apt install ninja-build).", 2)
    say("done", ndk)


def _sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def install_ndk():
    name, size, sha1 = NDK_ARCHIVES[host_os()]
    os.makedirs(NDK_LOCAL, exist_ok=True)
    archive = os.path.join(NDK_LOCAL, name)
    say("step", f"1/2 Downloading the Android NDK {NDK_RELEASE} from Google ({size // 1000000} MB; terms: {NDK_LICENSE})")
    if not (os.path.isfile(archive) and os.path.getsize(archive) == size and _sha1(archive) == sha1):
        part = archive + ".part"
        try:
            with urllib.request.urlopen(NDK_URL + name, timeout=60) as r, open(part, "wb") as f:
                got, shown = 0, -1
                for block in iter(lambda: r.read(1 << 20), b""):
                    f.write(block)
                    got += len(block)
                    pct = got * 100 // size
                    if pct != shown and pct % 5 == 0:
                        print(f"downloaded {got // 1000000} of {size // 1000000} MB ({pct}%)", flush=True)
                        shown = pct
        except OSError as e:
            fail(f"Downloading {NDK_URL + name} failed: {e}")
        if _sha1(part) != sha1:
            os.remove(part)
            fail("The downloaded NDK is damaged (SHA-1 differs); try again.")
        os.replace(part, archive)
    say("step", "2/2 Unpacking the NDK (about 2 GB)")
    dest = os.path.join(NDK_LOCAL, f"android-ndk-{NDK_RELEASE}")
    tmp = dest + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    if WINDOWS or not shutil.which("unzip"):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                z.extract(info, tmp)
                mode = info.external_attr >> 16
                if mode and not WINDOWS:
                    os.chmod(os.path.join(tmp, info.filename), mode & 0o7777)  # keep the compilers executable
    else:
        r = subprocess.run(["unzip", "-q", archive, "-d", tmp])  # keeps the files' modes and links
        if r.returncode:
            fail(f"unzip failed (exit {r.returncode})")
    inner = os.path.join(tmp, f"android-ndk-{NDK_RELEASE}")
    if not _ndk_ok(inner):
        fail("The NDK archive does not hold what was expected.")
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(inner, dest)
    shutil.rmtree(tmp, ignore_errors=True)
    os.remove(archive)
    say("done", dest)


def cmake_args(ndk):
    """The cross-compile settings for PS2Recomp's CMake project (build_game.py adds the rest)."""
    return [f"-DCMAKE_TOOLCHAIN_FILE={os.path.join(ndk, 'build', 'cmake', 'android.toolchain.cmake')}".replace("\\", "/"),
            f"-DANDROID_ABI={ABI}", f"-DANDROID_PLATFORM=android-{API_LEVEL}", "-DANDROID_STL=c++_static",
            "-DANDROID_CPP_FEATURES=rtti exceptions", "-DPS2X_ENABLE_SCCACHE=OFF"]


def strip_tool(ndk):
    tag = {"windows": "windows-x86_64", "darwin": "darwin-x86_64", "linux": "linux-x86_64"}[host_os()]
    p = os.path.join(ndk, "toolchains", "llvm", "prebuilt", tag, "bin", "llvm-strip" + (".exe" if WINDOWS else ""))
    return p if os.path.isfile(p) else None


def disc_files(disc):
    """(path in the archive, file on disk) of every file of the disc, from launcher/data/slpm_65967.sha1."""
    out, missing = [], []
    for line in open(DISC_LIST, encoding="utf-8"):
        if not line.strip() or line.startswith("#"):
            continue
        rel = line.split(None, 2)[2].strip()
        p = os.path.join(disc, *rel.split("/"))
        if os.path.isfile(p):
            out.append(("disc/" + rel, p))
        else:
            missing.append(rel)
    if missing:
        fail(f"{disc} lacks {len(missing)} of the disc's files (first: {missing[0]}); choose the game files again in the launcher.")
    return out


def language_files(lang_dir):
    """Language builds: <code>/{language.ini, pack.ini, build/...} of each language that has a build."""
    out, codes = [], []
    if not lang_dir or not os.path.isdir(lang_dir):
        return out, codes
    for code in sorted(os.listdir(lang_dir)):
        d = os.path.join(lang_dir, code)
        if code == "ja" or not os.path.isdir(os.path.join(d, "build")):
            continue
        codes.append(code)
        for name in ("language.ini", "pack.ini"):
            if os.path.isfile(os.path.join(d, name)):
                out.append((f"lang/{code}/{name}", os.path.join(d, name)))
        for dirpath, dirnames, filenames in os.walk(os.path.join(d, "build")):
            dirnames.sort()
            for n in sorted(filenames):
                p = os.path.join(dirpath, n)
                out.append((f"lang/{code}/" + os.path.relpath(p, d).replace(os.sep, "/"), p))
    return out, codes


def pack(library, disc, out, lang_dir=None, language=None):
    """Writes the game file: the manifest, the library, the disc's files and the language builds."""
    files = [("lib/" + LIBRARY, library)] + disc_files(disc)
    lang, codes = language_files(lang_dir)
    files += lang
    if language and language != "ja" and language not in codes:
        print(f"language {language} has no build in {lang_dir}: the phone starts in Japanese", flush=True)
        language = "ja"
    total = sum(os.path.getsize(p) for _, p in files)
    manifest = {
        "format": FORMAT, "abi": ABI, "min_api": API_LEVEL, "sdl": SDL_VERSION, "game": "SLPM-65967",
        "library": "lib/" + LIBRARY, "elf": "disc/SLPM_659.67", "language": language or "ja", "languages": codes,
        "files": len(files), "bytes": total, "made": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    data = json.dumps(manifest, indent=1).encode("utf-8")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    tmp = out + ".part"
    done, shown = 0, -1
    with tarfile.open(tmp, "w", format=tarfile.USTAR_FORMAT) as t:
        info = tarfile.TarInfo(MANIFEST)
        info.size, info.mtime, info.mode = len(data), int(time.time()), 0o644
        t.addfile(info, io.BytesIO(data))
        for arc, p in files:
            info = t.gettarinfo(p, arc)
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o644
            with open(p, "rb") as f:
                t.addfile(info, f)
            done += info.size
            pct = done * 100 // max(total, 1)
            if pct != shown and pct % 10 == 0:
                print(f"packed {done // 1000000} of {total // 1000000} MB", flush=True)
                shown = pct
    os.replace(tmp, out)
    return manifest


def info(path):
    with tarfile.open(path) as t:
        first = t.next()
        if not first or first.name != MANIFEST:
            fail(f"{path} is not a game file for the Android app (no {MANIFEST} first)")
        print(t.extractfile(first).read().decode("utf-8"))


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "check":
        check()
    elif cmd == "install-ndk":
        install_ndk()
    elif cmd == "info" and len(sys.argv) > 2:
        info(sys.argv[2])
    else:
        fail(__doc__.strip(), 2)


if __name__ == "__main__":
    main()
