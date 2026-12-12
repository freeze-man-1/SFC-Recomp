package io.github.freeze_man_1.sfcrecomp;

import android.content.Context;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;

/**
 * Where the game file's parts go once copied in.
 *
 * The game library must be in the app's internal storage (Android loads code only from there), in files/game/.
 * Everything else (the disc's files, language builds, saves, save states, settings.ini and sfc-game.log) is in the
 * app's folder on the shared storage, Android/data/<package>/files, which a PC sees over USB; internal storage when
 * there is none.
 */
final class GameFiles {
    static final String MANIFEST = "sfc-android.json";
    static final String LIBRARY = "libsfcgame.so";
    static final String ELF = "SLPM_659.67";

    private GameFiles() {}

    static File codeDir(Context c) {
        return new File(c.getFilesDir(), "game");
    }

    static File library(Context c) {
        return new File(codeDir(c), LIBRARY);
    }

    /** The installed game file's manifest: written last, so it is there only when the copy finished. */
    static File manifest(Context c) {
        return new File(codeDir(c), MANIFEST);
    }

    static File dataDir(Context c) {
        File external = c.getExternalFilesDir(null);
        return external != null ? external : c.getFilesDir();
    }

    static File discDir(Context c) {
        return new File(dataDir(c), "disc");
    }

    static File langDir(Context c) {
        return new File(dataDir(c), "lang");
    }

    static File elf(Context c) {
        return new File(discDir(c), ELF);
    }

    /** Null when a usable game file is installed; "" when none is; else what is wrong with it (for the setup screen). */
    static String problem(Context c) {
        File m = manifest(c);
        if (!m.isFile())
            return "";
        try {
            JSONObject j = readManifest(m);
            int format = j.optInt("format", 0);
            if (format != GameFileInstaller.FORMAT)
                return GameFileInstaller.formatMessage(format);
        } catch (Exception e) {
            return "The installed game file cannot be read (" + e.getMessage() + "). Choose it again.";
        }
        if (!library(c).isFile() || !elf(c).isFile())
            return "Part of the installed game file is missing. Choose it again.";
        return null;
    }

    static JSONObject readManifest(File f) throws Exception {
        try (InputStream in = new FileInputStream(f)) {
            byte[] b = new byte[(int) Math.min(f.length(), 1 << 20)];
            int n = 0;
            while (n < b.length) {
                int r = in.read(b, n, b.length - n);
                if (r < 0)
                    break;
                n += r;
            }
            return new JSONObject(new String(b, 0, n, StandardCharsets.UTF_8));
        }
    }

    /**
     * Phone defaults that differ from the desktop's, added to settings.ini once (a value already there, the player's
     * own choice included, is kept): render scale 2, so text uses the language's high-resolution glyphs (HDFONT.BIN,
     * used only above scale 1).
     */
    static void addPhoneDefaults(File data) {
        File ini = new File(data, "settings.ini");
        try {
            String text = "";
            if (ini.isFile()) {
                byte[] b = new byte[(int) Math.min(ini.length(), 1 << 20)];
                try (InputStream in = new FileInputStream(ini)) {
                    int n = 0;
                    while (n < b.length) {
                        int r = in.read(b, n, b.length - n);
                        if (r < 0)
                            break;
                        n += r;
                    }
                    text = new String(b, 0, n, StandardCharsets.UTF_8);
                }
            }
            // [display] keys a phone wants when the player has not set them: HD fonts need a render scale above 1,
            // a widescreen picture should fill the phone's long screen (used once widescreen is turned on), and the
            // game covers the whole screen (borderless: SDL hides the status and navigation bars).
            String[][] defaults = {{"render_scale", "2"}, {"widescreen_shape", "fit"}, {"mode", "borderless"}};
            String before = text;
            for (String[] d : defaults) {
                if (java.util.regex.Pattern.compile("(?m)^\\s*" + d[0] + "\\s*=").matcher(text).find())
                    continue;
                java.util.regex.Matcher m = java.util.regex.Pattern.compile("(?m)^\\s*\\[display\\]\\s*$").matcher(text);
                String line = d[0] + " = " + d[1] + "\n";
                if (m.find()) {
                    int at = m.end();
                    if (at < text.length() && text.charAt(at) == '\r')
                        at++;
                    if (at < text.length() && text.charAt(at) == '\n')
                        at++;
                    else
                        line = "\n" + line;
                    text = text.substring(0, at) + line + text.substring(at);
                } else {
                    text = text + (text.isEmpty() || text.endsWith("\n") ? "" : "\n") + "[display]\n" + line;
                }
            }
            if (text.equals(before))
                return;
            try (java.io.OutputStream out = new java.io.FileOutputStream(ini)) {
                out.write(text.getBytes(StandardCharsets.UTF_8));
            }
        } catch (IOException e) {
            android.util.Log.w("SFCGame", "settings.ini defaults: " + e);
        }
    }

    /** Removes the installed game (not the saves, states or settings). */
    static void uninstall(Context c) throws IOException {
        manifest(c).delete();
        deleteTree(codeDir(c));
        deleteTree(discDir(c));
        deleteTree(langDir(c));
    }

    static long treeSize(File f) {
        if (f.isFile())
            return f.length();
        long n = 0;
        File[] list = f.listFiles();
        if (list != null)
            for (File x : list)
                n += treeSize(x);
        return n;
    }

    static void deleteTree(File f) throws IOException {
        File[] list = f.isDirectory() ? f.listFiles() : null;
        if (list != null)
            for (File x : list)
                deleteTree(x);
        if (f.exists() && !f.delete())
            throw new IOException("cannot delete " + f);
    }
}
