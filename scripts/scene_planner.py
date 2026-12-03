#!/usr/bin/env python3
"""Validate story JSON and turn it into a renderable scene plan."""

from __future__ import annotations

import argparse
import copy
import json
import math
from pathlib import Path
from typing import Any

from asset_manager import PROJECT_ROOT, normalize_category, select_asset, select_background, select_character, slugify

GENRES = {"comedy", "adventure", "mystery", "horror", "fantasy", "emotional", "educational"}
ACTIONS = {"walking", "running", "jumping", "talking", "fighting", "sitting", "sleeping", "floating", "idle"}
ACTION_ALIASES = {
    "walk": "walking",
    "run": "running",
    "jump": "jumping",
    "talk": "talking",
    "speak": "talking",
    "fight": "fighting",
    "sit": "sitting",
    "sleep": "sleeping",
    "float": "floating",
    "stand": "idle",
    "standing": "idle",
}
EXPRESSIONS = {"neutral", "happy", "sad", "angry", "scared", "surprised"}


class StoryValidationError(ValueError):
    pass


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise StoryValidationError(message)


def normalize_action(value: Any) -> str:
    action = slugify(str(value or "idle"))
    action = ACTION_ALIASES.get(action, action)
    return action if action in ACTIONS else "idle"


def normalize_expression(value: Any) -> str:
    expr = slugify(str(value or "neutral"))
    aliases = {"joyful": "happy", "frightened": "scared", "afraid": "scared", "shocked": "surprised", "mad": "angry"}
    expr = aliases.get(expr, expr)
    return expr if expr in EXPRESSIONS else "neutral"


def validate_story(story: dict[str, Any]) -> dict[str, Any]:
    _require(isinstance(story, dict), "story root must be an object")
    story = copy.deepcopy(story)
    _require(bool(str(story.get("title") or "").strip()), "story.title is required")
    genre = slugify(str(story.get("genre") or ""))
    _require(genre in GENRES, f"story.genre must be one of {sorted(GENRES)}")
    story["genre"] = genre
    story.setdefault("logline", "")

    characters = story.get("characters")
    _require(isinstance(characters, list) and len(characters) >= 1, "story.characters must contain at least one character")
    seen_characters: set[str] = set()
    for index, character in enumerate(characters):
        _require(isinstance(character, dict), f"characters[{index}] must be an object")
        char_id = slugify(str(character.get("id") or character.get("name") or f"character_{index+1}"))
        _require(char_id not in seen_characters, f"duplicate character id: {char_id}")
        seen_characters.add(char_id)
        character["id"] = char_id
        character.setdefault("name", char_id.replace("_", " ").title())
        character["category"] = normalize_category(str(character.get("category") or "Boys"))
        character.setdefault("description", "")
        character.setdefault("voice_profile", "narrator")
        character.setdefault("asset_tags", [char_id])

    scenes = story.get("scenes")
    _require(isinstance(scenes, list) and len(scenes) >= 1, "story.scenes must contain at least one scene")
    seen_scenes: set[str] = set()
    for index, scene in enumerate(scenes):
        _require(isinstance(scene, dict), f"scenes[{index}] must be an object")
        scene_id = slugify(str(scene.get("id") or f"scene_{index+1:03d}"))
        _require(scene_id not in seen_scenes, f"duplicate scene id: {scene_id}")
        seen_scenes.add(scene_id)
        scene["id"] = scene_id
        duration = float(scene.get("duration_seconds") or 0)
        _require(duration > 0, f"{scene_id}.duration_seconds must be positive")
        scene["duration_seconds"] = round(duration, 2)
        scene.setdefault("background", {"category": "Forests", "tags": ["forest"]})
        scene.setdefault("camera", {"movement": "static"})
        scene.setdefault("music", {"mood": genre, "query": f"{genre} cartoon music"})
        scene.setdefault("sfx", [])
        scene.setdefault("objects", [])
        scene_characters = scene.get("characters")
        _require(isinstance(scene_characters, list) and len(scene_characters) >= 1, f"{scene_id}.characters must contain at least one character")
        for c_index, scene_character in enumerate(scene_characters):
            _require(isinstance(scene_character, dict), f"{scene_id}.characters[{c_index}] must be an object")
            char_id = slugify(str(scene_character.get("character_id") or scene_character.get("id") or ""))
            _require(char_id in seen_characters, f"{scene_id} references unknown character: {char_id}")
            scene_character["character_id"] = char_id
            scene_character["action"] = normalize_action(scene_character.get("action"))
            scene_character["expression"] = normalize_expression(scene_character.get("expression"))
            position = scene_character.setdefault("position", {})
            position.setdefault("x", 0.35 if c_index == 0 else 0.65)
            position.setdefault("y", 0.08)
            position.setdefault("scale", 1.0)
            position.setdefault("flip", c_index > 0)
        dialogue = scene.setdefault("dialogue", [])
        _require(isinstance(dialogue, list), f"{scene_id}.dialogue must be a list")
        for d_index, line in enumerate(dialogue):
            _require(isinstance(line, dict), f"{scene_id}.dialogue[{d_index}] must be an object")
            speaker = slugify(str(line.get("speaker") or "narrator"))
            _require(speaker == "narrator" or speaker in seen_characters, f"{scene_id} dialogue speaker is unknown: {speaker}")
            line["speaker"] = speaker
            _require(bool(str(line.get("text") or "").strip()), f"{scene_id}.dialogue[{d_index}].text is required")
            line["emotion"] = normalize_expression(line.get("emotion") or "neutral")
        for sfx in scene.get("sfx") or []:
            _require(isinstance(sfx, dict), f"{scene_id}.sfx entries must be objects")
            sfx.setdefault("type", "sparkle")
            sfx.setdefault("query", sfx["type"])
            sfx.setdefault("at_seconds", 0.0)
    story["duration_seconds"] = round(sum(float(s["duration_seconds"]) for s in scenes), 2)
    return story


def scale_story_durations(story: dict[str, Any], target_duration: float | None) -> dict[str, Any]:
    if not target_duration:
        return story
    story = copy.deepcopy(story)
    scenes = story["scenes"]
    current = sum(float(s["duration_seconds"]) for s in scenes)
    if current <= 0:
        raise StoryValidationError("story duration is zero")
    factor = float(target_duration) / current
    durations: list[float] = []
    for scene in scenes:
        durations.append(max(2.0, round(float(scene["duration_seconds"]) * factor, 2)))
    diff = round(float(target_duration) - sum(durations), 2)
    durations[-1] = round(max(2.0, durations[-1] + diff), 2)
    for scene, duration in zip(scenes, durations):
        scene["duration_seconds"] = duration
    story["duration_seconds"] = round(sum(durations), 2)
    return story


def recompute_timeline(plan: dict[str, Any]) -> dict[str, Any]:
    transition = float(plan.get("video", {}).get("transition_seconds", 0.25))
    cumulative = 0.0
    for index, scene in enumerate(plan.get("scenes", [])):
        start = max(0.0, cumulative - transition * index)
        scene["timeline_start_seconds"] = round(start, 3)
        scene["timeline_end_seconds"] = round(start + float(scene["duration_seconds"]), 3)
        cumulative += float(scene["duration_seconds"])
    plan["duration_seconds"] = round(plan["scenes"][-1]["timeline_end_seconds"], 3) if plan.get("scenes") else 0.0
    return plan


def _estimate_dialogue_timing(scene: dict[str, Any]) -> list[dict[str, Any]]:
    cursor = 0.25
    lines: list[dict[str, Any]] = []
    for index, line in enumerate(scene.get("dialogue") or []):
        words = max(1, len(str(line.get("text") or "").split()))
        duration = round(0.45 + words * 0.38, 2)
        lines.append(
            {
                "line_index": index,
                "speaker": line["speaker"],
                "text": line["text"],
                "emotion": line.get("emotion", "neutral"),
                "estimated_start_seconds": round(cursor, 2),
                "estimated_duration_seconds": duration,
            }
        )
        cursor += duration + 0.25
    return lines


def _derive_effects(scene: dict[str, Any]) -> list[dict[str, Any]]:
    effects: list[dict[str, Any]] = []
    for sfx in scene.get("sfx") or []:
        sfx_type = slugify(str(sfx.get("type") or ""))
        if sfx_type in {"sparkle", "magic", "magic_sparkle"}:
            effects.append({"type": "sparkle", "asset_tags": ["sparkle"], "at_seconds": float(sfx.get("at_seconds") or 0), "position": {"x": 0.5, "y": 0.42, "scale": 1.0}})
        elif sfx_type in {"ghost_whoosh", "whoosh", "spooky_whoosh"}:
            effects.append({"type": "whoosh", "asset_tags": ["whoosh"], "at_seconds": float(sfx.get("at_seconds") or 0), "position": {"x": 0.68, "y": 0.35, "scale": 1.0}})
        elif sfx_type in {"rain", "rain_ambience"}:
            effects.append({"type": "rain", "asset_tags": ["rain"], "at_seconds": float(sfx.get("at_seconds") or 0), "position": {"x": 0.5, "y": 0.55, "scale": 2.2}})
    return effects


def build_render_plan(
    story: dict[str, Any],
    catalog: dict[str, Any],
    settings: dict[str, Any],
    *,
    target_duration: float | None = None,
) -> dict[str, Any]:
    story = validate_story(story)
    story = scale_story_durations(story, target_duration)
    characters_by_id = {c["id"]: c for c in story["characters"]}
    resolved_characters: dict[str, Any] = {}
    for char_id, character in characters_by_id.items():
        resolved_characters[char_id] = select_character(catalog, character)

    plan: dict[str, Any] = {
        "title": story["title"],
        "genre": story["genre"],
        "logline": story.get("logline", ""),
        "video": dict(settings.get("video") or {}),
        "characters": {
            char_id: {
                "id": char_id,
                "name": characters_by_id[char_id].get("name"),
                "category": characters_by_id[char_id].get("category"),
                "description": characters_by_id[char_id].get("description"),
                "voice_profile": characters_by_id[char_id].get("voice_profile"),
                "asset": resolved_characters[char_id],
            }
            for char_id in characters_by_id
        },
        "scenes": [],
    }

    for scene in story["scenes"]:
        background = select_background(catalog, scene.get("background"))
        scene_plan: dict[str, Any] = {
            "id": scene["id"],
            "duration_seconds": float(scene["duration_seconds"]),
            "background": background,
            "camera": scene.get("camera") or {"movement": "static"},
            "music": scene.get("music") or {},
            "sfx": scene.get("sfx") or [],
            "characters": [],
            "objects": [],
            "effects": [],
            "dialogue": _estimate_dialogue_timing(scene),
        }
        for index, scene_character in enumerate(scene["characters"]):
            char_id = scene_character["character_id"]
            position = dict(scene_character.get("position") or {})
            position["x"] = min(0.92, max(0.08, float(position.get("x", 0.35 if index == 0 else 0.65))))
            position["y"] = min(0.75, max(0.0, float(position.get("y", 0.08))))
            position["scale"] = min(1.6, max(0.45, float(position.get("scale", 1.0))))
            position["flip"] = bool(position.get("flip", index > 0))
            scene_plan["characters"].append(
                {
                    "character_id": char_id,
                    "name": characters_by_id[char_id].get("name"),
                    "action": scene_character["action"],
                    "expression": scene_character["expression"],
                    "position": position,
                    "z_order": index,
                }
            )
        for obj in scene.get("objects") or []:
            tags = list(obj.get("asset_tags") or [])
            if obj.get("type"):
                tags.append(str(obj["type"]))
            asset = select_asset(catalog, section="Objects", tags=tags, required=False)
            if asset:
                scene_plan["objects"].append({"asset": asset, "position": obj.get("position") or {"x": 0.5, "y": 0.35, "scale": 1.0}, "action": obj.get("action") or "idle"})
        for effect in _derive_effects(scene):
            asset = select_asset(catalog, section="Effects", tags=effect.get("asset_tags") or [], required=False)
            if asset:
                effect = dict(effect)
                effect["asset"] = asset
                scene_plan["effects"].append(effect)
        plan["scenes"].append(scene_plan)

    return recompute_timeline(plan)


def load_json(path: Path | str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(data: dict[str, Any], path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a render plan from a story and asset catalogue")
    parser.add_argument("--story", required=True)
    parser.add_argument("--catalog", default=str(PROJECT_ROOT / "temp" / "asset_catalog.json"))
    parser.add_argument("--settings", default=str(PROJECT_ROOT / "config" / "settings.json"))
    parser.add_argument("--duration-seconds", type=float)
    parser.add_argument("--out", default=str(PROJECT_ROOT / "temp" / "plan.json"))
    args = parser.parse_args()
    plan = build_render_plan(load_json(args.story), load_json(args.catalog), load_json(args.settings), target_duration=args.duration_seconds)
    write_json(plan, args.out)
    print(json.dumps({"title": plan["title"], "scenes": [s["id"] for s in plan["scenes"]], "duration_seconds": plan["duration_seconds"], "out": args.out}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
