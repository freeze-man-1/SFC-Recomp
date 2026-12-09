# SFC-Recomp

**Play Spectral Force Chronicle (PS2, 2008) as a native PC game: 60 fps, widescreen, high resolution, an English
language pack, save states and fast-forward, with no emulator.**

[Download the latest release](https://github.com/freeze-man-1/SFC-Recomp/releases/latest) ·
[Field guide and walkthrough](https://freeze-man-1.github.io/SFC-Recomp/) ·
[How it works](docs/release.md)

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
- **Quality of life:** save states (F5 / F7), fast-forward up to 4x, keyboard and controller rebinding, and an
  options menu (F10) for everything, including a Performance tab.
- **Linux and Windows,** with a launcher that copies your disc, checks it, builds the game and starts it.
- **Field guide:** an original strategy guide with a walkthrough, battle maps, units, souls, chains and combo
  specials: <https://freeze-man-1.github.io/SFC-Recomp/>.

## Quick start

1. Get your own copy of **Spectral Force Chronicle** (Japan, PS2, SLPM-65967) and make an `.iso` of it, or copy its
   files to a folder. No BIOS is needed.
2. Download the [latest release](https://github.com/freeze-man-1/SFC-Recomp/releases/latest) for Linux or Windows
   and unpack it.
3. Start `sfc-launcher`, choose your disc, press **Build** (15 minutes to an hour, once), then **Play**.

Requirements, controls and where files are kept are in [docs/release.md](docs/release.md).

## Web version (experimental, local only)

The game can also be built for the browser (WebAssembly + WebGL2) and played in Chrome at 60 fps. Like the PC
version it is built on your own machine from your own disc, and it is served only from your own computer at
`127.0.0.1`. There is no hosted copy to play online, and there never will be one: the build contains code made from
the game.

```bash
tools/web/build_web.sh
```

```bash
tools/web/serve.py
```

Then open <http://127.0.0.1:8642/> and choose your disc folder. The files stay in your browser's private storage.
Details: [docs/web.md](docs/web.md).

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
