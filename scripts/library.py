#!/usr/bin/env python3
"""The owner's prop and background models: one list for the story writer, validator and renderer.

config/library.json (public: names and sizes only) lists every prop and background built from
the private repo's Inbox/ by tools/import_private_models.py; the models themselves live in the
private assets repo (private_assets/Props/<id>/<id>.blend, private_assets/Backgrounds/<id>/...).
An entry is used only when its model file is actually here.
"""
from __future__ import annotations
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIBRARY_PATH = ROOT / "config" / "library.json"
BUILT_IN_ENVIRONMENTS = ["sunny_park", "schoolyard", "beach", "kitchen", "living_room", "forest"]
BUILT_IN_OBJECTS = ["golden_key", "gift", "ball", "trophy"]
MAX_PICKABLE_M = 0.6          # taller props can't be carried in one hand


def load(path: Path | str | None = None) -> dict:
    p = Path(path or LIBRARY_PATH)
    data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    data.setdefault("props", {}); data.setdefault("backgrounds", {})
    return data


def save(data: dict, path: Path | str | None = None) -> None:
    Path(path or LIBRARY_PATH).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _here(entry: dict, root: Path | str | None) -> bool:
    return (Path(root or ROOT) / entry.get("file", "_none_")).is_file()


def available(kind: str, root: Path | str | None = None, data: dict | None = None) -> dict:
    """Entries of `kind` ("props" or "backgrounds") whose model file is here."""
    data = data or load()
    return {k: v for k, v in data.get(kind, {}).items() if _here(v, root)}


def pickable(entry: dict) -> bool:
    return bool(entry.get("pickable")) and float(entry.get("height_m", 1.0)) <= MAX_PICKABLE_M


def is_vehicle(entry: dict) -> bool:
    """Built with separate wheels (tools/auto_asset.py): it can drive in a story."""
    return bool(entry.get("vehicle"))


def prop_scale(entry: dict) -> float:
    """Scale that gives the built prop its real height (from the profile)."""
    built = float(entry.get("built_height") or 0)
    real = float(entry.get("height_m") or 0)
    return real / built if built > 0 and real > 0 else 1.0


def story_assets(root: Path | str | None = None, data: dict | None = None) -> dict:
    """What the story may use: the owner's backgrounds / props when there are any, else built-ins."""
    bgs = available("backgrounds", root, data)
    props = available("props", root, data)
    picks = {k: v for k, v in props.items() if pickable(v)}
    return {
        "environments": sorted(bgs) or list(BUILT_IN_ENVIRONMENTS),
        "environment_notes": {k: v.get("description") or v.get("name") or k for k, v in bgs.items()},
        "objects": sorted(picks) or list(BUILT_IN_OBJECTS),
        "object_notes": {k: v.get("description") or v.get("name") or k for k, v in picks.items()},
        "props": sorted(props),
        "vehicles": sorted(k for k, v in props.items() if is_vehicle(v)),
        "prop_notes": {k: v.get("description") or v.get("name") or k for k, v in props.items()},
        "own_backgrounds": bool(bgs), "own_objects": bool(picks),
    }
