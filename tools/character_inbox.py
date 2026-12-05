#!/usr/bin/env python3
"""Character inbox: turn an uploaded model (zip / rar / 7z / glb / fbx / obj / blend) into a cast member.

Used by the "Add character" workflow (started by the Cartoon Studio app or by hand):

    python3 tools/character_inbox.py --file upload.zip --id ruby
    python3 tools/character_inbox.py --release-asset 123456 --id tom --name Tom --role "Leo's best friend"
    python3 tools/character_inbox.py --scan           # every file in characters_inbox/

Steps: download -> unpack -> pick the best model file -> tools/auto_character.py in Blender
(rig, face, materials, checks, check sheet) -> add / update the character in config/cast.json.

An id that is already in the cast (leo, ruby, maya, grandpa_joe) gets the new model; a new id
becomes a new recurring character, so the story writer starts using them in new episodes.
"""
from __future__ import annotations
import argparse, json, os, re, shutil, subprocess, sys, tarfile, tempfile, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INBOX = ROOT / "characters_inbox"
LIBRARY = ROOT / "assets" / "ANIMATION_LIBRARY" / "Characters"     # one folder per character
CAST = ROOT / "config" / "cast.json"
REGISTRY = ROOT / "assets" / "metadata" / "registry.json"
MODEL_EXT = [".blend", ".glb", ".gltf", ".fbx", ".obj", ".dae"]       # preferred first
ARCHIVE_EXT = (".zip", ".rar", ".7z", ".tar", ".gz", ".tgz")
REPO = os.environ.get("GITHUB_REPOSITORY", "abhishek01239/cartoon-animation-automation")
VOICES = ["boy", "girl", "girl2", "elder", "narrator", "villain", "monster", "ghost", "animal"]


def log(msg):
    print(f"[inbox] {msg}", flush=True)


def clean_id(s: str) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", s.lower()).strip("_")
    if not s or not s[0].isalpha():
        s = "char_" + s
    return s[:32]


# ---------------------------------------------------------------------------
def download_release_asset(asset_id: str, dest: Path) -> Path:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    api = f"https://api.github.com/repos/{REPO}/releases/assets/{asset_id}"
    req = urllib.request.Request(api, headers={"Accept": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    meta = json.load(urllib.request.urlopen(req))
    out = dest / re.sub(r"[^\w.\-]+", "_", meta["name"])
    req = urllib.request.Request(api, headers={"Accept": "application/octet-stream",
                                               **({"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(req) as r, open(out, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    log(f"downloaded {meta['name']} ({out.stat().st_size / 1e6:.1f} MB)")
    return out


def delete_release_asset(asset_id: str):
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        return
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/assets/{asset_id}", method="DELETE",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        urllib.request.urlopen(req)
        log("removed the uploaded file from the release inbox")
    except Exception as e:                               # not fatal
        log(f"could not delete the uploaded asset: {e}")


def download_url(url: str, dest: Path) -> Path:
    # Google Drive / Dropbox share links -> direct download
    m = re.search(r"drive\.google\.com/(?:file/d/|open\?id=)([\w-]+)", url)
    if m:
        url = f"https://drive.usercontent.google.com/download?id={m.group(1)}&export=download&confirm=t"
    if "dropbox.com" in url:
        url = re.sub(r"[?&]dl=0", "", url) + ("&" if "?" in url else "?") + "dl=1"
    name = re.sub(r"[^\w.\-]+", "_", url.split("?")[0].rstrip("/").split("/")[-1]) or "download"
    out = dest / name
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "character-inbox"})) as r, open(out, "wb") as f:
        cd = r.headers.get("Content-Disposition", "")
        shutil.copyfileobj(r, f, 1 << 20)
    m = re.search(r'filename="?([^";]+)', cd)
    if m:
        named = dest / re.sub(r"[^\w.\-]+", "_", m.group(1))
        out.rename(named); out = named
    log(f"downloaded {out.name} ({out.stat().st_size / 1e6:.1f} MB)")
    return out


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
    model = f"assets/ANIMATION_LIBRARY/Characters/{cid}/{cid}.blend"
    rig_h = float(report["checks"]["rig_height"])
    if entry is None:
        used = [tuple(c["start"]) for c in chars] + [tuple(cast["pet"]["start"])]
        spots = [(-4.0, 0.9), (-5.2, -0.8), (-7.4, 0.5), (-2.6, -0.4), (-8.2, -0.3), (-3.6, 1.2), (-7.0, 1.1)]
        start = next((s for s in spots if all(abs(s[0] - u[0]) + abs(s[1] - u[1]) > 0.8 for u in used)),
                     (-6.0 - 0.5 * len(chars), 0.8))
        template = next((c for c in chars if c["voice"] == meta.get("voice")), chars[0])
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
             f"* check sheet: `assets/ANIMATION_LIBRARY/Characters/{cid}/{cid}_check.png`"]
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
    g.add_argument("--file"); g.add_argument("--url"); g.add_argument("--release-asset")
    g.add_argument("--scan", action="store_true")
    ap.add_argument("--id")
    for k in ("name", "role", "personality", "voice", "age", "height"):
        ap.add_argument(f"--{k}", default="")
    a = ap.parse_args()
    meta = {k: getattr(a, k) for k in ("name", "role", "personality", "voice", "age", "height") if getattr(a, k)}
    tmp = Path(tempfile.mkdtemp(prefix="inbox_"))
    try:
        if a.scan:
            items = [p for p in INBOX.glob("*") if p.is_file() and not p.name.startswith((".", "README"))
                     and p.suffix.lower() != ".json"]
            for p in items:
                cid = clean_id(p.name.split(".")[0])
                side = p.with_suffix(".json")
                m = json.loads(side.read_text()) if side.exists() else {}
                src = download_url(p.read_text().strip(), tmp) if p.suffix.lower() in (".url", ".txt") else p
                process(src, cid, m, tmp / cid)
                p.unlink()
                if side.exists():
                    side.unlink()
            if not items:
                log("inbox is empty")
            return
        if not a.id:
            raise SystemExit("--id is required")
        cid = clean_id(a.id)
        if a.release_asset:
            src = download_release_asset(a.release_asset, tmp)
        elif a.url:
            src = download_url(a.url, tmp)
        else:
            src = Path(a.file)
        process(src, cid, meta, tmp)
        if a.release_asset:
            delete_release_asset(a.release_asset)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
