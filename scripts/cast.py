#!/usr/bin/env python3
"""The recurring cast: one source of truth for stories, validation, voices and rendering.

Every episode is a new story with the SAME characters (config/cast.json), so
they look, sound and behave the same in every video.
"""
from __future__ import annotations
import json, os
from pathlib import Path

# CAST_FILE points at another cast (the tests use tests/fixtures/cast.json).
CAST_PATH = Path(os.environ.get("CAST_FILE") or Path(__file__).resolve().parent.parent / "config" / "cast.json")
REFERENCE_HEIGHT = 1.85   # height of the reference rig in blender_engine


def load_cast(path: Path | str | None = None) -> dict:
    return json.loads(Path(path or CAST_PATH).read_text(encoding="utf-8"))


CAST = load_cast()
SERIES = CAST["series"]
CHARACTERS = {c["id"]: c for c in CAST["characters"]}
PET = CAST.get("pet") or None          # optional: the cast may have no pet
HUMAN_IDS = set(CHARACTERS)
ALL_IDS = HUMAN_IDS | ({PET["id"]} if PET else set())
START_POSITIONS = {**{cid: tuple(c["start"]) for cid, c in CHARACTERS.items()},
                   **({PET["id"]: tuple(PET["start"])} if PET else {})}
VOICE_PROFILES = {cid: c["voice"] for cid, c in CHARACTERS.items()}
HEIGHTS = {cid: float(c["look"]["height"]) for cid, c in CHARACTERS.items()}
# A sculpted model (tools/import_character.py) is built in rig units whose leg matches the
# physics rig; its full height in those units is "rig_height" (the head is cartoon-big).
RIG_HEIGHTS = {cid: float(c["look"].get("rig_height", REFERENCE_HEIGHT)) for cid, c in CHARACTERS.items()}
MODELS = {cid: c["look"]["model"] for cid, c in CHARACTERS.items() if c["look"].get("model")}


def scale_of(cid: str) -> float:
    return HEIGHTS.get(cid, REFERENCE_HEIGHT) / RIG_HEIGHTS.get(cid, REFERENCE_HEIGHT)


ROOT = CAST_PATH.parent.parent


def model_ids(root: Path | str | None = None) -> list[str]:
    """Characters whose 3D model file is actually here (private assets checked out)."""
    base = Path(root) if root else ROOT
    return [cid for cid, rel in MODELS.items() if (base / rel).is_file()]


def story_pool(mode: str = "models", root: Path | str | None = None) -> tuple[list[str], str]:
    """Which characters the story writer may cast, and why.

    mode "models": only characters with a 3D model in the library (the user's assets).
    If none is available (private assets missing) the whole cast is used, so the daily
    episode still renders, and the reason says so. mode "all": the whole cast.
    """
    if mode == "models":
        ids = model_ids(root)
        if ids:
            return ids, f"3D models in the library: {', '.join(ids)}"
        if not ALL_IDS:
            return [], "no characters yet: upload a character model to the private repo's Inbox/Characters/"
        return sorted(ALL_IDS), "WARNING: no 3D models found (private assets not checked out); using the whole cast"
    return sorted(ALL_IDS), "whole cast"


def prompt_summary(ids: list[str] | set[str] | None = None) -> str:
    """Cast description for the story writer (only `ids` when given)."""
    keep = set(ids) if ids is not None else ALL_IDS
    lines = [f"- {c['id']}: {c['name']} (age {c['age']}, {c['role']}). {c['personality']}"
             + (f" Looks: {c['looks']}." if c.get("looks") else "")
             for c in CAST["characters"] if c["id"] in keep]
    if PET and PET["id"] in keep:
        lines.append(f"- {PET['id']}: {PET['name']}, {PET['role']}. {PET['personality']}")
    return "\n".join(lines)
