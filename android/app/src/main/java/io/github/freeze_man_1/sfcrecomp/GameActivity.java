package io.github.freeze_man_1.sfcrecomp;

import android.content.pm.ActivityInfo;

import org.libsdl.app.SDLActivity;

import java.io.File;

/**
 * The game: SDL's activity, running SDL_main from the game library the game file brought (not from the APK).
 * libSDL3.so comes from the APK; the game library links it, so both use the one SDL.
 */
public class GameActivity extends SDLActivity {
    @Override
    protected String[] getLibraries() {
        return new String[] { "SDL3" };
    }

    @Override
    protected String getMainSharedObject() {
        return GameFiles.library(this).getAbsolutePath();
    }

    @Override
    protected String[] getArguments() {
        return new String[] { GameFiles.elf(this).getAbsolutePath() };
    }

    @Override
    protected void main() {
        // Where the runtime keeps its files (read with getenv while it starts; see docs/android.md).
        File data = GameFiles.dataDir(this);
        File mc0 = new File(data, "mc0");
        File states = new File(data, "states");
        mc0.mkdirs();
        states.mkdirs();
        GameFiles.addPhoneDefaults(data);
        nativeSetenv("PS2X_CONFIG_DIR", data.getAbsolutePath());
        nativeSetenv("PS2X_DATA_DIR", data.getAbsolutePath());
        nativeSetenv("PS2X_MC_DIR", mc0.getAbsolutePath());
        nativeSetenv("PS2X_STATE_DIR", states.getAbsolutePath());
        nativeSetenv("PS2X_LOG_FILE", new File(data, "sfc-game.log").getAbsolutePath());
        // Development: env.txt in the data folder (put there over USB) holds more NAME=value lines, one per line;
        // "{data}" in a value is the data folder.
        File extra = new File(data, "env.txt");
        if (extra.isFile()) {
            try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(extra))) {
                for (String line; (line = r.readLine()) != null;) {
                    line = line.trim();
                    int eq = line.indexOf('=');
                    if (line.isEmpty() || line.startsWith("#") || eq <= 0)
                        continue;
                    nativeSetenv(line.substring(0, eq).trim(),
                            line.substring(eq + 1).trim().replace("{data}", data.getAbsolutePath()));
                }
            } catch (java.io.IOException e) {
                android.util.Log.w("SFCGame", "env.txt: " + e);
            }
        }
        super.main();
    }

    /** Landscape and portrait, following the device and the player's rotation lock (the window is not resizable). */
    @Override
    public void setOrientationBis(int w, int h, boolean resizable, String hint) {
        setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_FULL_USER);
    }
}
