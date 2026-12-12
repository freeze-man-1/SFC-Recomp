# Android

Spectral Force Chronicle (recompiled) runs on 64-bit Android phones, tablets and Android TV boxes: **your PC builds,
the phone plays.** The PC can be Windows or Linux (or a Mac): the launcher does every step, including downloading
the Android NDK.

In short:

1. On the PC: set the game up in the launcher as usual (choose your disc, **Build**).
2. Still in the launcher: **6. Android phone or tablet → Make the Android game file** (it offers to download the
   NDK the first time).
3. On the device: install `sfc-recomp-android-arm64.apk` from the release (or through RecompLauncher on the device),
   copy `sfc-android.sfcgame` over and choose it in the app.

- The **Android app** (`sfc-recomp-android-arm64.apk`, from the releases) holds no game. It is SDL 3's Android glue
  and a setup screen.
- Your **PC** compiles the game for Android from your own disc, the same way it builds the desktop game, and packs it
  into one **game file** (`sfc-android.sfcgame`, about 3 GB): the game library, the disc's files and your language
  builds.
- You copy that file to the device once and choose it in the app. The app copies it into its own storage.

The game file is made from your copy of the game. Keep it to your own devices: never upload or share it.

## Requirements

- Android 8.0 (API 26) or later, 64-bit ARM (arm64-v8a), OpenGL ES 3.0. About 3.5 GB free while copying in.
- On the PC: the game already set up in the launcher (steps 1 and 2), and the Android NDK. The launcher downloads the
  NDK (r28c, about 750 MB, 2 GB unpacked, into `deps/android-ndk`) after you accept Google's
  [Android SDK License Agreement](https://developer.android.com/studio/terms). An NDK you already have (r27 or later)
  is used instead when `ANDROID_NDK_HOME` points to it or it is in the Android SDK's `ndk/` folder.
- Linux and macOS also need Ninja or make; the Windows release carries Ninja.
- Movies: the release carries FFmpeg built for Android (`deps/ffmpeg-android`, the same small LGPL decoder as the
  desktop's, as static libraries). In a checkout without it, Linux and macOS build it on the first Android build
  (`tools/release/build_ffmpeg.py --android <NDK>`); without it the movies are skipped on the phone.

## Making the game file

In the launcher: **6. Android phone or tablet → Make the Android game file**. It takes from about 20 minutes to an
hour. The result is `game-android/sfc-android.sfcgame` in the launcher's folder (**Open its folder**). The language
chosen in step 3 is the one the phone starts in; every language you installed goes along.

Without the window:

```bash
sfc-launcher --make-android               # add --install-ndk to download the NDK (you accept its licence)
```

or, from a checkout:

```bash
python3 tools/setup/android.py install-ndk
python3 tools/setup/build_game.py --target android-arm64 --elf <disc folder>/SLPM_659.67 --lang <lang folder> --language en
```

`build_game.py` runs the usual steps 1–4 (the recompiled C++ is shared with the desktop build, so they are skipped
when the desktop game was built from the same files), then compiles PS2Recomp's runtime and the game with the NDK into
`libsfcgame.so` (`build/game-android-arm64`) with the movie decoder linked in, strips it and packs the game file. `--reuse-sources` (development) uses
whatever `tools/regen.sh` placed in PS2Recomp as it is.

`python3 tools/setup/android.py info sfc-android.sfcgame` prints what a game file holds.

## On the device

1. Install the APK (allow installing from your browser or file manager when Android asks).
2. Copy `sfc-android.sfcgame` to the device, for example over USB into `Download`.
3. Open **SFC Recomp**, press **Choose the game file…** and pick it. The copy takes a few minutes; keep the screen on.
   Afterwards you can delete the file you copied over.
4. The game starts. From then on the app starts straight into the game.

To install a newer game file (after an update, or to change languages): long-press the app's icon → **Change game
file**. Saves are kept.

Controls: the on-screen DualShock-style buttons appear on touch screens (`input.touch_overlay`, see
[touch-controls.md](touch-controls.md)); a Bluetooth or USB controller works too. On an Android TV box (NVIDIA
Shield, Chromecast with Google TV and the like) the app is on the TV's home screen and is played with a controller;
the setup screen's buttons work with the D-pad. In portrait the picture is at the
top with the controls below; in landscape the controls are over the picture. The app follows the device's rotation.

## Where things are

| What | Where |
|---|---|
| Game library | the app's internal storage, `files/game/libsfcgame.so` (Android runs code only from there) |
| Disc files, language builds | `Android/data/io.github.freeze_man_1.sfcrecomp/files/disc`, `…/lang` |
| Memory card, save states | `…/files/mc0`, `…/files/states` |
| Settings, log | `…/files/settings.ini`, `…/files/sfc-game.log` |

`…/files` is the app's folder on the shared storage (`getExternalFilesDir`), which a PC sees over USB
(`adb pull /sdcard/Android/data/io.github.freeze_man_1.sfcrecomp/files/sfc-game.log`). Uninstalling the app deletes it,
saves included: copy `mc0` and `states` first.

## How it fits together

- `android/` (this repository): the Gradle project. `SetupActivity` asks for the file (`ACTION_OPEN_DOCUMENT`) and
  `GameFileInstaller` unpacks it as it reads (a plain ustar archive, never stored twice). `GameActivity` extends SDL's
  `SDLActivity`: it loads the APK's `libSDL3.so`, sets `PS2X_CONFIG_DIR`, `PS2X_DATA_DIR`, `PS2X_MC_DIR`,
  `PS2X_STATE_DIR` and `PS2X_LOG_FILE`, and has SDL run `SDL_main` from `files/game/libsfcgame.so` with the disc's
  `SLPM_659.67` as its argument. It allows landscape and portrait.
- The game library links SDL 3 as a shared library (`PS2X_ANDROID_SDL` in PS2Recomp's `ps2xRuntime/CMakeLists.txt`),
  so the app's `libSDL3.so` is the one SDL in the process. Both are SDL **3.2.8**; a newer 3.x app also works (SDL 3
  keeps its ABI).
- The runtime is compiled into the game library on the PC, not into the APK: it is built together with the code made
  from the disc (same PS2Recomp revision, same headers), so the two can never disagree. CI compiles the runtime for
  Android on every push to check that it builds.
- PS2Recomp on ARM: the SSE intrinsics go through sse2neon (`ps2xRuntime/include/ps2_simd.h`,
  `ps2xRuntime/third_party/sse2neon`, with its precise min/max, division, square root and dot product). x86 builds
  include the same compiler headers as before.
- The game file's layout has a version (`FORMAT` in `tools/setup/android.py` and `GameFileInstaller.java`). The app
  refuses a file of another format and says which side to update.

## RecompLauncher

The APK follows RecompLauncher's Android rules, so RecompLauncher on a phone or TV box can install and update it from
the GitHub release:

- it is signed with the project's release key, the same for every release (CI, from the repository's secrets);
- `versionCode` goes up with every build (the workflow's run number) and `versionName` is the release's version;
- the name says `android` and `arm64` (`sfc-recomp-android-arm64.apk`), it carries only `arm64-v8a` code, and it is
  the APK itself, attached to the same release as the PC bundles;
- a normal launcher activity, plus `LEANBACK_LAUNCHER`, a TV banner and the touch screen marked as not required for
  Android TV.

The game file is still made on the PC (RecompLauncher's PC app builds the desktop game; the Android game file comes
from this project's launcher, step 6).

Not wired up: cloud saves for the phone. The saves are in the app's own folder (`Android/data/…/files/mc0`), which
`android_saves` cannot name, and RecompLauncher's "save door" (a Java file that opens such folders to it) is GPL-3.0
while this project is MIT. Copy `mc0` over USB to move saves between devices; a memory card from the PC works on the
phone and back.

## Not yet

- No x86_64 Android build. An x86_64 emulator runs the arm64 app through its ARM translation, slowly.

## Building the app

Players never need to: the APK holds no game, so the one from the release works with every game file. CI
(`.github/workflows/release.yml`, job `android`) builds `sfc-recomp-android-arm64.apk` on every push and attaches it
to tagged releases.

To build it yourself, on Linux or Windows, you need JDK 17 or 21 and the Android SDK (Android Studio installs both, or
the command-line tools with `sdkmanager "platforms;android-35" "build-tools;35.0.0"`; Gradle installs NDK
28.2.13676358 itself). Set `ANDROID_HOME` to the SDK, or write `sdk.dir=<the SDK folder>` into `android/local.properties`.

```bash
git clone --depth 1 --branch release-3.2.8 https://github.com/libsdl-org/SDL.git deps/fetchcontent/sdl3-src   # once, if PS2Recomp's build has not fetched it
cd android
./gradlew assembleRelease          # Windows: gradlew.bat assembleRelease
```

The APK is `android/app/build/outputs/apk/release/app-release.apk`; install it with
`adb install -r app/build/outputs/apk/release/app-release.apk`.

`-Psdl3.dir=<folder>` uses SDL from elsewhere. Release signing reads `SFC_ANDROID_KEYSTORE`,
`SFC_ANDROID_KEYSTORE_PASSWORD`, `SFC_ANDROID_KEY_ALIAS` and `SFC_ANDROID_KEY_PASSWORD`; without them the debug key
signs, and an APK signed with one key cannot update one signed with another: to put your own build over the release's
app (or the other way round), uninstall first, after copying `mc0` and `states` off the device. The project's release
key is kept by the maintainer, outside the repository; losing it would mean every player uninstalling once.
