package com.cartoonstudio.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.text.Html;
import android.text.InputType;
import android.text.method.LinkMovementMethod;
import android.view.Menu;
import android.view.MenuItem;
import android.view.View;
import android.view.WindowManager;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends Activity {
    private static final int PICK = 1;
    private static final String DEFAULT_REPO = "abhishek01239/cartoon-animation-automation";
    private static final String DEFAULT_BRANCH = "master";
    private static final String[] VOICES = {"voice: keep / default", "boy", "girl", "girl2", "elder", "narrator",
            "villain", "monster", "ghost", "animal"};

    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;

    private Uri fileUri;
    private String fileName;
    private long fileSize = -1;
    private final List<String> targetIds = new ArrayList<>();      // "" = new character
    private final List<String> targetNames = new ArrayList<>();
    private boolean busy;

    private TextView repoLine, fileInfo, stage, log;
    private Spinner target, voice;
    private EditText name, role, personality, age, height;
    private Button send, openRun;
    private ProgressBar bar;
    private ImageView sheet;
    private LinearLayout progressCard;
    private String runUrl;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        setContentView(R.layout.activity_main);
        prefs = getSharedPreferences("studio", MODE_PRIVATE);
        repoLine = findViewById(R.id.repoLine);
        fileInfo = findViewById(R.id.fileInfo);
        stage = findViewById(R.id.stage);
        log = findViewById(R.id.log);
        target = findViewById(R.id.target);
        voice = findViewById(R.id.voice);
        name = findViewById(R.id.name);
        role = findViewById(R.id.role);
        personality = findViewById(R.id.personality);
        age = findViewById(R.id.age);
        height = findViewById(R.id.height);
        send = findViewById(R.id.send);
        openRun = findViewById(R.id.openRun);
        bar = findViewById(R.id.bar);
        sheet = findViewById(R.id.sheet);
        progressCard = findViewById(R.id.progressCard);

        voice.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item, VOICES));
        setTargets(new ArrayList<>(), new ArrayList<>());
        target.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override public void onItemSelected(AdapterView<?> p, View v, int pos, long id) {
                if (pos > 0 && name.getText().length() == 0) name.setText(targetNames.get(pos));
            }
            @Override public void onNothingSelected(AdapterView<?> p) { }
        });

        findViewById(R.id.pick).setOnClickListener(v -> {
            Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            i.addCategory(Intent.CATEGORY_OPENABLE);
            i.setType("*/*");
            startActivityForResult(i, PICK);
        });
        send.setOnClickListener(v -> startSend());
        openRun.setOnClickListener(v -> {
            if (runUrl != null) startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(runUrl)));
        });

        handleIncoming(getIntent());
        refreshHeader();
        if (token().isEmpty()) showSettings(true);
        else loadCast();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        handleIncoming(intent);
    }

    private void handleIncoming(Intent intent) {
        if (intent == null) return;
        Uri u = null;
        if (Intent.ACTION_SEND.equals(intent.getAction())) u = intent.getParcelableExtra(Intent.EXTRA_STREAM);
        else if (Intent.ACTION_VIEW.equals(intent.getAction())) u = intent.getData();
        if (u != null) setFile(u);
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (req == PICK && res == RESULT_OK && data != null && data.getData() != null) setFile(data.getData());
    }

    private void setFile(Uri u) {
        fileUri = u;
        fileName = "model";
        fileSize = -1;
        try (Cursor c = getContentResolver().query(u, null, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                int n = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                int s = c.getColumnIndex(OpenableColumns.SIZE);
                if (n >= 0) fileName = c.getString(n);
                if (s >= 0 && !c.isNull(s)) fileSize = c.getLong(s);
            }
        } catch (Exception ignored) { }
        String lower = fileName.toLowerCase(Locale.ROOT);
        boolean known = lower.matches(".*\\.(zip|rar|7z|tar|gz|tgz|blend|glb|gltf|fbx|obj|dae)$");
        fileInfo.setText(fileName + (fileSize > 0 ? "  ·  " + mb(fileSize) : "")
                + (known ? "" : "\n⚠ not a known 3D/zip type — it will be tried anyway"));
    }

    // ------------------------------------------------------------------ settings
    private String token() { return prefs.getString("token", ""); }
    private String repo() { return prefs.getString("repo", DEFAULT_REPO); }
    private String branch() { return prefs.getString("branch", DEFAULT_BRANCH); }
    /** The PRIVATE repo that receives uploads and holds the finished models (default branch). */
    private String assetsRepo() {
        String r = repo();
        String owner = r.contains("/") ? r.substring(0, r.indexOf('/')) : r;
        return prefs.getString("assets_repo", owner + "/cartoon-private-assets");
    }
    private GitHub gh() { return new GitHub(token(), repo(), branch()); }
    private GitHub assets() { return new GitHub(token(), assetsRepo(), ""); }

    private void refreshHeader() {
        repoLine.setText(token().isEmpty() ? "Not connected — tap ⋮ › Settings"
                : repo() + " (" + branch() + ")\n🔒 models go to " + assetsRepo());
    }

    @Override
    public boolean onCreateOptionsMenu(Menu menu) {
        menu.add(0, 1, 0, "Settings");
        menu.add(0, 2, 0, "Reload cast");
        return true;
    }

    @Override
    public boolean onOptionsItemSelected(MenuItem item) {
        if (item.getItemId() == 1) { showSettings(false); return true; }
        if (item.getItemId() == 2) { loadCast(); return true; }
        return super.onOptionsItemSelected(item);
    }

    private void showSettings(boolean first) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (18 * getResources().getDisplayMetrics().density);
        box.setPadding(pad, pad / 2, pad, 0);
        TextView help = new TextView(this);
        help.setText(Html.fromHtml("Connect the app to your GitHub repository with a <b>fine-grained token</b>:<br>"
                + "<a href=\"https://github.com/settings/personal-access-tokens/new\">github.com › Settings › Developer settings › "
                + "Fine-grained tokens</a><br>• Repository access: <i>cartoon-animation-automation</i> and your "
                + "<b>private</b> <i>cartoon-private-assets</i><br>"
                + "• Permissions: <b>Contents</b> read &amp; write, <b>Actions</b> read &amp; write<br>"
                + "The token stays on this phone.", Html.FROM_HTML_MODE_COMPACT));
        help.setMovementMethod(LinkMovementMethod.getInstance());
        EditText tok = new EditText(this);
        tok.setHint("github_pat_…");
        tok.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        tok.setText(token());
        EditText rp = new EditText(this);
        rp.setHint("owner/repository");
        rp.setText(repo());
        EditText br = new EditText(this);
        br.setHint("branch");
        br.setText(branch());
        EditText ar = new EditText(this);
        ar.setHint("private assets repo (owner/name)");
        ar.setText(assetsRepo());
        box.addView(help);
        box.addView(tok);
        box.addView(rp);
        box.addView(br);
        box.addView(ar);
        new AlertDialog.Builder(this)
                .setTitle(first ? "Welcome to Cartoon Studio" : "Settings")
                .setView(scrollable(box))
                .setPositiveButton("Save", (d, w) -> {
                    prefs.edit().putString("token", tok.getText().toString().trim())
                            .putString("repo", rp.getText().toString().trim().isEmpty() ? DEFAULT_REPO : rp.getText().toString().trim())
                            .putString("branch", br.getText().toString().trim().isEmpty() ? DEFAULT_BRANCH : br.getText().toString().trim())
                            .apply();
                    if (!ar.getText().toString().trim().isEmpty())
                        prefs.edit().putString("assets_repo", ar.getText().toString().trim()).apply();
                    refreshHeader();
                    testConnection();
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private View scrollable(View v) {
        ScrollView sv = new ScrollView(this);
        sv.addView(v);
        return sv;
    }

    private void testConnection() {
        worker.execute(() -> {
            try {
                String full = gh().whoAmI();
                GitHub a = assets();
                String priv;
                try {
                    priv = a.isPrivate() ? "🔒 " + a.repo + " is private ✓" : "⚠ " + a.repo + " is PUBLIC — make it private";
                } catch (GitHub.HttpError e) {
                    priv = "⚠ private assets repo " + a.repo + " not found for this token";
                }
                toast("Connected to " + full + "\n" + priv);
                loadCastNow();
            } catch (GitHub.HttpError e) {
                toast(e.code == 401 ? "Token not accepted (check it was copied fully)"
                        : e.code == 404 ? "Repository not found for this token" : e.getMessage());
            } catch (Exception e) {
                toast("No connection: " + e.getMessage());
            }
        });
    }

    // ------------------------------------------------------------------ cast
    private void loadCast() { worker.execute(this::loadCastNow); }

    private void loadCastNow() {
        if (token().isEmpty()) return;
        try {
            JSONObject cast = new JSONObject(new String(gh().rawFile("config/cast.json"), StandardCharsets.UTF_8));
            JSONArray chars = cast.getJSONArray("characters");
            List<String> ids = new ArrayList<>(), names = new ArrayList<>();
            for (int i = 0; i < chars.length(); i++) {
                JSONObject c = chars.getJSONObject(i);
                ids.add(c.getString("id"));
                names.add(c.optString("name", c.getString("id")));
            }
            ui.post(() -> setTargets(ids, names));
        } catch (Exception e) {
            toast("Could not read the cast: " + e.getMessage());
        }
    }

    private void setTargets(List<String> ids, List<String> names) {
        targetIds.clear(); targetNames.clear();
        targetIds.add(""); targetNames.add("");
        List<String> labels = new ArrayList<>();
        labels.add("➕ New character");
        for (int i = 0; i < ids.size(); i++) {
            targetIds.add(ids.get(i)); targetNames.add(names.get(i));
            labels.add("Replace " + names.get(i) + " (" + ids.get(i) + ")");
        }
        target.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item, labels));
    }

    private String characterId() {
        int pos = target.getSelectedItemPosition();
        if (pos > 0) return targetIds.get(pos);
        // No name typed: the id comes from the file name, and the name, role and personality are
        // chosen later from how the model looks (scripts/character_profile.py).
        String base = name.getText().toString().trim();
        if (base.isEmpty() && fileName != null) base = fileName.replaceAll("\\.[A-Za-z0-9]+$", "");
        String id = base.toLowerCase(Locale.ROOT).replaceAll("[_\\-.]+", " ")
                .replaceAll("\\b(cartoon|character|model|rigged|free|final|blend|fbx|obj|glb|3d|v\\d+)\\b", " ")
                .replaceAll("[^a-z0-9]+", "_").replaceAll("^_+|_+$", "");
        if (id.isEmpty()) id = "character";
        if (!id.isEmpty() && !Character.isLetter(id.charAt(0))) id = "char_" + id;
        if (id.length() > 28) id = id.substring(0, 28);
        // "New character" never overwrites someone already in the cast.
        String unique = id;
        for (int n = 2; targetIds.contains(unique); n++) unique = id + "_" + n;
        return unique;
    }

    // ------------------------------------------------------------------ send
    private void startSend() {
        if (busy) return;
        if (token().isEmpty()) { showSettings(true); return; }
        if (fileUri == null) { toast("Choose the model file first"); return; }
        String cid = characterId();
        if (cid.isEmpty()) { toast("Choose the model file first"); return; }
        if (fileSize <= 0) { toast("Can't read the file size — choose the file from Files / Downloads"); return; }
        if (fileSize > 2000L * 1024 * 1024) { toast("Files up to 2 GB"); return; }
        busy = true;
        send.setEnabled(false);
        progressCard.setVisibility(View.VISIBLE);
        sheet.setVisibility(View.GONE);
        openRun.setVisibility(View.GONE);
        log.setText("");
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        final String requestId = "r" + Long.toString(System.currentTimeMillis(), 36);
        final String nm = name.getText().toString().trim(), rl = role.getText().toString().trim();
        final String ps = personality.getText().toString().trim();
        final String vc = voice.getSelectedItemPosition() > 0 ? VOICES[voice.getSelectedItemPosition()] : "";
        final String ag = age.getText().toString().trim(), ht = height.getText().toString().trim();
        worker.execute(() -> pipeline(cid, requestId, nm, rl, ps, vc, ag, ht));
    }

    private void pipeline(String cid, String requestId, String nm, String rl, String ps, String vc, String ag, String ht) {
        GitHub g = gh();
        GitHub a = assets();
        try {
            setStage("Checking the private assets repo…", 0);
            try {
                if (!a.isPrivate()) throw new Exception(a.repo + " is PUBLIC. Models are only uploaded to a private "
                        + "repository: make it private on GitHub (Settings › Danger zone) and try again.");
            } catch (GitHub.HttpError e) {
                throw new Exception("Private assets repo " + a.repo + " not found. Create it (private, with a README) "
                        + "and give the token access to it.");
            }
            setStage("Uploading " + fileName + " to " + a.repo + " (private)…", 0);
            long rel = a.inboxRelease();
            String safe = fileName.replaceAll("[^A-Za-z0-9._-]+", "_");
            String asset = cid + "-" + requestId + "-" + safe;
            final long t0 = System.currentTimeMillis();
            long assetId;
            try (InputStream in = getContentResolver().openInputStream(fileUri)) {
                assetId = a.uploadAsset(rel, asset, in, fileSize, (done, total) -> {
                    double secs = Math.max(0.5, (System.currentTimeMillis() - t0) / 1000.0);
                    setStage(String.format(Locale.US, "Uploading… %s of %s (%.1f MB/s)", mb(done), mb(total),
                            done / 1048576.0 / secs), (int) (1000 * done / Math.max(1, total)) / 2);
                });
            }
            addLog("✓ uploaded " + mb(fileSize) + " (private)");
            setStage("Starting the automatic import…", 520);
            JSONObject inputs = new JSONObject()
                    .put("character_id", cid).put("asset_id", String.valueOf(assetId))
                    .put("name", nm).put("role", rl).put("personality", ps).put("voice", vc)
                    .put("age", ag).put("height", ht).put("request_id", requestId);
            try {
                g.dispatch(inputs);
            } catch (GitHub.HttpError e) {
                if (e.code == 404 || e.code == 422)
                    throw new Exception("The 'Add character' workflow is not on branch " + g.branch
                            + " yet. Merge the update into " + g.branch + " (or change the branch in Settings).");
                if (e.code == 403)
                    throw new Exception("The token may not start workflows: give it Actions read & write.");
                throw e;
            }
            JSONObject run = null;
            for (int i = 0; i < 60 && run == null; i++) {
                Thread.sleep(4000);
                run = g.findRun(requestId);
            }
            if (run == null) throw new Exception("GitHub did not start the workflow (is add-character.yml on branch "
                    + g.branch + "?)");
            long runId = run.getLong("id");
            runUrl = run.optString("html_url");
            ui.post(() -> openRun.setVisibility(View.VISIBLE));
            String status = run.optString("status");
            String lastSteps = "";
            while (!"completed".equals(status)) {
                Thread.sleep(8000);
                run = g.run(runId);
                status = run.optString("status");
                JSONArray steps = g.steps(runId);
                StringBuilder sb = new StringBuilder();
                int done = 0, total = 0;
                for (int i = 0; steps != null && i < steps.length(); i++) {
                    JSONObject s = steps.getJSONObject(i);
                    String n = s.optString("name");
                    if (n.startsWith("Set up job") || n.startsWith("Post ") || n.startsWith("Complete job")) continue;
                    total++;
                    String st = s.optString("status"), cc = s.optString("conclusion");
                    String mark = "completed".equals(st) ? ("success".equals(cc) ? "✓" : "skipped".equals(cc) ? "–" : "✗")
                            : "in_progress".equals(st) ? "⏳" : "·";
                    if ("completed".equals(st)) done++;
                    sb.append(mark).append(' ').append(n).append('\n');
                }
                String txt = sb.toString();
                if (!txt.equals(lastSteps)) {
                    lastSteps = txt;
                    final String show = "✓ uploaded " + mb(fileSize) + "\n" + txt;
                    ui.post(() -> log.setText(show));
                }
                setStage("queued".equals(status) ? "Waiting for a GitHub machine…" : "Rigging, adding the face, checking…",
                        520 + (total > 0 ? 460 * done / total : 0));
            }
            if (!"success".equals(run.optString("conclusion"))) {
                setStage("✗ Import failed — open on GitHub to see why", 1000);
                ui.post(() -> stage.setTextColor(getColor(R.color.bad)));
                return;
            }
            setStage("✓ " + (nm.isEmpty() ? cid : nm) + " is in the animation library!", 1000);
            ui.post(() -> stage.setTextColor(getColor(R.color.ok)));
            showResult(a, cid);
            loadCastNow();
        } catch (Exception e) {
            setStage("✗ " + e.getMessage(), 1000);
            ui.post(() -> stage.setTextColor(getColor(R.color.bad)));
        } finally {
            ui.post(() -> {
                busy = false;
                send.setEnabled(true);
                getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            });
        }
    }

    private void showResult(GitHub g, String cid) {
        String dir = "Characters/" + cid + "/";
        try {
            JSONObject st = new JSONObject(new String(g.rawFile(dir + "status.json"), StandardCharsets.UTF_8));
            JSONObject rep = st.getJSONObject("report");
            StringBuilder sb = new StringBuilder();
            sb.append(st.optString("action")).append("\n");
            sb.append("rig: ").append(rep.optString("pipeline")).append(" · face: ").append(rep.optString("face"))
                    .append(" · triangles: ").append(rep.optJSONObject("checks").optInt("triangles")).append('\n');
            JSONArray w = rep.optJSONArray("warnings");
            for (int i = 0; w != null && i < w.length(); i++) sb.append("⚠ ").append(w.getString(i)).append('\n');
            addLog(sb.toString().trim());
        } catch (Exception e) {
            addLog("(no status file: " + e.getMessage() + ")");
        }
        try {
            byte[] png = g.rawFile(dir + cid + "_check.png");
            Bitmap bmp = BitmapFactory.decodeByteArray(png, 0, png.length);
            ui.post(() -> {
                sheet.setImageBitmap(bmp);
                sheet.setVisibility(View.VISIBLE);
                ScrollView sv = findViewById(R.id.scroll);
                sv.post(() -> sv.fullScroll(View.FOCUS_DOWN));
            });
        } catch (Exception e) {
            addLog("(check sheet not found: " + e.getMessage() + ")");
        }
    }

    // ------------------------------------------------------------------ helpers
    private void setStage(String s, int progress) {
        ui.post(() -> {
            stage.setTextColor(getColor(R.color.ink));
            stage.setText(s);
            bar.setProgress(progress);
        });
    }

    private void addLog(String s) {
        ui.post(() -> log.append((log.length() > 0 ? "\n" : "") + s));
    }

    private void toast(String s) {
        ui.post(() -> Toast.makeText(this, s, Toast.LENGTH_LONG).show());
    }

    private static String mb(long b) {
        return b >= 1048576 ? String.format(Locale.US, "%.1f MB", b / 1048576.0) : String.format(Locale.US, "%d KB", b / 1024);
    }
}
