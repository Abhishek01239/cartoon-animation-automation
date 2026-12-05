#!/usr/bin/env python3
"""Build every model the owner put in the private repo's Inbox/ folder into a cast member.

Put models straight into the PRIVATE assets repo (no app needed):

    Inbox/
      cool_guy.glb              one file = one character (.blend .glb .gltf .fbx .obj .dae)
      young_boy.zip             an archive = one character (zip / rar / 7z / tar)
      dragon/                   a folder = one character (e.g. an .obj with its textures)
      leo.blend                 named like a cast id (leo, ruby, maya, grandpa_joe) = new model for them

Each item goes through the same build as the Add character workflow (tools/character_inbox.py:
unpack, pick the model, tools/auto_character.py in Blender for rig, face, materials and checks,
then the cast entry). The finished character lands in Characters/<id>/ and the original upload
is moved to Characters/<id>/source/. An item that fails stays in Inbox/ with <item>.error.txt
next to it saying why. Names and roles are left as placeholders here; scripts/character_profile.py
then picks them from how the model looks.

Run by the video workflow before the story is written:  python3 tools/import_private_models.py
"""
from __future__ import annotations
import json, re, shutil, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import character_inbox as inbox   # the unchanged build

INBOX = inbox.PRIVATE / "Inbox"
SKIP = {"readme.md", ".gitkeep", ".ds_store", "thumbs.db"}
NOISE = r"\b(cartoon|character|model|rigged|free|final|blend|fbx|obj|glb|gltf|dae|3d|lowpoly|low|poly|v\d+)\b"


def log(msg: str) -> None:
    print(f"[import] {msg}", flush=True)


def items() -> list[Path]:
    if not INBOX.is_dir():
        return []
    return sorted(p for p in INBOX.iterdir()
                  if p.name.lower() not in SKIP and not p.name.startswith(".") and not p.name.endswith(".error.txt"))


def id_for(item: Path, cast_ids: set[str]) -> str:
    """Cast id for an inbox item: an exact cast id replaces that character; otherwise a new id."""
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


def stage(item: Path, tmp: Path) -> Path:
    """Folder holding the item's files, archives unpacked (same rules as the build)."""
    if item.is_file():
        return inbox.unpack(item, tmp)
    work = tmp / "unpacked"
    shutil.copytree(item, work)
    has_model = any(p.suffix.lower() in inbox.MODEL_EXT for p in work.rglob("*"))
    if not has_model:
        for arc in [p for p in work.rglob("*") if p.is_file() and p.name.lower().endswith(inbox.ARCHIVE_EXT)]:
            inbox.unpack(arc, tmp / f"x_{arc.stem}")
            shutil.copytree(tmp / f"x_{arc.stem}" / "unpacked", work / f"{arc.stem}_x", dirs_exist_ok=True)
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


def main() -> int:
    todo = items()
    if not todo:
        log("Inbox/ is empty: no new models")
        return 0
    done = failed = 0
    for item in todo:
        cast_ids = {c["id"] for c in json.loads(inbox.CAST.read_text(encoding="utf-8"))["characters"]}
        cid = id_for(item, cast_ids)
        err = item.with_name(item.name + ".error.txt")
        log(f"{item.name} -> {cid}")
        try:
            status = build(item, cid)
        except BaseException as exc:          # SystemExit from the build carries the reason
            if isinstance(exc, KeyboardInterrupt):
                raise
            failed += 1
            err.write_text(f"Could not build {item.name}:\n{exc}\n", encoding="utf-8")
            log(f"FAILED {item.name}: {str(exc)[:300]}")
            continue
        src_dir = inbox.LIBRARY / cid / "source"
        src_dir.mkdir(parents=True, exist_ok=True)
        dest = src_dir / item.name
        if dest.exists():
            shutil.rmtree(dest) if dest.is_dir() else dest.unlink()
        shutil.move(str(item), str(dest))
        err.unlink(missing_ok=True)
        done += 1
        log(f"{cid}: {status['action']}")
    log(f"{done} built, {failed} failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
