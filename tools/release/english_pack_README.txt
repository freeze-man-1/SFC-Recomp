SPECTRAL FORCE CHRONICLE - ENGLISH PACK
=======================================
Built {date}. Private copy: it holds game files rebuilt from the disc, so do not share it publicly.

Pick your platform below. Everything starts from your own copy of the Japanese PS2 disc, Spectral Force Chronicle
(SLPM-65967). Check your image before you start:

  Japanese image:  {source_size} bytes
                   MD5    {source_md5}
                   SHA-1  {source_sha1}
{image_checks}

How to get a checksum:  Windows   certutil -hashfile "file.iso" MD5
                        macOS     md5 "file.iso"
                        Linux     md5sum "file.iso"


WHAT IS IN THIS ZIP
-------------------
  {patch:<24}The disc patch (BPS): Japanese image -> English image. Small, and it works with any BPS patcher.
  lang/{lang}/build/          The built English files: text archives, font, high-resolution letters, LAYOUT.INI.
                          The PC port and the Android app read these. make_en_iso.py puts them into a disc image.
  lang/{lang}/*.po            The translation itself (edit these to change the text).
  lang/{lang}/images.json     Menu words that are pictures, redrawn in English.
  lang/{lang}/movies/         English subtitles for the story movies and the special-move clips (.srt).
  tools/make_en_iso.py    Makes the English image, or applies the patch (Python 3.8+, nothing to install).
  tools/lang/             The translation tools and the font the English letters are drawn from (DejaVu Sans).
  launcher/data/          The list of the original disc's files, used to check your image.
  screenshots/            English scenes from the PC port.

Keep the folders as they are: the scripts find each other by these paths.


1. PS2, PCSX2 OR ANY PS2 EMULATOR (Windows, macOS, Linux, Steam Deck, Android)
-----------------------------------------------------------------------------
Make an English disc image once, then play it anywhere a PS2 game runs.

  Easiest: a BPS patcher.
    - Windows and Linux: Floating IPS (Flips). Open it, choose "Apply Patch", pick sfc-{lang}.bps, then your
      Japanese .iso, then where to save the English .iso.
    - macOS: MultiPatch (from the Mac App Store or GitHub) does the same.
    - Any computer with Python 3.8 or newer (Windows: python.org, tick "Add python.exe to PATH"):
          python3 tools/make_en_iso.py --apply sfc-{lang}.bps "Japanese.iso" "English.iso"
      On Windows type  py  instead of  python3.
    The patch checks your image before it writes anything and checks the result afterwards. Compare the result
    with the English checksums above.

  Or build the image from the files in lang/{lang}/build (needs Python, same result):
          python3 tools/make_en_iso.py "Japanese.iso"
    The English image is written next to the original as "<name> [{lang}].iso". It copies, replaces the English
    files and reads every file back ("11 replaced, 152 byte-identical" is a complete English build).

  Movie subtitles (optional): the patch leaves the movies as they are. To have English subtitles drawn into them,
  build the image with  --movie-subtitles  added (needs ffmpeg; a few minutes more):
          python3 tools/make_en_iso.py "Japanese.iso" --movie-subtitles
    A PS2 cannot turn these subtitles off, so make the image without the option if you would rather not have them.
    --subtitle-position top  puts them at the top instead. The PC port and the Android app show the same subtitles
    over the movies, with a switch in F10 > Game.

  Then play it:
    - PCSX2 (Windows, macOS, Linux): add the English .iso to the game list.
    - Steam Deck: install PCSX2 from Discover in Desktop Mode (or with EmuDeck) and add the .iso.
    - Android: a PS2 emulator app can load the .iso. The PC port's Android app (section 3) runs faster.
    - Real PS2: load it with OPL from USB, SMB or an internal drive, or burn it to a DVD-R for a modded console.
      The image is 3.31 GB and still fits a single-layer DVD.

  The original image is never changed.


2. PC PORT: WINDOWS AND LINUX (SFC-Recomp)
------------------------------------------
The recompiled native game: 60 fps, widescreen, up to 4x resolution, save states, fast-forward.

  1. Download the SFC-Recomp release for Windows or Linux and unpack it (Linux needs Python 3.9+, CMake, GCC or
     Clang and the SDL packages: see docs/release.md in the release).
  2. Start sfc-launcher, choose your Japanese disc or .iso, press Build (15 minutes to an hour, once).
  3. Copy lang/{lang} from this zip into the launcher's language folder, replacing an older copy:
       Windows: %LOCALAPPDATA%\sfc-recomp\lang\{lang}
       Linux:   ~/.local/share/sfc-recomp/lang/{lang}
  4. Choose English in the launcher, then Play. F10 opens the options in the game; Display > Render scale 2 or
     more gives the smooth high-resolution letters.

  Browser version: in the launcher press Play in browser (it sends the language along).


3. ANDROID PHONE OR TABLET (the PC builds, the phone plays)
-----------------------------------------------------------
  1. Do section 2 on a PC first, including step 3 (the English files go into the game file).
  2. In the launcher: 6. Android phone or tablet > Make the Android game file (20 minutes to an hour).
     It writes game-android/sfc-android.sfcgame (about 3 GB).
  3. Install sfc-recomp-android-arm64.apk from the release on the phone, copy the .sfcgame file to the phone (for
     example into Download), open SFC Recomp and press "Choose the game file...".
  The on-screen PS2 controls appear on a touch screen; a Bluetooth or USB controller works too.

  To update only the English text later, no new game file is needed: copy lang/{lang}/build from this zip over
  Android/data/io.github.freeze_man_1.sfcrecomp/files/lang/{lang}/build on the phone (USB file transfer, or
  adb push lang/{lang}/build /sdcard/Android/data/io.github.freeze_man_1.sfcrecomp/files/lang/{lang}/), then close the
  app fully and start it again.


4. STEAM DECK
-------------
  - Simplest: the English image in PCSX2 (section 1).
  - The PC port: the Linux release runs in Desktop Mode. Building on the Deck needs the Linux build tools; SteamOS
    does not ship them, so use a container (distrobox) or build on another Linux PC. Not yet tried on a Deck.


NOTES
-----
  - Save states keep the font and pictures the game had loaded when they were saved. After updating the English
    files, start the game afresh and load your memory card save; states made from then on show the new text.
  - Memory card saves work across updates and between the English and Japanese versions.


5. CHANGE THE TRANSLATION AND MAKE THIS ZIP AGAIN
--------------------------------------------------
Edit lang/{lang}/*.po (Poedit, or any text editor). Then, in the SFC-Recomp source folder (with the disc's files in
disc/ and the Python packages Pillow and numpy installed):

    python3 tools/lang/fitcheck.py {lang} --all           checks every line fits its box
    python3 tools/release/make_english_pack.py --iso "Japanese.iso" --screenshots <folder of pictures>

The second command rebuilds the English files, makes the English image and its patch, measures the checksums,
writes this guide and packs dist/SFC-English-Pack.zip. Without --iso the zip has no patch.
