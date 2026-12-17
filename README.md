# SFC-Recomp: Spectral Force Chronicle for PC

**Play Spectral Force Chronicle (PS2, 2005) as a native Windows and Linux game: 60 fps, 16:9 widescreen, up to 4x
resolution, English through a language pack, save states and fast-forward. No emulator and no BIOS. It can even run
in your browser, built and served on your own computer.**

A PS2 static recompilation (decompilation-style PC port) of the Japanese strategy RPG by Idea Factory, built with
[PS2Recomp](https://github.com/ran-j/PS2Recomp).

[Download the latest release](https://github.com/freeze-man-1/SFC-Recomp/releases/latest) ·
[Field guide and walkthrough](https://freeze-man-1.github.io/SFC-Recomp/) ·
[How it works](docs/release.md) ·
[Changelog](CHANGELOG.md)

<a href="https://recomplauncher.com"><picture><source media="(prefers-color-scheme: dark)" srcset="https://recomplauncher.com/assets/press/launcher/badge-light.svg"><img alt="Get it on RecompLauncher" src="https://recomplauncher.com/assets/press/launcher/badge-dark.svg" height="48"></picture></a>

> SFC-Recomp is an unofficial, fan-made project. It is not affiliated with, endorsed by or sponsored by Idea Factory.
> Spectral Force and Spectral Force Chronicle are trademarks of their owner and are used here only to say which game
> this works with. **No game code or data is included: you build the game from your own disc.**

## What it is

Spectral Force Chronicle came out only in Japan. SFC-Recomp turns the game's PS2 machine code into C++ with
[PS2Recomp](https://github.com/ran-j/PS2Recomp) and compiles it for your PC. The graphics, sound, file and
controller parts of the console are rewritten as native code, so the game runs like a modern PC program.

## Features

- **Native speed:** a steady 60 fps on ordinary hardware, with the GS, VU1 and audio on their own threads.
- **Better picture:** internal resolution up to 4x native, a 16:9 widescreen mode that widens the camera,
  texture filtering, high-color rendering, and sharp redrawn text at high resolutions.
- **English and other languages:** load a community language pack (`.sfclang`) in the launcher. Menus, battle
  words and story text are redrawn in the chosen language.
- **Movie subtitles:** a language pack can carry subtitles for the story movies. Turn them on or off in F10 >
  Game, and put them on the picture (bottom or top) or in a strip under it.
- **Quality of life:** save states (F5 / F7), fast-forward up to 4x, keyboard and controller rebinding, and an
  options menu (F10) for everything, including a Performance tab.
- **Linux and Windows,** with a launcher that copies your disc, checks it, builds the game and starts it.
- **Android phones, tablets and TV boxes:** the launcher on your PC makes an Android game file; the app (in each
  release, and in RecompLauncher on Android) plays it with on-screen PS2 controls or a controller.
- **Browser version (experimental):** the launcher can also compile the game to WebAssembly and open it in Chrome or
  Edge at 60 fps, served only to your own computer.
- **Field guide:** an original strategy guide with a walkthrough, battle maps, units, souls, chains and combo
  specials: <https://freeze-man-1.github.io/SFC-Recomp/>.

## Quick start

1. Get your own copy of **Spectral Force Chronicle** (Japan, PS2, SLPM-65967) and make an `.iso` of it, or copy its
   files to a folder. No BIOS is needed.
2. Download the [latest release](https://github.com/freeze-man-1/SFC-Recomp/releases/latest) for Linux or Windows
   and unpack it.
3. Start `sfc-launcher`, choose your disc, press **Build** (15 minutes to an hour, once), then **Play**.

### Other platforms

- **Android phones, tablets and TV boxes:** your PC (Windows or Linux) builds the game, the phone plays it. In the
  launcher, **6. Android phone or tablet → Make the Android game file** (it downloads the Android NDK the first
  time); install `sfc-recomp-android-arm64.apk` from the release (or from RecompLauncher on the device), copy the
  game file over and choose it in the app. On-screen PS2 controls appear on touch screens. See
  [docs/android.md](docs/android.md).
- **Steam Deck:** the Linux release runs in Desktop Mode (the on-screen controls can be switched on in F10 >
  Controls > Touch). Building on the Deck needs the Linux build tools; SteamOS doesn't ship them, so build in a
  container such as distrobox. Not yet tried on a Deck.
- **PS2 and PS2 emulators:** `tools/make_en_iso.py` puts a translation into a copy of your disc image, or writes a
  BPS patch, for a real PS2 or PCSX2. See [docs/english-iso.md](docs/english-iso.md).

### Requirements

- An x86-64 CPU with AVX2 (Intel 2013 or later, AMD Zen or Excavator) and OpenGL ES 3.0 graphics.
- **Windows:** nothing else. The release carries its own compiler, CMake, Ninja and Python.
- **Linux:** Python 3.9+, CMake 3.21+, GCC 13+ or Clang 17+ and the SDL development packages. The full
  `apt install` line for Ubuntu 24.04 is in [docs/release.md](docs/release.md).
- About 3 GB for the copied disc and 1 to 3 GB for the build (another 1 GB or so for the browser version).

### Controls

| Key | Does |
|---|---|
| Arrow keys / WASD | D-pad / left stick |
| X, C, Z, V | Cross, Circle, Square, Triangle |
| Q / E, Left / Right Shift | L1 / R1, L2 / R2 |
| Enter / Tab | Start / Select |
| F10 or the controller's Guide button | options: display, sound, controls, language, performance |
| F5 / F7 / F6 | save state / load state / next slot |
| ` (left of 1) | fast-forward |

Controllers work out of the box, and every key can be rebound in F10.

## Play in the browser (experimental)

The launcher can also make a WebAssembly version of the game and open it in Chrome or Edge. Like the PC version, it is
built on your computer from your own disc, and only your computer can open it (`http://127.0.0.1:8642/`). There is
no copy to play online, and there never will be one: the build contains code made from the game.

1. Build and play the PC version once (steps above).
2. In the launcher, open **5. Web version** and press **Make web version…**. If Emscripten (the compiler for the
   browser) isn't installed, the launcher offers to download it (needs git, about 1 GB). Building takes from about
   20 minutes to an hour.
3. Press **Play in browser**. The first time, press **Copy from local server** on the page, then **Start**. The
   game's files are copied into the browser's private storage, so later starts are quick. Tick **no movies** first
   to store about 0.8 GB instead of 3 GB: each movie is replaced by a single black frame and the game carries on.
   The language chosen in the launcher (step 3) is copied along, and the game starts in it. After choosing another
   one, press **Copy from local server** again. Without the launcher, **Import language folder…** takes a language
   folder the launcher built (for example `lang/en`).

On Windows the web build also needs Git for Windows (for its `bash`). From
a terminal, the same steps are `sfc-launcher --make-web` (add `--install-emscripten` to download it), then
`python3 tools/web/serve.py --disc <your disc folder>`. Details: [docs/web.md](docs/web.md).

## FAQ

**Is there an English version?** The game was only released in Japanese. The launcher installs community language
packs (`.sfclang`), which redraw the story, menus and battle words in another language. This project doesn't ship a
translation (see [lang/README.md](lang/README.md)).

**Do I need an emulator or a PS2 BIOS?** No. The game runs as a normal PC program.

**Which copy of the game works?** The Japanese PS2 release, SLPM-65967. The launcher checks every file against the
original disc.

**Can I play it online without building it?** No. Nothing of the game is in this repository or the release, so the
game has to be built from your own disc.

**Where are my saves?** Memory cards and save states are kept next to the copied disc
(`~/.local/share/sfc-recomp` on Linux, `%LOCALAPPDATA%\sfc-recomp` on Windows).

**Is there a guide?** Yes: the [field guide](https://freeze-man-1.github.io/SFC-Recomp/) has a walkthrough, battle
maps, units, souls, chains and combo specials.

## Building from source

The release carries everything it needs, but you can also build from this repository. See
[docs/release.md](docs/release.md) and the notes in [docs/](docs/): the native graphics backend
([native-gs-plan.md](docs/native-gs-plan.md)), audio ([native-audio-plan.md](docs/native-audio-plan.md)), the file
system ([native-fs-contract.md](docs/native-fs-contract.md)) and web performance
([web-renderer-plan.md](docs/web-renderer-plan.md)).

## Contributing

Bug reports, translations and pull requests are welcome. Translations are shared as language packs, never as the
game's script (see [lang/README.md](lang/README.md)). Never commit or attach game files, disc images, save states or
recompiled code: `python3 tools/release/check_no_game_data.py --git . PS2Recomp` refuses them, and CI runs it too.

## Credits

- [PS2Recomp](https://github.com/ran-j/PS2Recomp) by ran-j and contributors, the static recompiler this is built on.
- [SDL3](https://libsdl.org/), [FFmpeg](https://ffmpeg.org/) (LGPL build, for the movies) and
  [Dear ImGui](https://github.com/ocornut/imgui).
