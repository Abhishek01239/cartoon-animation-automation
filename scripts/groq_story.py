#!/usr/bin/env python3
"""Generate original 3D cartoon stories with the Groq API (key from GROQ_API_KEY)."""
from __future__ import annotations
import json, os, re
from pathlib import Path
from typing import Any

from asset_manager import PROJECT_ROOT, catalog_summary
from scene_planner import HUMAN_IDS, StoryValidationError, validate_story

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

def _messages(genre: str, duration_seconds: int, catalog: dict, avoid_titles: list[str],
              rl_guidance: str | None, correction: str = "") -> list[dict[str, str]]:
    system = (
        "You write original family-friendly 3D cartoon stories as strict JSON only. "
        "Schema: {title, genre, duration_seconds, characters:[{id,name,personality,spec:{age_group,height,girl,skin:[r,g,b],hair:[r,g,b],hair_style,top:[r,g,b],bottom:[r,g,b],shoes:[r,g,b],accessories:[],voice}}], "
        "scenes:[{id, environment, props:[], shots:[{id,type,start,end,actions:[{character,action,from,to,object}]}], "
        "dialogue:[{speaker,text,emotion,start}]}]}. "
        "Invent 2-4 BRAND-NEW human characters for every story with new names and a detailed spec each: age_group (child/teen/adult/elder), height 1.2-2.1, girl true/false, skin/hair/top/bottom/shoes as [r,g,b] 0-1 colours, hair_style one of spiky/curly/long/bun/bald/slick/short, accessories from glasses/mustache/headband/flower/hoodie/vest/cardigan/coat/cane/skirt/collar, voice one of boy/girl/elder/villain/narrator. Character ids are lowercase slugs of their names. You may also include dog (loyal dog, actions walk/idle/look only, never speaks). Make every character visually distinct. "
        "Environments: sunny_park, schoolyard, beach, kitchen, living_room, forest. "
        "Scene style reference (original scenes only, never copy reference characters): warm storybook 3D; cozy wooden cottage interiors with bookshelves, fireplace, armchair, rugs and lived-in props; sunlit forest/garden exteriors with lush trees, fences, flowers and dirt paths; rich saturated colours and clear cinematic depth. "
        "Shot types: wide_establishing, tracking_side, medium_two_shot, closeup_reaction, over_shoulder, wide_finale, low_angle, object_closeup, reaction. "
        "Actions: walk (with from/to [x,y], x between -6 and 3, y between -1 and 1.5), idle, talk, point, pick_up (object one of golden_key, gift, ball, trophy), unlock (object treasure_chest), wave, look. "
        "Shots must be contiguous and cover 0 to duration_seconds. First dialogue line starts within 6 seconds (strong hook). "
        "Include one pick_up for a satisfying payoff (unlock only when the story uses the treasure chest). Dialogue must be natural and advance the story; emotions: happy, surprised, curious, excited, sad, angry, neutral."
    )
    user = (f"Genre: {genre}. Duration: {duration_seconds} seconds. Available 3D assets: {catalog_summary(catalog)}. "
            f"Avoid these titles: {avoid_titles}. {rl_guidance or ''} {correction}").strip()
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]

def _require_new_characters(story: dict) -> None:
    for character in story.get("characters", []):
        cid = str(character.get("id") or "")
        if cid != "dog" and (cid in HUMAN_IDS or not character.get("spec")):
            raise StoryValidationError(
                "Every human character must be brand-new with a detailed spec; "
                "do not reuse existing cast names."
            )

def generate_story(*, genre: str, duration_seconds: int, catalog: dict, settings: dict,
                   avoid_titles: list[str] | None = None, rl_guidance: str | None = None) -> dict:
    groq = (settings or {}).get("groq", {})
    model = os.environ.get("GROQ_MODEL") or groq.get("model") or DEFAULT_MODEL
    endpoint = groq.get("endpoint") or DEFAULT_ENDPOINT
    correction = ""
    last_error: Exception | None = None
    for _ in range(2):
        text = _call_groq(_messages(genre, duration_seconds, catalog, avoid_titles or [], rl_guidance, correction),
                          model=model, temperature=float(groq.get("temperature", 0.85)),
                          max_tokens=int(groq.get("max_tokens", 7000)), endpoint=endpoint)
        try:
            story = validate_story(_extract_json(text))
            _require_new_characters(story)
            story["duration_seconds"] = duration_seconds
            return story
        except Exception as exc:
            last_error = exc
            correction = f"Your previous JSON was invalid: {exc}. Fix it and return only valid JSON matching the schema."
    raise StoryValidationError(f"Groq story failed validation twice: {last_error}")

def load_story_file(path: Path | str) -> dict:
    return validate_story(json.loads(Path(path).read_text(encoding="utf-8")))
