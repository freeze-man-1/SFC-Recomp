# Changelog

## 0.8.0

- **Fixed: some special attacks dropping to about 20 frames per second on a phone** (Hiro's second special, with the red
  whirl). The game draws these effects into a separate picture first, and the renderer fetched that picture back from
  the graphics chip for every frame because of a rounding error at its edge. It now stays on the chip.
- **Smoother camera turns in battle, and far less graphics memory.** The game keeps moving the same textures around
  in the PS2's video memory, and each move was treated as a new texture: turning the camera in one room decoded and
  uploaded thousands of copies, up to 900 MB. Textures are now recognised by what they show. Same picture; the same
  turn needs about 50 textures and 7 MB.
- **Android: fixed the sound staying off after a phone call** (or another app) interrupted the game. The game now
  opens the sound output again whenever it returns to the screen.
- **Fixed: battle music stopping for the rest of the battle** after a special attack that plays a movie.
- **Cutscene text keeps up with the voices in translations.** The game types its text at a fixed speed made for
  Japanese, so 49 of the 804 English cutscene lines vanished before they were finished. A line that would run late
  is now typed faster, so it is complete with time left to read. Lines that fit, and Japanese, keep their speed.
- **Fixed: the last movie subtitle staying on screen** after a movie was skipped with Start. Subtitles are now
  cleared whenever a movie ends.
- **Names follow Spectral Force 3's English release.** Characters, places, titles and items in the field guide and the
  route notes use the official spellings (Jadou, Bayard, Ludora, Flauster, Phantom Band and many more).
- **Field guide: a Cast tab** with 92 story characters by faction, each with a short description free of late-story
  twists and a link to the unit's stats.
- To get these fixes, build the game again with the new launcher; for Android, also make a new game file and choose it
  in the app ("Change game file").

## 0.7.8

- **Movie subtitles.** A language pack can now carry subtitles for the story and special-attack movies
  (`movies/*.srt`). F10 > Game > Movie subtitles shows them or hides them, puts them at the bottom or top of the
  picture or in a strip under it (the picture is made a little smaller), and sets the text size. The English pack
  has subtitles for 57 movies.
- **PS2 disc with subtitles (optional).** `make_en_iso.py --movie-subtitles` burns the subtitles into the
  movies of the English disc image, for a real PS2 or an emulator (`--subtitle-position top` to put them at the
  top). Off by default; the movies stay the same size, and the sound is untouched.
- **Language pack tools for subtitles.** `pack.py` exports the `.srt` files (and an optional font) into the
  `.sfclang`, installs them, and refuses a malformed file or one that still holds Japanese; `pack.py info` counts
  them. `build.py` checks them when it builds the language, and `python3 tools/lang/subtitles.py check <code>`
  lists the subtitled movies and any problems. The English pack zip carries the subtitles, and its install guide
  explains them. Documented in `lang/README.md` (Movie subtitles) and `docs/english-iso.md`.
- **Movie transcription tool** (`tools/lang/movie_transcribe.py`): writes a timed Japanese draft subtitle file for
  every movie from your own disc, with Whisper speech recognition run on your computer, ready to translate.
- **Fixed: Windows build stopping with `GIT_EXECUTABLE-NOTFOUND`** when the release's `bin/ps2_recomp.exe` was
  missing (an antivirus may remove it). The build then compiles the recompiler itself, and the release now carries
  the sources that needs (ELFIO, toml11, fmt, libdwarf, rabbitizer), so Git is still not needed. If a source is
  missing and Git is not installed, the launcher now says so plainly instead of failing inside CMake.
- **Fixed: Windows build stopping with `'charmap' codec can't decode`.** The build's scripts read and write their
  files as UTF-8 now, whatever the system's code page.
- The Android game file build makes the same check for missing third-party sources.
- There is no 0.7.7: the version after 0.7.6 is 0.7.8.

## 0.7.6

- **Fixed: slowdown after an attack.** Releasing an attack in battle (and loading a save state in the middle of
  one) dropped the game to 35-50 fps for about four seconds, worst on phones and at high render scales. The GPU
  renderer wrongly thought an effect texture at the top of the PS2's video memory overlapped the screen, so each
  time the game refreshed that texture it stopped to copy the screen back from the graphics card. Now a steady
  60 fps, at 4x on a phone too. On every platform.
- **Shader cache.** The renderer keeps the shaders it compiles (in `shadercache/` next to your saves) and builds
  the ones the game uses while the logos play, so no effect has to compile in the middle of a battle. After a
  graphics driver update they are rebuilt once at start.
- The performance log (`PS2X_PERF_LOG=1`) shows shader builds; the profiler works better on Android.

## 0.7.5

- **Fixed:** skinned models (the Zombie, for example) flickering and losing their body in the unit profile view
  (Triangle on a unit in battle). On every platform.
- **Android app** (`sfc-recomp-android-arm64.apk`): your PC makes the game file (launcher step 6), and the phone
  or tablet plays it with on-screen PS2 controls or a controller. It also shows up on Android TV boxes and is
  signed with the project's release key, so RecompLauncher on Android can install and update it.
- **Clearer English letters:** DejaVu Sans at 18 px, bundled with the tools.
- **Widescreen "Fit screen"** shape, and phone defaults that fill the screen.
- Faster mesh drawing, and `make_en_iso` warns when the build folder holds only part of the translation.
