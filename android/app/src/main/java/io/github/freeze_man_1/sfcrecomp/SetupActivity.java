package io.github.freeze_man_1.sfcrecomp;

import android.app.Activity;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Bundle;
import android.provider.OpenableColumns;
import android.util.Log;
import android.util.TypedValue;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.InputStream;

/**
 * The first screen. With the game file in place it starts the game at once; otherwise (or from the "Change game file"
 * shortcut) it explains where the game comes from and copies in the file the player chooses.
 */
public class SetupActivity extends Activity {
    static final String ACTION_CHOOSE = "io.github.freeze_man_1.sfcrecomp.CHOOSE_GAME_FILE";
    private static final String TAG = "SFCSetup";
    private static final int PICK_GAME_FILE = 1;

    private TextView status;
    private ProgressBar bar;
    private Button choose, play, cancel;
    private volatile boolean cancelRequested;
    private Thread worker;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        boolean asked = getIntent() != null && ACTION_CHOOSE.equals(getIntent().getAction());
        String problem = GameFiles.problem(this);
        if (problem == null && !asked && saved == null) {
            startGame();
            return;
        }
        buildUi();
        showState(problem);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
    }

    private void startGame() {
        startActivity(new Intent(this, GameActivity.class));
        finish();
    }

    private int dp(int v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    private void buildUi() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(24), dp(24), dp(24), dp(24));

        TextView title = new TextView(this);
        title.setText(R.string.setup_title);
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 22);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        box.addView(title);

        TextView intro = new TextView(this);
        intro.setText(R.string.setup_intro);
        intro.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        intro.setPadding(0, dp(16), 0, dp(16));
        box.addView(intro);

        choose = new Button(this);
        choose.setText(R.string.setup_choose);
        choose.setOnClickListener(v -> pick());
        box.addView(choose);

        play = new Button(this);
        play.setText(R.string.setup_play);
        play.setOnClickListener(v -> startGame());
        box.addView(play);

        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(1000);
        bar.setPadding(0, dp(16), 0, 0);
        box.addView(bar);

        status = new TextView(this);
        status.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        status.setPadding(0, dp(8), 0, dp(8));
        box.addView(status);

        cancel = new Button(this);
        cancel.setText(R.string.setup_cancel);
        cancel.setOnClickListener(v -> cancelRequested = true);
        box.addView(cancel);

        TextView where = new TextView(this);
        where.setText(getString(R.string.setup_where, GameFiles.dataDir(this).getAbsolutePath()));
        where.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        where.setPadding(0, dp(24), 0, 0);
        box.addView(where);

        TextView note = new TextView(this);
        note.setText(R.string.setup_note);
        note.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        note.setPadding(0, dp(12), 0, 0);
        box.addView(note);

        ScrollView scroll = new ScrollView(this);
        scroll.addView(box);
        setContentView(scroll);
    }

    /** problem: null = installed, "" = nothing installed, else a message. */
    private void showState(String problem) {
        boolean busy = worker != null;
        choose.setEnabled(!busy);
        play.setVisibility(problem == null && !busy ? View.VISIBLE : View.GONE);
        cancel.setVisibility(busy ? View.VISIBLE : View.GONE);
        bar.setVisibility(busy ? View.VISIBLE : View.GONE);
        if (!busy)
            status.setText(problem == null ? getString(R.string.setup_ready) : problem);
    }

    private void pick() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.setType("*/*");
        startActivityForResult(i, PICK_GAME_FILE);
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == PICK_GAME_FILE && result == RESULT_OK && data != null && data.getData() != null)
            install(data.getData());
    }

    private long sizeOf(Uri uri) {
        try (Cursor c = getContentResolver().query(uri, new String[] { OpenableColumns.SIZE }, null, null, null)) {
            if (c != null && c.moveToFirst() && !c.isNull(0))
                return c.getLong(0);
        } catch (Exception e) {
            Log.w(TAG, "size of " + uri + ": " + e);
        }
        return -1;
    }

    private void install(final Uri uri) {
        cancelRequested = false;
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        status.setText(R.string.setup_checking);
        bar.setProgress(0);
        final long fileSize = sizeOf(uri);
        worker = new Thread(() -> {
            String error = null;
            try (InputStream in = getContentResolver().openInputStream(uri)) {
                if (in == null)
                    throw new GameFileInstaller.Failure("The file cannot be opened.");
                final long[] shown = { -1 };
                GameFileInstaller.install(this, in, new GameFileInstaller.Progress() {
                    @Override
                    public void update(long done, long total) {
                        long t = total > 0 ? total : fileSize;
                        long mb = done >> 20;
                        if (mb == shown[0])
                            return;
                        shown[0] = mb;
                        runOnUiThread(() -> {
                            bar.setProgress(t > 0 ? (int) (done * 1000 / t) : 0);
                            status.setText(getString(R.string.setup_copying, (int) (done >> 20), (int) (t >> 20)));
                        });
                    }

                    @Override
                    public boolean cancelled() {
                        return cancelRequested;
                    }
                });
            } catch (GameFileInstaller.Failure e) {
                error = e.getMessage();
            } catch (Throwable e) {
                Log.e(TAG, "install", e);
                error = "Copying the game file failed: " + e;
            }
            if (error != null) {
                try {
                    GameFiles.uninstall(this); // nothing half-copied stays
                } catch (Exception ignored) {
                }
            }
            final String message = error;
            runOnUiThread(() -> {
                worker = null;
                getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                if (message == null) {
                    status.setText(R.string.setup_done);
                    startGame();
                } else {
                    showState(message);
                }
            });
        }, "sfc-install");
        showState("");
        worker.start();
    }

    @Override
    public void onBackPressed() {
        if (worker != null)
            cancelRequested = true;
        else
            super.onBackPressed();
    }
}
