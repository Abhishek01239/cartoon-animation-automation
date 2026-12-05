#!/usr/bin/env python3
"""The recurring cast: one source of truth for stories, validation, voices and rendering.

Every episode is a new story with the SAME characters (config/cast.json), so
they look, sound and behave the same in every video.
"""
from __future__ import annotations
import json
from pathlib import Path

CAST_PATH = Path(__file__).resolve().parent.parent / "config" / "cast.json"
REFERENCE_HEIGHT = 1.85   # height of the reference rig in blender_engine


def load_cast(path: Path | str | None = None) -> dict:
    return json.loads(Path(path or CAST_PATH).read_text(encoding="utf-8"))


CAST = load_cast()
SERIES = CAST["series"]
CHARACTERS = {c["id"]: c for c in CAST["characters"]}
PET = CAST["pet"]
HUMAN_IDS = set(CHARACTERS)
ALL_IDS = HUMAN_IDS | {PET["id"]}
START_POSITIONS = {**{cid: tuple(c["start"]) for cid, c in CHARACTERS.items()}, PET["id"]: tuple(PET["start"])}
VOICE_PROFILES = {cid: c["voice"] for cid, c in CHARACTERS.items()}
HEIGHTS = {cid: float(c["look"]["height"]) for cid, c in CHARACTERS.items()}
# A sculpted model (tools/import_character.py) is built in rig units whose leg matches the
# physics rig; its full height in those units is "rig_height" (the head is cartoon-big).
RIG_HEIGHTS = {cid: float(c["look"].get("rig_height", REFERENCE_HEIGHT)) for cid, c in CHARACTERS.items()}
MODELS = {cid: c["look"]["model"] for cid, c in CHARACTERS.items() if c["look"].get("model")}


def scale_of(cid: str) -> float:
    return HEIGHTS.get(cid, REFERENCE_HEIGHT) / RIG_HEIGHTS.get(cid, REFERENCE_HEIGHT)


def prompt_summary() -> str:
    """Cast description for the story writer."""
    lines = [f"- {c['id']}: {c['name']} (age {c['age']}, {c['role']}). {c['personality']}"
             for c in CAST["characters"]]
    lines.append(f"- {PET['id']}: {PET['name']}, {PET['role']}. {PET['personality']}")
    return "\n".join(lines)
