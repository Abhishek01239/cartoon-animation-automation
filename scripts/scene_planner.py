#!/usr/bin/env python3
"""3D story validation and cinematic shot planning.

Stories are structured JSON: characters, scenes with shots (type, timing,
actions) and dialogue. The planner validates the story and assigns concrete
camera positions per shot type, tracking character positions through actions
so shots stay continuous.
"""
from __future__ import annotations
import json, math, re
from pathlib import Path
from typing import Any

GENRES = {"comedy", "adventure", "mystery", "fantasy", "emotional", "educational"}
SHOT_TYPES = {"wide_establishing", "tracking_side", "medium_two_shot", "closeup_reaction",
              "over_shoulder", "wide_finale", "low_angle", "object_closeup", "reaction"}
ACTION_TYPES = {"walk", "idle", "talk", "point", "pick_up", "unlock", "wave", "look"}
import cast as series_cast
import library
import vehicle_motion
CHARACTER_IDS = set(series_cast.ALL_IDS)          # recurring cast only (config/cast.json)
HUMAN_IDS = set(series_cast.HUMAN_IDS)
ENVIRONMENTS = {"sunny_park", "schoolyard", "beach", "kitchen", "living_room", "forest"}
START_POSITIONS = dict(series_cast.START_POSITIONS)
CHEST_POS = (3.1, 0.5)
VOICE_PROFILES = {**series_cast.VOICE_PROFILES, "dog": "animal"}
KEY_POS = (0.5, 0.2)

class StoryValidationError(ValueError):
    pass

def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise StoryValidationError(msg)

INDOOR_WORDS = ("room", "kitchen", "house", "home", "inside", "indoor", "bed", "office", "loft", "living",
                "attic", "library", "classroom", "shop", "store", "basement", "hall", "studio", "cottage")

def closest_environment(name: str, envs: list[str], notes: dict | None = None) -> str:
    """The writer named a place that is not one of the sets: use the set that fits best (shared
    words first, then indoors/outdoors), so a story is never thrown away for its place name."""
    notes = notes or {}
    stop = {"the", "a", "an", "of", "and", "with", "in", "on", "indoors", "outdoors"}
    words = set(re.findall(r"[a-z]+", name.lower().replace("_", " "))) - stop
    def env_words(e):
        return set(re.findall(r"[a-z]+", f"{e} {notes.get(e, '')}".lower().replace("_", " "))) - stop
    best = max(envs, key=lambda e: len(words & env_words(e)))
    if words & env_words(best):
        return best
    def is_indoor(e):
        n = str(notes.get(e, "")).upper()
        return n.startswith("INDOORS") or (not n.startswith("OUTDOORS") and any(w in e for w in INDOOR_WORDS))
    want_indoor = any(w in name.lower() for w in INDOOR_WORDS)
    return next((e for e in envs if is_indoor(e) == want_indoor), envs[0])

ACTION_ALIASES = {
    "walk": ("walk", "run", "go", "move", "step", "approach", "follow", "enter", "exit", "leave", "arrive", "come", "hurry", "chase", "sneak", "march", "stroll"),
    "talk": ("talk", "say", "speak", "shout", "ask", "reply", "answer", "whisper", "call", "explain", "tell", "yell", "sing", "giggle", "laugh"),
    "point": ("point", "show", "gesture", "indicate", "present"),
    "pick_up": ("pick", "grab", "take", "lift", "hold", "find", "collect", "catch", "get"),
    "unlock": ("unlock", "open"),
    "wave": ("wave", "greet", "cheer", "celebrate", "jump", "dance", "clap", "hug", "happy", "excited", "high_five", "hi"),
    "look": ("look", "see", "watch", "search", "observe", "peek", "notice", "stare", "examine", "inspect", "read", "think", "wonder", "curious", "surprised", "gasp"),
}
SHOT_ALIASES = {"wide": "wide_establishing", "establish": "wide_establishing", "track": "tracking_side",
                "follow": "tracking_side", "two": "medium_two_shot", "medium": "medium_two_shot",
                "close": "closeup_reaction", "shoulder": "over_shoulder", "final": "wide_finale",
                "ending": "wide_finale", "low": "low_angle", "object": "object_closeup", "insert": "object_closeup",
                "reaction": "reaction"}

def _num(x: Any, default: float) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default

def _map_action(name: str) -> str:
    n = str(name or "").lower().strip().replace("-", "_").replace(" ", "_")
    if n in ACTION_TYPES:
        return n
    for act, words in ACTION_ALIASES.items():
        if any(n.startswith(w) or w in n.split("_") for w in words):
            return act
    return "idle"

def _map_shot(name: str) -> str:
    n = str(name or "").lower()
    if n in SHOT_TYPES:
        return n
    return next((v for k, v in SHOT_ALIASES.items() if k in n), "medium_two_shot")

def repair_story(story: Any, *, genre: str | None = None, duration_seconds: float | None = None,
                 allowed: set[str] | list[str] | None = None, assets: dict | None = None) -> dict[str, Any]:
    """Fix the small mistakes a story writer makes (unknown action or shot names, characters not in
    the cast, overlapping shots, stray speakers...) so a good story is never thrown away for them.
    validate_story still checks the result."""
    _require(isinstance(story, dict), "story must be a JSON object")
    pool = set(allowed) if allowed is not None else set(CHARACTER_IDS)
    objects = list((assets or {}).get("objects") or library.BUILT_IN_OBJECTS)
    if story.get("genre") not in GENRES:
        story["genre"] = genre if genre in GENRES else "adventure"
    duration = float(duration_seconds or _num(story.get("duration_seconds"), 60.0))
    story["duration_seconds"] = duration
    story["title"] = str(story.get("title") or "A New Adventure").strip()
    scenes = [sc for sc in (story.get("scenes") or []) if isinstance(sc, dict)]
    _require(bool(scenes), "story needs scenes")
    story["scenes"] = scenes
    # characters: only cast members, no repeats; anyone who acts or speaks is cast
    chars, seen = [], set()
    def add(cid):
        if cid in pool and cid not in seen:
            seen.add(cid); chars.append({"id": cid})
    for c in story.get("characters") or []:
        add(c.get("id") if isinstance(c, dict) else c)
    for sc in scenes:
        for line in sc.get("dialogue") or []:
            if isinstance(line, dict):
                add(line.get("speaker"))
        for sh in sc.get("shots") or []:
            for a in (sh.get("actions") or []) if isinstance(sh, dict) else []:
                if isinstance(a, dict):
                    add(a.get("character"))
    for cid in sorted(pool):                       # never an empty cast
        if len([c for c in chars if c["id"] in series_cast.HUMAN_IDS]) >= 2:
            break
        if cid in series_cast.HUMAN_IDS:
            add(cid)
    story["characters"] = chars
    ids = {c["id"] for c in chars}
    humans = ids & series_cast.HUMAN_IDS
    pet = series_cast.PET["id"] if series_cast.PET else "dog"
    # shots: known types, in order, contiguous from 0 to the end of the story
    all_shots = []
    for sc in scenes:
        sc["shots"] = [sh for sh in (sc.get("shots") or []) if isinstance(sh, dict)]
        if not sc["shots"]:
            sc["shots"] = [{"id": f"{sc.get('id', 'scene')}_s1", "type": "medium_two_shot", "actions": []}]
        all_shots.extend(sc["shots"])
    n = len(all_shots)
    lengths = []
    for sh in all_shots:                  # keep each shot's own length, scaled to fill the story
        ln = _num(sh.get("end"), 0.0) - _num(sh.get("start"), 0.0)
        lengths.append(ln if ln > 0.3 else duration / n)
    scale = duration / sum(lengths)
    t = 0.0
    for i, sh in enumerate(all_shots):
        sh["type"] = _map_shot(sh.get("type"))
        end = duration if i == n - 1 else round(t + lengths[i] * scale, 2)
        sh["start"], sh["end"] = round(t, 2), end
        t = end
        acts = []
        for a in sh.get("actions") or []:
            if not isinstance(a, dict) or a.get("character") not in ids:
                continue
            a["action"] = _map_action(a.get("action"))
            if a["character"] == pet and a["action"] not in ("walk", "idle", "look"):
                a["action"] = "idle"
            if a["action"] == "pick_up" and a.get("object", objects[0] if objects else None) not in objects:
                a["object"] = objects[0] if objects else None
                if not objects:
                    a["action"] = "point"
            if a["action"] == "unlock" and "treasure_chest" not in objects and a.get("object") != "treasure_chest":
                a["action"] = "point"
            if a["action"] == "walk" and not (isinstance(a.get("to"), (list, tuple)) and len(a["to"]) >= 2):
                a["action"] = "idle"
            acts.append(a)
        sh["actions"] = acts
    # dialogue: human cast speakers, real text, inside the story
    for sc in scenes:
        lines = []
        for line in sc.get("dialogue") or []:
            if not isinstance(line, dict) or not str(line.get("text", "")).strip():
                continue
            if line.get("speaker") not in humans:
                if not humans:
                    continue
                line["speaker"] = sorted(humans)[0]
            line["start"] = round(min(max(_num(line.get("start"), 0.0), 0.0), duration - 1.0), 2)
            lines.append(line)
        sc["dialogue"] = lines
    return story

def validate_story(story: dict[str, Any], allowed: set[str] | list[str] | None = None,
                   assets: dict | None = None) -> dict[str, Any]:
    """Check a story; `allowed` limits the characters (e.g. to those with 3D models) and `assets`
    (library.story_assets()) the backgrounds and objects. Without `assets` the built-ins and any
    library model that is here are accepted."""
    if assets is None:
        lib = library.load()
        envs = ENVIRONMENTS | set(library.available("backgrounds", data=lib))
        props_here = library.available("props", data=lib)
        objects = set(library.BUILT_IN_OBJECTS) | {k for k, v in props_here.items() if library.pickable(v)}
        known_props = set(props_here)
    else:
        envs, objects, known_props = set(assets["environments"]), set(assets["objects"]), set(assets["props"])
    if assets is None:
        vehicles = {k for k, v in props_here.items() if library.is_vehicle(v)}
    else:
        vehicles = set(assets.get("vehicles", []))
    for field in ("title", "genre", "characters", "scenes", "duration_seconds"):
        _require(field in story, f"story missing {field}")
    _require(story["genre"] in GENRES, f"genre must be one of {sorted(GENRES)}")
    char_ids = [c.get("id") for c in story["characters"]]
    _require(bool(char_ids) and len(set(char_ids)) == len(char_ids), "characters need unique ids")
    human_ids = set()
    for c in story["characters"]:
        cid = str(c.get("id") or "")
        pool = set(allowed) if allowed is not None else CHARACTER_IDS
        _require(cid in pool, f"character {cid!r} is not available; use only {sorted(pool)}")
        # The cast's look, name and voice are fixed: whatever the writer sent is replaced.
        c.pop("spec", None)
        if cid in series_cast.CHARACTERS:
            c["name"] = series_cast.CHARACTERS[cid]["name"]
            human_ids.add(cid)
        elif series_cast.PET:
            c["name"] = series_cast.PET["name"]
    duration = float(story["duration_seconds"])
    _require(duration >= 15, "duration_seconds must be at least 15")
    notes = (assets or {}).get("environment_notes", {}) if assets is not None else {}
    for scene in story["scenes"]:
        if scene.get("environment") not in envs and envs:
            scene["environment"] = closest_environment(str(scene.get("environment") or ""), sorted(envs), notes)
        _require(scene.get("environment") in envs, f"environment must be one of {sorted(envs)}")
        # set dressing: unknown names are dropped (never fatal), known library props kept
        scene["props"] = [x for x in scene.get("props", []) if isinstance(x, str) and x in known_props]
        _require(scene.get("shots"), "scene needs shots")
        for shot in scene["shots"]:          # a vehicle move: kept only when it names a vehicle we have
            v = shot.get("vehicle")
            if v is None:
                continue
            if isinstance(v, str):
                v = {"id": v, "move": "pass"}
            if isinstance(v, dict) and v.get("id") in vehicles and v.get("move") in vehicle_motion.MOVES:
                shot["vehicle"] = {"id": v["id"], "move": v["move"]}
                if v["id"] not in scene["props"]:
                    scene["props"].insert(0, v["id"])
            else:
                shot.pop("vehicle")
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
                if action.get("action") == "pick_up":
                    _require(action.get("object", "golden_key") in objects,
                             f"pick_up object must be one of {sorted(objects)}")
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
