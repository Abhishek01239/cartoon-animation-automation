#!/usr/bin/env python3
"""Build every model the owner put in the private repo's Inbox/ into a render-ready asset.

Put models straight into the PRIVATE assets repo (GitHub web: Add file > Upload files):

    Inbox/Characters/   people and animals    -> the Add character build (rig, face, materials)
    Inbox/Props/        things: toys, furniture, cars, trees, signs...
    Inbox/Backgrounds/  whole sets: a room, a house, a park, a street (used as the entire scene)

Each item is one asset: a model file (.blend .glb .gltf .fbx .obj .dae), an archive (zip / rar /
7z / tar) or a folder (e.g. an .obj with its textures). Items directly in Inbox/ count as
characters. A character named like an existing cast id gets that character's new model.

Characters go through the unchanged build of the Add character workflow (tools/character_inbox.py
and tools/auto_character.py). Props and backgrounds go through tools/auto_asset.py. Finished
assets land in Characters/<id>/, Props/<id>/ or Backgrounds/<id>/ of the private repo, with the
original upload moved to <id>/source/. An item that fails stays in the Inbox with
<item>.error.txt next to it saying why. Names, roles and descriptions are left as placeholders;
scripts/character_profile.py then picks them from how each model looks.

Run by the workflows before a story is written:  python3 tools/import_private_models.py
"""
from __future__ import annotations
import json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import character_inbox as inbox   # the unchanged character build

sys.path.insert(0, str(inbox.ROOT / "scripts"))
import library                      # noqa: E402

INBOX = inbox.PRIVATE / "Inbox"
KIND_DIRS = {"Characters": "character", "Props": "prop", "Backgrounds": "background"}
OUT_DIRS = {"prop": "Props", "background": "Backgrounds"}
README = {
    "Characters": "Put character models here (people, animals): .blend .glb .fbx .obj .dae, a zip, or a folder.\n"
                  "They are rigged, given a face and added to the cast; Groq names them from their look.\n",
    "Props": "Put prop models here (toys, furniture, vehicles, trees...): a file, a zip or a folder each.\n"
             "Small ones can be picked up in stories; the rest dress the set.\n",
    "Backgrounds": "Put whole-scene models here (a room, a house, a park, a street): a file, a zip or a folder each.\n"
                   "Each becomes a set the story can take place in.\n",
}
SKIP = {"readme.md", ".gitkeep", ".ds_store", "thumbs.db"}
NOISE = r"\b(cartoon|character|model|rigged|free|final|blend|fbx|obj|glb|gltf|dae|3d|lowpoly|low|poly|v\d+)\b"


def log(msg: str) -> None:
    print(f"[import] {msg}", flush=True)


def _entries(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir()
                  if p.name.lower() not in SKIP and not p.name.startswith(".") and not p.name.endswith(".error.txt")
                  and not (folder == INBOX and p.name in KIND_DIRS))


def items() -> list[tuple[str, Path]]:
    """(kind, item) for everything waiting in the Inbox."""
    out = [("character", p) for p in _entries(INBOX)]
    for d, kind in KIND_DIRS.items():
        out += [(kind, p) for p in _entries(INBOX / d)]
    return out


def ensure_inbox() -> None:
    """Inbox folders with a short how-to, so the owner knows where to upload."""
    for d, text in README.items():
        f = INBOX / d / "README.md"
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf-8")


def id_for(item: Path, cast_ids: set[str]) -> str:
    """Id for an inbox item: an exact existing id replaces that asset; otherwise a new id."""
    stem = item.name if item.is_dir() else re.sub(r"(\.tar)?\.[A-Za-z0-9]+$", "", item.name)
    plain = inbox.clean_id(stem)
    if plain in cast_ids:
        return plain
    words = re.sub(NOISE, " ", re.sub(r"[_\-.]+", " ", stem.lower()))
    cid = inbox.clean_id(words) if words.strip() else "character"
    unique, n = cid, 2
    while unique in cast_ids:
        unique, n = f"{cid}_{n}", n + 1
    return unique


def fix_mtl_paths(folder: Path) -> None:
    """.obj material files often point at textures by absolute Windows paths (C:/...). Point each
    one at the texture of the same name inside the upload, or drop the line if it isn't there."""
    textures = {p.name.lower(): p for p in folder.rglob("*") if p.is_file()
                and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".tga", ".bmp", ".tif", ".tiff", ".webp", ".exr")}
    for mtl in folder.rglob("*.mtl"):
        out, changed = [], False
        for line in mtl.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.strip().split()
            if parts and parts[0].lower().startswith(("map_", "bump", "disp", "decal", "refl", "norm")) and len(parts) > 1:
                name = re.split(r"[\\/]", parts[-1])[-1].lower()
                tex = textures.get(name)
                if tex is None:
                    changed = True
                    continue                                   # missing texture: plain colour instead
                rel = os.path.relpath(tex, mtl.parent).replace(os.sep, "/")
                if rel != parts[-1]:
                    line = " ".join(parts[:-1] + [rel]); changed = True
            out.append(line)
        if changed:
            mtl.write_text("\n".join(out) + "\n", encoding="utf-8")
            log(f"{mtl.name}: texture paths fixed ({len(textures)} texture files in the upload)")


def stage(item: Path, tmp: Path) -> Path:
    """Folder holding the item's files, archives unpacked (same rules as the build)."""
    if item.is_file():
        work = inbox.unpack(item, tmp)
        fix_mtl_paths(work)
        return work
    work = tmp / "unpacked"
    shutil.copytree(item, work)
    has_model = any(p.suffix.lower() in inbox.MODEL_EXT for p in work.rglob("*"))
    if not has_model:
        for arc in [p for p in work.rglob("*") if p.is_file() and p.name.lower().endswith(inbox.ARCHIVE_EXT)]:
            inbox.unpack(arc, tmp / f"x_{arc.stem}")
            shutil.copytree(tmp / f"x_{arc.stem}" / "unpacked", work / f"{arc.stem}_x", dirs_exist_ok=True)
    fix_mtl_paths(work)
    return work


def build(item: Path, cid: str) -> dict:
    """The Add character build, for a file or folder already on disk."""
    tmp = Path(tempfile.mkdtemp(prefix="import_"))
    try:
        model = inbox.pick_model(stage(item, tmp))
        report = inbox.run_blender(model, cid)
        if not report["checks"].get("ok", False):
            raise SystemExit("model failed its checks:\n- " + "\n- ".join(report.get("warnings", [])))
        action = inbox.update_cast(cid, report, {})
        inbox.summary(cid, report, action)
        status = {"id": cid, "action": action, "report": report, "source": f"Inbox/{item.name}"}
        (inbox.LIBRARY / cid / "status.json").write_text(json.dumps(status, indent=2, default=str))
        return status
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_asset_blender(model: Path, kind: str, aid: str) -> dict:
    out = inbox.PRIVATE / OUT_DIRS[kind] / aid
    blender = shutil.which("blender") or "blender"
    cmd = [blender, "--background", "--factory-startup", "--python", str(inbox.ROOT / "tools" / "auto_asset.py"),
           "--", "--kind", kind, "--source", str(model), "--id", aid, "--out", str(out)]
    if shutil.which("xvfb-run") and not os.environ.get("DISPLAY"):
        cmd = ["xvfb-run", "-a"] + cmd
    log(f"processing {kind} in Blender (materials, size, floor, checks)...")
    p = subprocess.run(cmd, capture_output=True, text=True)
    for line in p.stdout.splitlines():
        if line.startswith("AUTO_ASSET_REPORT "):
            return json.loads(line[len("AUTO_ASSET_REPORT "):])
    tail = "\n".join((p.stdout + p.stderr).splitlines()[-40:])
    raise SystemExit(f"Blender could not process the model:\n{tail}")


def build_asset(item: Path, kind: str, aid: str) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="import_"))
    try:
        report = run_asset_blender(inbox.pick_model(stage(item, tmp)), kind, aid)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not report["checks"].get("ok"):
        raise SystemExit("model failed its checks:\n- " + "\n- ".join(report.get("warnings", [])))
    data = library.load()
    group = "props" if kind == "prop" else "backgrounds"
    old = data[group].get(aid, {})
    entry = {"id": aid, "name": aid.replace("_", " "), "file": f"private_assets/{OUT_DIRS[kind]}/{aid}/{aid}.blend"}
    if kind == "prop":
        dims = report["checks"].get("dimensions_m", [0, 0, 0])
        entry.update({"built_height": dims[2], "built_size": dims})
        if report["checks"].get("vehicle"):
            entry.update({"vehicle": True, "wheels": report["checks"].get("wheels", []),
                          "wheel_radius": report["checks"].get("wheel_radius")})
    else:
        entry.update({"interior": bool(report["checks"].get("interior")), "size_m": report["checks"].get("size_m")})
    data[group][aid] = entry                  # a re-upload is profiled again from its new look
    library.save(data)
    action = "model replaced" if old else f"added as a new {kind}"
    status = {"id": aid, "kind": kind, "action": action, "report": report, "source": f"Inbox/{item.name}"}
    (inbox.PRIVATE / OUT_DIRS[kind] / aid / "status.json").write_text(json.dumps(status, indent=2, default=str))
    return status


def main() -> int:
    ensure_inbox()
    todo = items()
    if not todo:
        log("Inbox is empty: no new models")
        return 0
    done = failed = 0
    for kind, item in todo:
        if kind == "character":
            taken = {c["id"] for c in json.loads(inbox.CAST.read_text(encoding="utf-8"))["characters"]}
            out_root = inbox.LIBRARY
        else:
            data = library.load()
            taken = set(data["props" if kind == "prop" else "backgrounds"])
            out_root = inbox.PRIVATE / OUT_DIRS[kind]
        aid = id_for(item, taken)
        err = item.with_name(item.name + ".error.txt")
        existed = (out_root / aid).exists()
        log(f"{kind}: {item.name} -> {aid}")
        try:
            status = build(item, aid) if kind == "character" else build_asset(item, kind, aid)
        except BaseException as exc:          # SystemExit from a build carries the reason
            if isinstance(exc, KeyboardInterrupt):
                raise
            failed += 1
            if not existed:
                shutil.rmtree(out_root / aid, ignore_errors=True)    # no half-built folder left behind
            err.write_text(f"Could not build {item.name}:\n{exc}\n", encoding="utf-8")
            log(f"FAILED {item.name}: {str(exc)[:300]}")
            continue
        src_dir = out_root / aid / "source"
        src_dir.mkdir(parents=True, exist_ok=True)
        dest = src_dir / item.name
        if dest.exists():
            shutil.rmtree(dest) if dest.is_dir() else dest.unlink()
        shutil.move(str(item), str(dest))
        err.unlink(missing_ok=True)
        done += 1
        log(f"{aid}: {status['action']}")
    log(f"{done} built, {failed} failed")
    if failed:
        Path(os.environ.get("IMPORT_FAILED_FILE", "/tmp/import_failed")).write_text(str(failed))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"## Private Inbox\n\n{done} model(s) built, {failed} failed"
                    + (" (see the .error.txt files in the private repo's Inbox)" if failed else "") + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
