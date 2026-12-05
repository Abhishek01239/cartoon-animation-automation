#!/usr/bin/env python3
"""3D story validation and cinematic shot planning.

Stories are structured JSON: characters, scenes with shots (type, timing,
actions) and dialogue. The planner validates the story and assigns concrete
camera positions per shot type, tracking character positions through actions
so shots stay continuous.
"""
from __future__ import annotations
import json, math
from pathlib import Path
from typing import Any

GENRES = {"comedy", "adventure", "mystery", "horror", "fantasy", "emotional", "educational"}
SHOT_TYPES = {"wide_establishing", "tracking_side", "medium_two_shot", "closeup_reaction",
              "over_shoulder", "wide_finale", "low_angle", "object_closeup", "reaction"}
ACTION_TYPES = {"walk", "idle", "talk", "point", "pick_up", "unlock", "wave", "look"}
CHARACTER_IDS = {"milo", "mia", "arjun", "sara", "grandpa", "grandma", "chotu", "villain", "dog"}
HUMAN_IDS = CHARACTER_IDS - {"dog"}
ENVIRONMENTS = {"sunny_park", "schoolyard", "beach", "kitchen", "living_room", "forest"}
START_POSITIONS = {"milo": (-6.0, 0.0), "mia": (-6.8, 0.9), "arjun": (-6.2, -0.6), "sara": (-6.6, 0.5), "grandpa": (-6.4, 0.9), "grandma": (-6.9, 0.2), "chotu": (-5.8, 1.2), "villain": (-6.5, -0.9), "dog": (-7.4, 1.7)}
CHEST_POS = (3.1, 0.5)
VOICE_PROFILES = {"milo": "boy", "mia": "girl", "arjun": "boy", "sara": "girl", "grandpa": "elder", "grandma": "girl", "chotu": "boy", "villain": "villain", "dog": "animal"}
HAIR_STYLES = {"spiky", "curly", "long", "bun", "bald", "slick", "short"}
VOICE_NAMES = {"boy", "girl", "elder", "villain", "narrator"}
ACCESSORIES = {"glasses", "mustache", "headband", "flower", "hoodie", "vest", "cardigan", "coat", "cane", "skirt", "collar"}

def _color(value, field: str) -> list:
    _require(isinstance(value, (list, tuple)) and len(value) == 3, f"spec.{field} must be [r,g,b]")
    out = [float(v) for v in value]
    _require(all(0.0 <= v <= 1.0 for v in out), f"spec.{field} values must be 0-1")
    return out

def normalize_character_spec(character: dict) -> dict | None:
    """Validate a Groq-generated character spec; registered cast may omit it."""
    spec = character.get("spec")
    if spec is None:
        return None
    _require(isinstance(spec, dict), "character spec must be an object")
    out = {}
    for field in ("skin", "hair", "top", "bottom", "shoes"):
        out[field] = _color(spec.get(field), field)
    height = float(spec.get("height", 1.8))
    _require(1.2 <= height <= 2.1, "spec.height must be 1.2-2.1")
    out["height"] = height
    out["girl"] = bool(spec.get("girl", False))
    hair_style = str(spec.get("hair_style", "short"))
    _require(hair_style in HAIR_STYLES, f"spec.hair_style must be one of {sorted(HAIR_STYLES)}")
    out["hair_style"] = hair_style
    voice = str(spec.get("voice", "girl" if out["girl"] else "boy"))
    _require(voice in VOICE_NAMES, f"spec.voice must be one of {sorted(VOICE_NAMES)}")
    out["voice"] = voice
    accessories = [str(a) for a in spec.get("accessories", [])]
    _require(set(accessories) <= ACCESSORIES, f"spec.accessories must be from {sorted(ACCESSORIES)}")
    out["accessories"] = accessories
    out["age_group"] = str(spec.get("age_group", "adult"))
    return out
KEY_POS = (0.5, 0.2)

class StoryValidationError(ValueError):
    pass

def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise StoryValidationError(msg)

def validate_story(story: dict[str, Any]) -> dict[str, Any]:
    for field in ("title", "genre", "characters", "scenes", "duration_seconds"):
        _require(field in story, f"story missing {field}")
    _require(story["genre"] in GENRES, f"genre must be one of {sorted(GENRES)}")
    char_ids = [c.get("id") for c in story["characters"]]
    _require(bool(char_ids) and len(set(char_ids)) == len(char_ids), "characters need unique ids")
    human_ids = set()
    for c in story["characters"]:
        cid = str(c.get("id") or "")
        _require(cid.replace("_", "").isalnum() and cid == cid.lower(), "character id must be a lowercase slug")
        spec = normalize_character_spec(c)
        if spec is not None:
            c["spec"] = spec
        _require(cid in CHARACTER_IDS or spec is not None or cid == "dog",
                 f"new character {cid} needs a detailed spec")
        if cid != "dog":
            human_ids.add(cid)
    duration = float(story["duration_seconds"])
    _require(duration >= 15, "duration_seconds must be at least 15")
    for scene in story["scenes"]:
        _require(scene.get("environment") in ENVIRONMENTS, f"environment must be one of {sorted(ENVIRONMENTS)}")
        _require(scene.get("shots"), "scene needs shots")
        last_end = 0.0
        for shot in scene["shots"]:
            _require(shot.get("type") in SHOT_TYPES, f"unknown shot type {shot.get('type')}")
            _require(float(shot["end"]) > float(shot["start"]), "shot end must be after start")
            _require(float(shot["start"]) >= last_end - 0.01, "shots must not overlap")
            last_end = float(shot["end"])
            for action in shot.get("actions", []):
                _require(action.get("character") in char_ids, "action character must be a story character")
                _require(action.get("character") != "dog" or action.get("action") in ("walk", "idle", "look"), "dog actions are walk/idle/look only")
                _require(action.get("action") in ACTION_TYPES, f"unknown action {action.get('action')}")
        for line in scene.get("dialogue", []):
            _require(line.get("speaker") in human_ids, "dialogue speaker must be a human story character")
            _require(bool(str(line.get("text", "")).strip()), "dialogue text required")
            _require(0 <= float(line["start"]) < duration, "dialogue start outside story duration")
    lines = sorted((float(l["start"]), float(l.get("duration", 2.0))) for sc in story["scenes"] for l in sc.get("dialogue", []))
    if lines:
        prev_end = lines[0][0] + lines[0][1]
        for start, dur in lines[1:]:
            _require(start - prev_end <= 12.0, "dialogue gap over 12s: story would feel silent")
            prev_end = max(prev_end, start + dur)
    return story

def _camera_for(shot: dict, positions: dict) -> dict:
    xs = [p[0] for p in positions.values()]; ys = [p[1] for p in positions.values()]
    mid = (sum(xs) / len(xs), sum(ys) / len(ys))
    t = shot["type"]
    if t == "wide_establishing":
        return {"position": [0, -11, 3.4], "target": [mid[0] * 0.4, 0.3, 1.0]}
    if t == "tracking_side":
        return {"position": [mid[0] - 1.2, -5.6, 1.7], "target": [mid[0], mid[1], 1.1],
                "move_to": [mid[0] + 1.6, -5.6, 1.7]}
    if t in ("medium_two_shot", "reaction"):
        return {"position": [mid[0] + 1.6, -4.4, 1.8], "target": [mid[0], mid[1], 1.1]}
    if t in ("closeup_reaction", "object_closeup"):
        return {"position": [mid[0] + 1.9, -2.7, 1.5], "target": [mid[0] + 0.3, mid[1], 0.9]}
    if t == "over_shoulder":
        return {"position": [mid[0] - 1.4, -4.8, 2.0], "target": [CHEST_POS[0], CHEST_POS[1], 0.9]}
    if t == "low_angle":
        return {"position": [mid[0] + 1.0, -3.4, 0.7], "target": [mid[0], mid[1], 1.3]}
    return {"position": [0.8, -7.5, 2.6], "target": [1.2, 0.4, 1.0]}  # wide_finale

def build_render_plan(story: dict, catalog: dict | None = None, settings: dict | None = None,
                      target_duration: float | None = None) -> dict:
    story = validate_story(story)
    duration = float(story["duration_seconds"])
    if target_duration and abs(target_duration - duration) > 0.5:
        scale = float(target_duration) / duration
        for scene in story["scenes"]:
            for shot in scene["shots"]:
                shot["start"] = round(float(shot["start"]) * scale, 2)
                shot["end"] = round(float(shot["end"]) * scale, 2)
            for line in scene.get("dialogue", []):
                line["start"] = round(float(line["start"]) * scale, 2)
        story["duration_seconds"] = float(target_duration)
        duration = float(target_duration)
    positions = {}
    for i, c in enumerate(story['characters']):
        positions[c['id']] = START_POSITIONS.get(c['id'], (-6.0 - 0.4 * i, 0.3 * ((i % 3) - 1)))
    shots = []
    rl_scenes = []
    for scene in story["scenes"]:
        for shot in scene["shots"]:
            shot = dict(shot)
            shot["camera"] = _camera_for(shot, positions)
            shot["scene"] = scene["id"]; shot["environment"] = scene["environment"]
            shots.append(shot)
            for action in shot.get("actions", []):
                if action.get("action") == "walk" and action.get("to"):
                    positions[action["character"]] = (float(action["to"][0]), float(action["to"][1]))
        first_actions = []
        for shot in scene["shots"]:
            for action in shot.get("actions", []):
                first_actions.append({"character_id": action["character"], "action": action["action"],
                                      "expression": "neutral"})
        rl_scenes.append({"id": scene["id"],
                          "background": {"name": scene["environment"], "category": "outdoor"},
                          "characters": first_actions[:4], "effects": [], "music": {"mood": story["genre"]}})
    shots.sort(key=lambda s: float(s["start"]))
    video = (settings or {}).get("video", {})
    return {
        "title": story["title"], "genre": story["genre"], "duration_seconds": duration,
        "video": {"width": int(video.get("render_width", 1600)), "height": int(video.get("render_height", 900)),
                  "output_width": int(video.get("width", 1920)), "output_height": int(video.get("height", 1080)),
                  "fps": int(video.get("fps", 30)),
                  "target_loudness_lufs": float(video.get("target_loudness_lufs", -16.0))},
        "motion_version": 2,
        "story": story, "shots": shots, "scenes": rl_scenes,
        "characters": {c["id"]: {"category": c.get("category", "human"),
                                 "voice_profile": VOICE_PROFILES.get(c["id"], "boy")}
                       for c in story["characters"]},
    }

def recompute_timeline(plan: dict) -> dict:
    return plan

def load_json(path: Path | str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))

def write_json(data: Any, path: Path | str) -> Path:
    p = Path(path); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return p
