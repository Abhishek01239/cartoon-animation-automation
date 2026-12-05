package com.cartoonstudio.app;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;

/** The few GitHub REST calls the app needs (plain HttpURLConnection, no libraries). */
final class GitHub {
    static final String API = "https://api.github.com";
    static final String UPLOADS = "https://uploads.github.com";
    static final String INBOX_TAG = "character-inbox";
    static final String WORKFLOW = "add-character.yml";

    final String token, repo, branch;

    interface Progress { void update(long done, long total); }

    static final class HttpError extends IOException {
        final int code;
        HttpError(int code, String msg) { super("HTTP " + code + ": " + msg); this.code = code; }
    }

    GitHub(String token, String repo, String branch) {
        this.token = token.trim(); this.repo = repo.trim(); this.branch = branch.trim();
    }

    private HttpURLConnection open(String url, String method, String accept) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setRequestMethod(method);
        if (!token.isEmpty()) c.setRequestProperty("Authorization", "Bearer " + token);
        c.setRequestProperty("Accept", accept == null ? "application/vnd.github+json" : accept);
        c.setRequestProperty("X-GitHub-Api-Version", "2022-11-28");
        c.setRequestProperty("User-Agent", "CartoonStudio-Android");
        c.setConnectTimeout(20000);
        c.setReadTimeout(60000);
        return c;
    }

    private static byte[] readAll(InputStream in) throws IOException {
        if (in == null) return new byte[0];
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[16384];
        int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        in.close();
        return out.toByteArray();
    }

    private byte[] call(String url, String method, String json, String accept) throws IOException {
        HttpURLConnection c = open(url, method, accept);
        if (json != null) {
            byte[] body = json.getBytes(StandardCharsets.UTF_8);
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            c.setFixedLengthStreamingMode(body.length);
            try (OutputStream o = c.getOutputStream()) { o.write(body); }
        }
        int code = c.getResponseCode();
        if (code >= 400) {
            String msg = new String(readAll(c.getErrorStream()), StandardCharsets.UTF_8);
            throw new HttpError(code, msg.length() > 300 ? msg.substring(0, 300) : msg);
        }
        return readAll(c.getInputStream());
    }

    JSONObject getJson(String path) throws Exception {
        return new JSONObject(new String(call(API + path, "GET", null, null), StandardCharsets.UTF_8));
    }

    /** Check the token can see the repository; returns its full name. */
    String whoAmI() throws Exception {
        JSONObject r = getJson("/repos/" + repo);
        return r.getString("full_name");
    }

    /** True only when the repository is private (models are only ever uploaded to a private repo). */
    boolean isPrivate() throws Exception {
        return getJson("/repos/" + repo).optBoolean("private", false);
    }

    /** Raw bytes of a file on the branch (cast.json, check sheet...). */
    byte[] rawFile(String path) throws IOException {
        String ref = branch.isEmpty() ? "" : "?ref=" + enc(branch);
        return call(API + "/repos/" + repo + "/contents/" + path + ref, "GET", null,
                "application/vnd.github.raw");
    }

    /** The release used as an upload inbox (created the first time). */
    long inboxRelease() throws Exception {
        try {
            return getJson("/repos/" + repo + "/releases/tags/" + INBOX_TAG).getLong("id");
        } catch (HttpError e) {
            if (e.code != 404) throw e;
        }
        JSONObject body = new JSONObject().put("tag_name", INBOX_TAG);
        if (!branch.isEmpty()) body.put("target_commitish", branch);
        body
                .put("name", "Character inbox (uploads from the Cartoon Studio app)")
                .put("body", "Temporary uploads. Each file is removed after it has been imported.")
                .put("prerelease", true);
        return new JSONObject(new String(call(API + "/repos/" + repo + "/releases", "POST", body.toString(), null),
                StandardCharsets.UTF_8)).getLong("id");
    }

    /** Stream a file into the inbox release; returns the asset id. */
    long uploadAsset(long releaseId, String name, InputStream in, long size, Progress p) throws Exception {
        String url = UPLOADS + "/repos/" + repo + "/releases/" + releaseId + "/assets?name=" + enc(name);
        HttpURLConnection c = open(url, "POST", null);
        c.setDoOutput(true);
        c.setRequestProperty("Content-Type", "application/octet-stream");
        c.setFixedLengthStreamingMode(size);
        c.setReadTimeout(600000);
        byte[] buf = new byte[256 * 1024];
        long done = 0;
        try (OutputStream o = c.getOutputStream()) {
            int n;
            while ((n = in.read(buf)) > 0) {
                o.write(buf, 0, n);
                done += n;
                p.update(done, size);
            }
        } finally {
            in.close();
        }
        int code = c.getResponseCode();
        if (code >= 400) {
            throw new HttpError(code, new String(readAll(c.getErrorStream()), StandardCharsets.UTF_8));
        }
        return new JSONObject(new String(readAll(c.getInputStream()), StandardCharsets.UTF_8)).getLong("id");
    }

    void dispatch(JSONObject inputs) throws Exception {
        JSONObject body = new JSONObject().put("ref", branch).put("inputs", inputs);
        call(API + "/repos/" + repo + "/actions/workflows/" + WORKFLOW + "/dispatches", "POST", body.toString(), null);
    }

    /** The run started for request id (its title carries it), or null while GitHub queues it. */
    JSONObject findRun(String requestId) throws Exception {
        JSONArray runs = getJson("/repos/" + repo + "/actions/workflows/" + WORKFLOW
                + "/runs?event=workflow_dispatch&per_page=15").getJSONArray("workflow_runs");
        for (int i = 0; i < runs.length(); i++) {
            JSONObject r = runs.getJSONObject(i);
            if (r.optString("display_title").contains(requestId)) return r;
        }
        return null;
    }

    JSONObject run(long id) throws Exception {
        return getJson("/repos/" + repo + "/actions/runs/" + id);
    }

    JSONArray steps(long runId) throws Exception {
        JSONArray jobs = getJson("/repos/" + repo + "/actions/runs/" + runId + "/jobs").getJSONArray("jobs");
        return jobs.length() > 0 ? jobs.getJSONObject(0).optJSONArray("steps") : new JSONArray();
    }

    static String enc(String s) {
        try { return URLEncoder.encode(s, "UTF-8"); } catch (Exception e) { return s; }
    }
}
