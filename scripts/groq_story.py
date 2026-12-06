#!/usr/bin/env python3
"""Generate original 3D cartoon stories with the Groq API (key from GROQ_API_KEY)."""
from __future__ import annotations
import json, os, re
from pathlib import Path
from typing import Any

import cast as series_cast
import library
from asset_manager import PROJECT_ROOT, catalog_summary
from scene_planner import StoryValidationError, repair_story, validate_story

DEFAULT_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-oss-120b"
FALLBACK_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]

def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise StoryValidationError("Groq response did not contain a JSON object")
    return json.loads(text[start:end + 1])

def _call_groq(messages: list[dict[str, str]], *, model: str, temperature: float, max_tokens: int, endpoint: str) -> str:
    api_key = os.environ.get("GROQ_API_KEY", "")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set. Add it as a GitHub Secret or local environment variable.")
    import requests
    payload = {"model": model, "messages": messages, "temperature": temperature,
               "max_tokens": max_tokens, "response_format": {"type": "json_object"}}
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    response = requests.post(endpoint, headers=headers, json=payload, timeout=120)
    if response.status_code == 400 and "response_format" in response.text:
        payload.pop("response_format", None)
        response = requests.post(endpoint, headers=headers, json=payload, timeout=120)
    if response.status_code == 404 and "model_not_found" in response.text:
        for fallback in FALLBACK_MODELS:
            if fallback == model:
                continue
            payload["model"] = fallback
            response = requests.post(endpoint, headers=headers, json=payload, timeout=120)
            if response.status_code < 400:
                break
    if response.status_code >= 400:
        raise RuntimeError(f"Groq API request failed with HTTP {response.status_code}: {response.text[:500]}")
    return str(response.json()["choices"][0]["message"]["content"])

def _cast_rule(pool: list[str]) -> str:
    humans = [c for c in pool if c in series_cast.HUMAN_IDS]
    if len(humans) <= 1:
        who = humans[0] if humans else pool[0]
        return (f"Only one character has a 3D model: {who}. Write a solo story: {who} is the hero, talks to "
                "the viewer and thinks out loud, and solves the problem alone. Use NO other characters:\n")
    most = min(4, len(pool))
    return (f"Only these characters have 3D models. YOU choose the best 2-{most} of them for this story "
            "(the ones whose personalities make the funniest or warmest episode) and use NO others; keep their "
            "personalities consistent:\n")


def _asset_rules(assets: dict) -> str:
    def notes(ids, d):
        return "; ".join(f"{i} ({d[i]})" if d.get(i) and d[i] != i else i for i in ids)
    if assets["own_backgrounds"]:
        env = ("Environments (the channel's own 3D sets; give every scene exactly one of these ids): "
               + notes(assets["environments"], assets["environment_notes"]) + ". ")
        if len(assets["environments"]) > 1:
            env += ("Stories may move between places (for example outside on the street, then into a room "
                    "inside the house, then back out): start a new scene with the new environment. Use at most 3 "
                    "places and at most 3 changes of place. At each change the characters automatically walk out, "
                    "the picture fades and they walk in at the new place, which takes about 3 seconds on each "
                    "side, so give every scene at least 9 seconds and no new walk in its first 3 seconds. ")
    else:
        env = f"Environments: {', '.join(assets['environments'])}. "
    obj = ("pick_up (object one of: " + notes(assets["objects"], assets["object_notes"]) + ")")
    props = ""
    if assets["props"]:
        props = ("Set dressing: each scene may list up to 4 of the channel's own 3D props in its props array "
                 "(ids only): " + notes(assets["props"], assets["prop_notes"]) + ". Build the story around them. ")
    if assets.get("vehicles"):
        props += ("Vehicles (these props can drive): " + ", ".join(assets["vehicles"]) + ". To make one move, give a "
                  "shot \"vehicle\": {\"id\": <vehicle id>, \"move\": \"arrive\" | \"leave\" | \"pass\"} (arrive: drives in "
                  "and parks behind the characters; leave: drives away; pass: drives past). A vehicle is parked from the "
                  "start unless its first move is arrive; a parked one can only leave, one that is away can arrive or "
                  "pass. Characters never ride in it; they react to it, wave at it or walk up to it. ")
    return env, obj, props


def _messages(genre: str, duration_seconds: int, catalog: dict, avoid_titles: list[str],
              rl_guidance: str | None, correction: str = "", pool: list[str] | None = None,
              assets: dict | None = None) -> list[dict[str, str]]:
    pool = sorted(pool or series_cast.ALL_IDS)
    assets = assets or library.story_assets()
    env_rule, obj_rule, prop_rule = _asset_rules(assets)
    if assets.get("own_backgrounds"):
        # Only the channel's own sets exist: never suggest other places (park, beach, forest...).
        settings_rule = ("The story happens ONLY in the environments listed next; no other place exists "
                         f"(environment must be exactly one of: {', '.join(assets['environments'])}). ")
        style_rule = "Scene style: warm storybook 3D, rich saturated colours and clear cinematic depth. "
    else:
        settings_rule = f"Settings: {series_cast.SERIES['settings']} "
        style_rule = ("Scene style reference (original scenes only, never copy reference characters): warm storybook 3D; "
                      "cozy wooden cottage interiors with bookshelves, fireplace, armchair, rugs and lived-in props; sunlit "
                      "forest/garden exteriors with lush trees, fences, flowers and dirt paths; rich saturated colours and "
                      "clear cinematic depth. ")
    system = (
        f"You write episodes of the original family 3D cartoon series '{series_cast.SERIES['title']}' as strict JSON only. "
        f"Audience: {series_cast.SERIES['audience']}. Write in natural American English (US spelling) that children in "
        "the US, Canada, the UK and Australia all understand. "
        f"Tone: {series_cast.SERIES['tone']} "
        "Every episode is a NEW story with the SAME recurring characters. "
        f"{_cast_rule(pool)}"
        f"{series_cast.prompt_summary(pool)}\n"
        "Schema: {title, genre, duration_seconds, characters:[{id}], "
        "scenes:[{id, environment, props:[], shots:[{id,type,start,end,actions:[{character,action,from,to,object}],vehicle?}], "
        "dialogue:[{speaker,text,emotion,start}]}]}. List in characters only the ones you cast; ids must be exactly the ids above; the dog never speaks "
        "and only does walk/idle/look. "
        f"{settings_rule}{env_rule}{prop_rule}"
        f"{style_rule}"
        "Shot types: wide_establishing, tracking_side, medium_two_shot, closeup_reaction, over_shoulder, wide_finale, low_angle, object_closeup, reaction. "
        f"Actions: walk (with from/to [x,y], x between -6 and 3, y between -1 and 1.5), idle, talk, point, {obj_rule}, unlock (object treasure_chest), wave, look. "
        "Shots must be contiguous and cover 0 to duration_seconds. First dialogue line starts within 3 seconds and hooks the viewer with a question or surprise. "
        "Physical realism: people walk about 1 metre per second, so give each walk at least 1 second per metre of distance; never send two characters to the same spot (keep them at least 1 metre apart); one main action per character per shot. "
        "Include one pick_up for a satisfying payoff (unlock only when the story uses the treasure chest). End with a warm, funny or clever resolution. "
        "Dialogue must be short, natural and advance the story; emotions: happy, surprised, curious, excited, sad, angry, neutral."
    )
    user = (f"Genre: {genre}. Duration: {duration_seconds} seconds. Available 3D assets: {catalog_summary(catalog)}. "
            f"Avoid these titles: {avoid_titles}. {rl_guidance or ''} {correction}").strip()
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]

def generate_story(*, genre: str, duration_seconds: int, catalog: dict, settings: dict,
                   avoid_titles: list[str] | None = None, rl_guidance: str | None = None,
                   pool: list[str] | None = None, assets: dict | None = None) -> dict:
    """Write a story that casts only characters from `pool` (default: the whole cast) and uses the
    backgrounds / props in `assets` (default: library.story_assets())."""
    assets = assets or library.story_assets()
    groq = (settings or {}).get("groq", {})
    model = os.environ.get("GROQ_MODEL") or groq.get("model") or DEFAULT_MODEL
    endpoint = groq.get("endpoint") or DEFAULT_ENDPOINT
    correction = ""
    last_error: Exception | None = None
    for _ in range(3):
        text = _call_groq(_messages(genre, duration_seconds, catalog, avoid_titles or [], rl_guidance, correction, pool, assets),
                          model=model, temperature=float(groq.get("temperature", 0.85)),
                          max_tokens=int(groq.get("max_tokens", 7000)), endpoint=endpoint)
        try:
            story = repair_story(_extract_json(text), genre=genre, duration_seconds=duration_seconds, allowed=pool, assets=assets)
            story = validate_story(story, allowed=pool, assets=assets)
            story["duration_seconds"] = duration_seconds
            return story
        except Exception as exc:
            last_error = exc
            correction = f"Your previous JSON was invalid: {exc}. Fix it and return only valid JSON matching the schema."
    raise StoryValidationError(f"Groq story failed validation 3 times: {last_error}")

def load_story_file(path: Path | str) -> dict:
    return validate_story(json.loads(Path(path).read_text(encoding="utf-8")))
