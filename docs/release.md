# Release: playing, building, publishing

> sfc-recomp is an unofficial, fan-made project. It is not affiliated with, endorsed by or sponsored by Idea Factory. Spectral Force and Spectral Force Chronicle are trademarks of their owner and are used here only to say which game this works with.

The release has no game code or data in it. It contains the launcher, the recompiler and the source code. The game is
built on the player's own computer from the player's own disc.

## For players

You need:

- Your own copy of **Spectral Force Chronicle** (Japan, PS2, SLPM-65967), either as a disc image (`.iso`) or as a
  folder holding the disc's files. Make the image yourself from the disc. BIN/CUE, CSO and CHD images must be
  converted to `.iso` first. No BIOS is needed.
- An x86-64 processor with AVX2 (Intel Haswell from 2013 or later, AMD Excavator or Zen) and OpenGL ES 3.0 graphics.
- Tools to build the game:
  - **Linux:** Python 3.9+, CMake 3.21+ and GCC 13+ or Clang 17+. Ubuntu 24.04, for example:
    `sudo apt install python3 cmake ninja-build g++ libgl-dev libegl-dev libgles-dev libx11-dev libxext-dev libxrandr-dev libxcursor-dev libxi-dev libxss-dev libxkbcommon-dev libwayland-dev wayland-protocols libdecor-0-dev libpulse-dev libasound2-dev libudev-dev libdbus-1-dev python3-pil python3-numpy`.
    Pillow and numpy (`python3-pil python3-numpy`, or `pip install pillow numpy`) are only needed for language packs.
  - **Windows:** nothing to install. The release carries the open-source tools it builds with in `deps/toolchain`:
    llvm-mingw (Clang with the MinGW-w64 runtime), CMake, Ninja and Python with Pillow and numpy (see "Windows
    toolchain" below). The
    game asks the graphics driver for an OpenGL ES 3 context; current NVIDIA, AMD and Intel drivers
    give one. If yours does not, the game says which functions are missing: putting ANGLE's `libEGL.dll` and
    `libGLESv2.dll` (from a Chrome or Edge install, for example) next to `sfc-game.exe` may help, though this is
    untested.

  The movies are decoded by FFmpeg, which comes with the release (`deps/ffmpeg`, see below).

Steps:

1. Unpack the release into a folder you can write to. The game is built inside it.
2. Start `sfc-launcher`.
3. **Game files:** choose your `.iso`, or the folder with the disc's files. An image is copied out to the data folder
   (about 3 GB). Every file is checked against the SHA-1 of the original disc, and the location is saved.
4. **Build:** the game's code is recompiled to C++ and compiled. This takes from about 15 minutes to an hour, and the
   log shows progress. Run it again after updating the release.
5. **Play.**
6. **Web version (optional, experimental):** under **5. Web version**, **Make web version…** compiles the built game
   once more for the browser with Emscripten (offered as a download when it is missing: git and about 1 GB), then
   **Play in browser** opens it in Chrome or Edge from `http://127.0.0.1:8642/`, served by the launcher to this
   computer only. On Windows it needs Git for Windows' `bash`. Never upload or share the
   result: like the game, it holds code made from your disc. Without the window: `sfc-launcher --make-web
   [--install-emscripten]`.

In the game:

| Key | Does |
|---|---|
| F10, or the controller's Guide / PS button | options: window mode, resolution, vsync, picture shape, filtering, internal resolution, volume, keyboard and controller bindings, stick dead zone, fast-forward, language |
| F5 / F7 / F6 | save state / load state / next slot |
| ` (left of 1) | fast-forward at 2x, 3x or 4x (hold the key, or set it to switch on and off in F10 > Game). The game drops to full speed while you hold a game button, so menus move as usual |
| F1 | the runtime's debugger |

Default keyboard controls: arrow keys = D-pad, X = Cross, C = Circle, Z = Square, V = Triangle, Q / E = L1 / R1,
Left / Right Shift = L2 / R2, Enter = Start, Tab = Select, WASD = left stick, IJKL = right stick.

### Where things are kept

| What | Linux | Windows | macOS |
|---|---|---|---|
| Settings (`settings.ini`) | `~/.config/sfc-recomp` | `%APPDATA%\sfc-recomp` | `~/Library/Application Support/sfc-recomp` |
| Copied disc, memory cards, save states | `~/.local/share/sfc-recomp` | `%LOCALAPPDATA%\sfc-recomp` | as settings |

When a file named `portable.txt` sits next to the program, both live in the program's folder. `PS2X_CONFIG_DIR` and
`PS2X_DATA_DIR` override them.

Memory cards go in `mc0` / `mc1` next to the disc files, and save states in `states` next to the disc folder.
`settings.ini` can move them (`[paths] memcard_dir`, `state_dir`). Every `PS2X_*` environment variable a developer
sets still wins over the settings file.

### Languages

The game is in Japanese, and the release includes no translation. A translation is made from the game's script,
so this project does not publish one. Translations are shared separately as **language packs** (`.sfclang`). A pack
holds only the translated lines, each tied to the place it replaces, with no Japanese text. In the launcher, under
**3. Language**, choose **Add language pack…** or paste the pack's `https://` address. The launcher matches the
pack to your disc, builds the language's game files from it (a few seconds) and switches the game to it. The
options' language list (F10) shows it as well. Lines that don't match your disc (another release, a changed line)
stay Japanese.

Packs go to the data folder's `lang` (`settings.ini`: `[paths] lang_dir`). `sfc-launcher --add-language PACK|URL`
does the same without the window. A pack uses Python's Pillow and numpy to redraw the words in the menu pictures and
the English letters, and to make sharp text for higher internal resolutions. The Windows release includes both; on
Linux install them (`python3-pil python3-numpy`). Without them those words stay Japanese and the game's own pixel
letters are used.

## For maintainers: publishing

Pushes and pull requests build the bundles in GitHub Actions (`.github/workflows/release.yml`) for Linux x64 and
Windows x64, and the Android app (`sfc-recomp-android-arm64.apk`). A `v*` tag publishes them as a GitHub release.
The APK is signed with the release key from the repository's secrets (`SFC_ANDROID_KEYSTORE_BASE64`,
`SFC_ANDROID_KEYSTORE_PASSWORD`, `SFC_ANDROID_KEY_ALIAS`, `SFC_ANDROID_KEY_PASSWORD`); keep the keystore backed up,
since every update must be signed with it (docs/android.md, RecompLauncher). Locally:

```bash
python3 tools/release/make_bundle.py --out dist/sfc-recomp-linux-x64 --launcher build/launcher/sfc-launcher --recomp PS2Recomp/out/dev-sdl3/ps2xRecomp/ps2_recomp --deps deps/fetchcontent --ffmpeg deps/ffmpeg
```

Before the first public push:

1. **PS2Recomp fork.** The fork's history contains the 89 VU1 programs translated from the game
   (`ps2xRuntime/src/lib/vu/programs/vu1_*.cpp`, `program_list.inc`, added in c7e2a1e). Stop tracking them
   (`git rm --cached`; `.gitignore` already lists them). Then publish a branch whose history never had them, for
   example one new squashed commit on top of upstream. Set `ps2recomp.ref` to that commit, and set the repository
   variable `PS2RECOMP_REPOSITORY` to the fork.
2. **This repository.** Commit `overrides/clean/hand.h`, `hand.tsv` and `memory.h` (hand-written; the rest of
   `overrides/clean` is generated). Never commit `*.po`, `lang/*/build`, `recomp/`, `overrides/native_auto/`, `disc/`,
   `iso/`, `states/`, `tas/`.
3. Never put a language pack (`*.sfclang`) in this repository or a release; the check refuses them. Packs are
   published on their own (`lang/README.md`, "Sharing a translation").
4. Run the check on both and fix anything it lists:

   ```bash
   python3 tools/release/check_no_game_data.py --git . PS2Recomp
   ```

The check also runs in CI, before the build and on every bundle. It refuses the disc's own files (by SHA-1, from
`launcher/data/slpm_65967.sha1`), disc images, save states, translation catalogs, language packs and built
languages. It also
refuses code made from the game: recompiled functions, lifted native functions and VU1 programs.

The hand-written overrides (`overrides/*.cpp`, `overrides/clean/hand.h`) are new code that reimplements what the game
and its libraries do, in the way an emulator's high-level emulation does. They contain no code or data taken from the
game. Keep them that way.

### Icon

`launcher/data/icon.png`, `icon.bmp` and `icon.ico` are original artwork drawn by `tools/release/make_icon.py`
(an upright sword before a halo and a star). Nothing in them comes from the game or its packaging: no characters,
logo or title lettering. Keep it that way if it is redrawn. The launcher and the game load `icon.bmp` as their window
icon (`build_game.py` puts a copy next to `sfc-game`), and the Windows launcher carries `icon.ico` as its program
icon.

### FFmpeg

The bundle's `deps/ffmpeg` is FFmpeg 7.1 under the LGPL 2.1 or later, built by `tools/release/build_ffmpeg.py` with
only what the movies use: the MPEG-1/2 video decoder and parser, the MPEG-PS demuxer, the file protocol, libswscale and
libswresample. It links no other library and enables nothing GPL or non-free. Its license, the exact configure line
(`BUILD.txt`) and the unchanged source tarball (`src/`) are in that folder. The game links it as shared libraries
(`.so` / `.dll` next to `sfc-game`), so a player can swap in their own build of the same version.

CI builds it on each platform and caches it. Locally:

```bash
python3 tools/release/build_ffmpeg.py
```

On Windows it builds with llvm-mingw (`deps/toolchain`, or llvm-mingw's `bin` on `PATH`) under MSYS2's `bash` and
`make`. On Linux, `--windows` cross-builds the Windows libraries with llvm-mingw's `bin` on `PATH`. Without `deps/ffmpeg`, `build_game.py` falls back to the system's FFmpeg
development files on Linux and to a prebuilt download on Windows.

### Windows toolchain

The Windows bundle's `deps/toolchain` holds unchanged releases of llvm-mingw, CMake, Ninja and Python (the python.org
NuGet build), with the Pillow and numpy wheels for that Python unzipped into its `Lib/site-packages` for the language
tools. `tools/release/fetch_toolchain.py` fetches them and pins each one's version and SHA-256. Its `README.txt`
names their licenses (Apache 2.0 with LLVM exceptions, ZPL and MIT for MinGW-w64, BSD 3-Clause, Apache 2.0, PSF,
MIT-CMU for Pillow and BSD 3-Clause for numpy) and their sources; each license file is inside its folder, Pillow's and
numpy's (with the libraries their wheels carry) in their `.dist-info` folders. The only GPL code is the GCC runtime
inside numpy's OpenBLAS, under the GCC Runtime Library Exception. Only llvm-mingw's x86-64 target is kept, which
leaves it at about 530 MB unpacked; the whole toolchain adds about 270 MB to the zip.

When `deps/toolchain` is there, the launcher runs `build_game.py` with its Python, and `build_game.py` puts its Clang,
CMake and Ninja first on `PATH` and links the game with `-static`, so `sfc-game.exe` needs only FFmpeg's DLLs. CI
builds the Windows recompiler, runtime and launcher with the same toolchain. To update a tool, change its version
and SHA-256 in that script (GitHub shows a release asset's SHA-256 as its digest).

### What the player's build does

`tools/setup/build_game.py` runs the same steps as `tools/regen.sh` from the committed config, then compiles:

1. `ps2_recomp` with `config/SLPM_659.67.final.toml` produces `recomp/output/`, then `tools/patch_idle_loops.py`.
2. `tools/native/leaves.py` and `lift.py` produce `overrides/clean/` and `overrides/native_auto/`.
3. `tools/vu1/lift_all.py` produces the VU1 programs.
4. CMake builds `ps2EntryRunner` as RelWithDebInfo `-O2`, without LTO, into `game/sfc-game`, with the FFmpeg
   libraries copied next to it.

It refuses an ELF whose SHA-1 is not the one the config was made for.
