package io.github.freeze_man_1.sfcrecomp;

import android.content.Context;
import android.os.Build;

import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/**
 * Copies a game file into the app as it reads it (it can be 3 GB, so it is never stored twice).
 *
 * The game file is an uncompressed ustar archive made by tools/setup/android.py on the player's PC:
 * sfc-android.json first, then lib/libsfcgame.so, disc/... and lang/... .
 */
final class GameFileInstaller {
    /** The game file layout this app reads (tools/setup/android.py FORMAT). */
    static final int FORMAT = 1;

    interface Progress {
        void update(long done, long total);

        boolean cancelled();
    }

    static final class Failure extends IOException {
        Failure(String message) {
            super(message);
        }
    }

    private GameFileInstaller() {}

    static String formatMessage(int format) {
        if (format > FORMAT)
            return "This game file was made by a newer launcher. Update this app, then choose it again.";
        return "This game file was made by an older launcher. Make it again on your PC with the current launcher.";
    }

    /** Reads the archive from in and installs it; returns its manifest. Throws Failure with a message for the player. */
    static JSONObject install(Context c, InputStream raw, Progress progress) throws Exception {
        InputStream in = new BufferedInputStream(raw, 1 << 20);
        byte[] header = new byte[512];
        if (!readHeader(in, header) || !GameFiles.MANIFEST.equals(name(header)) || size(header) > (1 << 20))
            throw new Failure("This is not a game file for this app. On your PC, the launcher's \"Make the Android "
                    + "game file\" makes it (sfc-android.sfcgame).");
        byte[] mb = new byte[(int) size(header)];
        readFully(in, mb, mb.length);
        skipPadding(in, mb.length);
        JSONObject manifest = new JSONObject(new String(mb, StandardCharsets.UTF_8));

        int format = manifest.optInt("format", 0);
        if (format != FORMAT)
            throw new Failure(formatMessage(format));
        String abi = manifest.optString("abi");
        if (!Arrays.asList(Build.SUPPORTED_ABIS).contains(abi))
            throw new Failure("This game file is for " + abi + " devices; this one runs "
                    + String.join(", ", Build.SUPPORTED_ABIS) + ".");
        if (manifest.optInt("min_api", 0) > Build.VERSION.SDK_INT)
            throw new Failure("This game file needs Android API level " + manifest.optInt("min_api") + " or later.");
        final long total = manifest.optLong("bytes", 0);
        final String library = manifest.optString("library", "lib/" + GameFiles.LIBRARY);

        // The old game goes (not the saves): its space counts as free.
        File data = GameFiles.dataDir(c);
        long old = GameFiles.treeSize(GameFiles.discDir(c)) + GameFiles.treeSize(GameFiles.langDir(c))
                + GameFiles.treeSize(GameFiles.codeDir(c));
        long free = data.getUsableSpace() + old;
        if (free < total + (64L << 20))
            throw new Failure("Not enough free space: the game needs " + (total >> 20) + " MB, and "
                    + (free >> 20) + " MB are free.");
        GameFiles.uninstall(c);

        File code = GameFiles.codeDir(c);
        byte[] buf = new byte[1 << 20];
        long done = 0;
        progress.update(0, total);
        while (readHeader(in, header)) {
            if (progress.cancelled())
                throw new Failure("Cancelled.");
            String name = name(header);
            long size = size(header);
            char type = (char) header[156];
            File dest = null;
            if (name.contains("..") || name.startsWith("/") || name.contains("\\")) {
                throw new Failure("The game file is damaged (bad name " + name + ").");
            } else if (name.equals(library)) {
                dest = new File(code, GameFiles.LIBRARY);
            } else if (name.startsWith("disc/") || name.startsWith("lang/")) {
                dest = new File(data, name);
            }
            if (dest != null && type == '5') {
                dest.mkdirs();
                dest = null;
            } else if (type != '0' && type != 0) {
                dest = null; // links and extended headers: not made by android.py
            }
            if (dest == null) {
                skip(in, size);
                skipPadding(in, size);
                continue;
            }
            File parent = dest.getParentFile();
            if (parent != null && !parent.isDirectory() && !parent.mkdirs())
                throw new Failure("Cannot write to " + parent);
            try (OutputStream out = new FileOutputStream(dest)) {
                long left = size;
                while (left > 0) {
                    int n = in.read(buf, 0, (int) Math.min(buf.length, left));
                    if (n < 0)
                        throw new Failure("The game file ends early: copy it to this device again.");
                    out.write(buf, 0, n);
                    left -= n;
                    done += n;
                    progress.update(done, total);
                    if (progress.cancelled())
                        throw new Failure("Cancelled.");
                }
            }
            skipPadding(in, size);
        }

        File lib = GameFiles.library(c);
        if (!lib.isFile() || !GameFiles.elf(c).isFile())
            throw new Failure("The game file is incomplete (no game library or no " + GameFiles.ELF + ").");
        lib.setWritable(false, false); // loaded code stays read-only
        writeDefaultSettings(data, manifest.optString("language", "ja"));
        new File(data, "mc0").mkdirs();
        new File(data, "states").mkdirs();
        // Last: its presence means the copy finished.
        try (OutputStream out = new FileOutputStream(GameFiles.manifest(c))) {
            out.write(mb);
        }
        return manifest;
    }

    /** The language the PC's launcher had chosen, for a first start (an existing settings.ini is kept). */
    private static void writeDefaultSettings(File data, String language) throws IOException {
        File ini = new File(data, "settings.ini");
        if (ini.exists() || language.isEmpty() || language.equals("ja"))
            return;
        try (OutputStream out = new FileOutputStream(ini)) {
            out.write(("[game]\nlanguage = " + language + "\n").getBytes(StandardCharsets.UTF_8));
        }
    }

    private static boolean readHeader(InputStream in, byte[] h) throws IOException {
        int n = 0;
        while (n < 512) {
            int r = in.read(h, n, 512 - n);
            if (r < 0) {
                if (n == 0)
                    return false;
                throw new Failure("The game file ends early: copy it to this device again.");
            }
            n += r;
        }
        for (byte b : h)
            if (b != 0)
                return true;
        return false; // the end-of-archive block
    }

    private static String cstr(byte[] h, int off, int len) {
        int end = off;
        while (end < off + len && h[end] != 0)
            end++;
        return new String(h, off, end - off, StandardCharsets.UTF_8);
    }

    private static String name(byte[] h) {
        String name = cstr(h, 0, 100);
        if (cstr(h, 257, 6).startsWith("ustar")) {
            String prefix = cstr(h, 345, 155);
            if (!prefix.isEmpty())
                name = prefix + "/" + name;
        }
        return name;
    }

    private static long size(byte[] h) {
        if ((h[124] & 0x80) != 0) { // base-256 (files over 8 GB)
            long v = 0;
            for (int i = 125; i < 136; i++)
                v = (v << 8) | (h[i] & 0xff);
            return v;
        }
        String s = cstr(h, 124, 12).trim();
        return s.isEmpty() ? 0 : Long.parseLong(s, 8);
    }

    private static void readFully(InputStream in, byte[] b, int len) throws IOException {
        int n = 0;
        while (n < len) {
            int r = in.read(b, n, len - n);
            if (r < 0)
                throw new Failure("The game file ends early: copy it to this device again.");
            n += r;
        }
    }

    private static void skip(InputStream in, long len) throws IOException {
        byte[] tmp = new byte[8192];
        while (len > 0) {
            int r = in.read(tmp, 0, (int) Math.min(tmp.length, len));
            if (r < 0)
                throw new Failure("The game file ends early: copy it to this device again.");
            len -= r;
        }
    }

    private static void skipPadding(InputStream in, long size) throws IOException {
        long pad = (512 - (size % 512)) % 512;
        skip(in, pad);
    }
}
