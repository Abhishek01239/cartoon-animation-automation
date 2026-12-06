#!/usr/bin/env python3
"""Character inbox: turn an uploaded model (zip / rar / 7z / glb / fbx / obj / blend) into a cast member.

Used by the "Add character" workflow (started by the Cartoon Studio app or by hand):

    python3 tools/character_inbox.py --file upload.zip --id tom
    python3 tools/character_inbox.py --release-asset 123456 --id tom --name Tom --role "the new kid next door"

Steps: download -> unpack -> pick the best model file -> tools/auto_character.py in Blender
(rig, face, materials, checks, check sheet) -> add / update the character in config/cast.json.

PRIVACY: model files never go into this (public) repository. Uploads arrive as release assets of
the PRIVATE assets repo (ASSETS_REPO, read with ASSETS_TOKEN), and the finished model, check sheet
and report are written to private_assets/Characters/<id>/ (a checkout of that private repo, which
the workflow commits). This repo only gets the cast entry (name, role, voice) and registry line.

An id that is already in the cast (any id already in config/cast.json) gets the new model; a new id
becomes a new recurring character, so the story writer starts using them in new episodes.
"""
from __future__ import annotations
import argparse, json, os, re, shutil, subprocess, sys, tarfile, tempfile, urllib.error, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = Path(os.environ.get("PRIVATE_ASSETS_DIR", ROOT / "private_assets"))
LIBRARY = PRIVATE / "Characters"                                     # one folder per character (private)
CAST = ROOT / "config" / "cast.json"
REGISTRY = ROOT / "assets" / "metadata" / "registry.json"
MODEL_EXT = [".blend", ".glb", ".gltf", ".fbx", ".obj", ".dae"]       # preferred first
ARCHIVE_EXT = (".zip", ".rar", ".7z", ".tar", ".gz", ".tgz")
ASSETS_REPO = os.environ.get("ASSETS_REPO", "abhishek01239/cartoon-private-assets")
VOICES = ["boy", "boy2", "little_boy", "girl", "girl2", "elder", "narrator", "villain", "monster", "ghost", "animal"]
# Look settings for the first character of an empty cast (the model supplies the real look).
DEFAULT_LOOK = {"height": 1.4, "skin": [0.96, 0.74, 0.6], "hair": [0.32, 0.18, 0.08], "hair_style": "messy",
                "top": [0.96, 0.46, 0.12], "bottom": [0.18, 0.3, 0.62], "shoes": [0.95, 0.95, 0.95],
                "eyes": [0.3, 0.2, 0.1], "accessories": []}


def log(msg):
    print(f"[inbox] {msg}", flush=True)


def clean_id(s: str) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", s.lower()).strip("_")
    if not s or not s[0].isalpha():
        s = "char_" + s
    return s[:32]


# ---------------------------------------------------------------------------
def _token():
    return os.environ.get("ASSETS_TOKEN") or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download_release_asset(asset_id: str, dest: Path) -> Path:
    """Fetch an uploaded file from the private repo's release inbox. GitHub answers with a redirect
    to a pre-signed storage URL, which must be fetched WITHOUT the GitHub token."""
    token = _token()
    auth = {"Authorization": f"Bearer {token}"} if token else {}
    api = f"https://api.github.com/repos/{ASSETS_REPO}/releases/assets/{asset_id}"
    meta = json.load(urllib.request.urlopen(urllib.request.Request(api, headers={"Accept": "application/json", **auth})))
    out = dest / re.sub(r"[^\w.\-]+", "_", meta["name"])
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        r = opener.open(urllib.request.Request(api, headers={"Accept": "application/octet-stream", **auth}))
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            raise
        r = urllib.request.urlopen(urllib.request.Request(e.headers["Location"], headers={"User-Agent": "character-inbox"}))
    with r, open(out, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    log(f"downloaded {meta['name']} ({out.stat().st_size / 1e6:.1f} MB)")
    return out


def delete_release_asset(asset_id: str):
    token = _token()
    if not token:
        return
    req = urllib.request.Request(f"https://api.github.com/repos/{ASSETS_REPO}/releases/assets/{asset_id}", method="DELETE",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        urllib.request.urlopen(req)
        log("removed the uploaded file from the release inbox")
    except Exception as e:                               # not fatal
        log(f"could not delete the uploaded asset: {e}")


# ---------------------------------------------------------------------------
def unpack(path: Path, dest: Path) -> Path:
    """Extract archives (nested ones too); returns the folder holding the model."""
    work = dest / "unpacked"
    work.mkdir(parents=True, exist_ok=True)
    def extract(p: Path, into: Path):
        n = p.name.lower()
        into.mkdir(parents=True, exist_ok=True)
        if n.endswith(".zip"):
            with zipfile.ZipFile(p) as z:
                for info in z.infolist():                   # no absolute paths / .. escapes
                    target = (into / info.filename).resolve()
                    if not str(target).startswith(str(into.resolve())):
                        continue
                    z.extract(info, into)
        elif n.endswith((".tar", ".tar.gz", ".tgz", ".gz")):
            with tarfile.open(p) as t:
                t.extractall(into, filter="data")
        elif n.endswith((".rar", ".7z")):
            tool = shutil.which("unar") or shutil.which("7z")
            if not tool:
                raise SystemExit("no tool to unpack .rar/.7z (install unar)")
            cmd = [tool, "-q", "-f", "-o", str(into), str(p)] if tool.endswith("unar") else [tool, "x", "-y", f"-o{into}", str(p)]
            subprocess.run(cmd, check=True)
    if path.name.lower().endswith(ARCHIVE_EXT):
        extract(path, work)
        for _ in range(2):                                  # archives inside archives
            inner = [p for p in work.rglob("*") if p.is_file() and p.name.lower().endswith(ARCHIVE_EXT)]
            if not inner or any(p.suffix.lower() in MODEL_EXT for p in work.rglob("*")):
                break
            for p in inner:
                extract(p, p.parent / (p.stem + "_x"))
    else:
        shutil.copy2(path, work / path.name)
    return work


def pick_model(folder: Path) -> Path:
    files = [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in MODEL_EXT
             and not p.name.endswith(("1", ".blend1")) and "__macosx" not in str(p).lower()]
    if not files:
        raise SystemExit("no 3D model found in the upload (need .blend, .glb, .gltf, .fbx, .obj or .dae)")
    files.sort(key=lambda p: (MODEL_EXT.index(p.suffix.lower()), -p.stat().st_size))
    log(f"model file: {files[0].relative_to(folder)}")
    return files[0]


def run_blender(model: Path, cid: str) -> dict:
    out = LIBRARY / cid
    blender = shutil.which("blender") or "blender"
    cmd = [blender, "--background", "--factory-startup", "--python", str(ROOT / "tools" / "auto_character.py"),
           "--", "--source", str(model), "--id", cid, "--out", str(out)]
    if shutil.which("xvfb-run") and not os.environ.get("DISPLAY"):
        cmd = ["xvfb-run", "-a"] + cmd
    log("processing in Blender (rig, face, materials, checks)...")
    p = subprocess.run(cmd, capture_output=True, text=True)
    report = None
    for line in p.stdout.splitlines():
        if line.startswith("AUTO_CHARACTER_REPORT "):
            report = json.loads(line[len("AUTO_CHARACTER_REPORT "):])
    if report is None:
        tail = "\n".join((p.stdout + p.stderr).splitlines()[-40:])
        raise SystemExit(f"Blender could not process the model:\n{tail}")
    return report


# ---------------------------------------------------------------------------
def update_cast(cid: str, report: dict, meta: dict) -> str:
    cast = json.loads(CAST.read_text(encoding="utf-8"))
    chars = cast["characters"]
    entry = next((c for c in chars if c["id"] == cid), None)
    model = f"private_assets/Characters/{cid}/{cid}.blend"
    rig_h = float(report["checks"]["rig_height"])
    if entry is None:
        used = [tuple(c["start"]) for c in chars] + ([tuple(cast["pet"]["start"])] if cast.get("pet") else [])
        spots = [(-4.0, 0.9), (-5.2, -0.8), (-7.4, 0.5), (-2.6, -0.4), (-8.2, -0.3), (-3.6, 1.2), (-7.0, 1.1)]
        start = next((s for s in spots if all(abs(s[0] - u[0]) + abs(s[1] - u[1]) > 0.8 for u in used)),
                     (-6.0 - 0.5 * len(chars), 0.8))
        template = next((c for c in chars if c["voice"] == meta.get("voice")), chars[0] if chars else {"look": DEFAULT_LOOK})
        entry = {
            "id": cid,
            "name": meta.get("name") or cid.replace("_", " ").title(),
            "age": int(meta.get("age") or 9),
            "role": meta.get("role") or "a friend of the family",
            "personality": meta.get("personality") or "Friendly, curious and brave; loves helping friends solve problems.",
            "voice": meta.get("voice") if meta.get("voice") in VOICES else "boy",
            "start": list(start),
            "look": dict(template["look"]),
        }
        chars.append(entry)
        action = "added as a new character"
    else:
        for k in ("name", "role", "personality"):
            if meta.get(k):
                entry[k] = meta[k]
        if meta.get("age"):
            entry["age"] = int(meta["age"])
        if meta.get("voice") in VOICES:
            entry["voice"] = meta["voice"]
        action = "model replaced"
    look = entry["look"]
    look["model"] = model
    look["rig_height"] = round(rig_h, 3)
    if meta.get("height"):
        look["height"] = float(meta["height"])
    look.setdefault("height", 1.4)
    CAST.write_text(json.dumps(cast, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    register(cid, model, report)
    return action


def register(cid, model, report):
    """Mark the character READY_FOR_BLENDER in the asset registry."""
    reg = json.loads(REGISTRY.read_text(encoding="utf-8")) if REGISTRY.exists() else {"assets": []}
    reg["assets"] = [a for a in reg["assets"] if a.get("id") != f"char_{cid}"]
    reg["assets"].append({"id": f"char_{cid}", "kind": "character", "character_id": cid,
                          "status": "READY_FOR_BLENDER",
                          "source": f"uploaded model {report.get('source')} (auto-imported: {report.get('pipeline')} rig, "
                                    f"{report.get('face')} face)",
                          "file": model, "licence": "supplied by the channel owner"})
    REGISTRY.write_text(json.dumps(reg, indent=2) + "\n", encoding="utf-8")


def summary(cid, report, action):
    lines = [f"## Character `{cid}`: {action}", "",
             f"* pipeline: **{report.get('pipeline')}**, face: **{report.get('face')}**",
             f"* triangles: {report['checks'].get('triangles')}, file: {report['checks'].get('file_mb')} MB",
             f"* model, check sheet and report: private assets repo, `Characters/{cid}/`"]
    if report.get("warnings"):
        lines += ["", "### Warnings"] + [f"* {w}" for w in report["warnings"]]
    text = "\n".join(lines) + "\n"
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text)
    print(text)


def process(src: Path, cid: str, meta: dict, tmp: Path) -> dict:
    folder = unpack(src, tmp)
    model = pick_model(folder)
    report = run_blender(model, cid)
    if not report["checks"].get("ok", False):
        raise SystemExit("model failed its checks:\n- " + "\n- ".join(report.get("warnings", [])))
    action = update_cast(cid, report, meta)
    summary(cid, report, action)
    status = {"id": cid, "action": action, "report": report}
    (LIBRARY / cid / "status.json").write_text(json.dumps(status, indent=2, default=str))
    return status


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--file"); g.add_argument("--release-asset")
    ap.add_argument("--id", required=True)
    for k in ("name", "role", "personality", "voice", "age", "height"):
        ap.add_argument(f"--{k}", default="")
    a = ap.parse_args()
    meta = {k: getattr(a, k) for k in ("name", "role", "personality", "voice", "age", "height") if getattr(a, k)}
    tmp = Path(tempfile.mkdtemp(prefix="inbox_"))
    try:
        cid = clean_id(a.id)
        if a.release_asset:
            src = download_release_asset(a.release_asset, tmp)
        else:
            src = Path(a.file)
        process(src, cid, meta, tmp)
        if a.release_asset:
            delete_release_asset(a.release_asset)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
