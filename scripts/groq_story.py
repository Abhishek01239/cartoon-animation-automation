#!/usr/bin/env python3
"""Generate original structured cartoon stories with the Groq API.

The API key is read only from ``GROQ_API_KEY``.  This module never prints the
key and never falls back to invented API behaviour: without a key it fails
unless the caller explicitly loads a local story file for tests.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

import requests

from asset_manager import PROJECT_ROOT, catalog_summary
from scene_planner import GENRES, StoryValidationError, load_json, validate_story, write_json

DEFAULT_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "llama-3.3-70b-versatile"


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise StoryValidationError("Groq response did not contain a JSON object")
    return json.loads(text[start : end + 1])


def _call_groq(messages: list[dict[str, str]], *, model: str, temperature: float, max_tokens: int, endpoint: str) -> str:
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set. Add it as a GitHub Secret or local environment variable.")
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    response = requests.post(endpoint, headers=headers, json=payload, timeout=120)
    if response.status_code == 400 and "response_format" in response.text:
        payload.pop("response_format", None)
        response = requests.post(endpoint, headers=headers, json=payload, timeout=120)
    if response.status_code >= 400:
        raise RuntimeError(f"Groq API request failed with HTTP {response.status_code}: {response.text[:500]}")
    data = response.json()
    try:
        return str(data["choices"][0]["message"]["content"])
    except Exception as exc:
        raise RuntimeError(f"Unexpected Groq response shape: {str(data)[:500]}") from exc


def build_prompt(
    *,
    genre: str,
    duration_seconds: int,
    catalog: dict[str, Any],
    avoid_titles: list[str] | None = None,
    rl_guidance: str | None = None,
) -> list[dict[str, str]]:
    summary = catalog_summary(catalog)
    scene_count = max(3, min(18, round(duration_seconds / 18)))
    system = (
        "You are a professional children's cartoon screenwriter. Return only valid JSON. "
        "Create an original story; do not copy existing copyrighted characters, plots or dialogue. "
        "Keep character ids stable, dialogue natural and non-repetitive, and make the ending satisfying."
    )
    user = f"""
Create a {genre} 2D cartoon story for a vertical video lasting about {duration_seconds} seconds.
Use about {scene_count} scenes. Prefer characters, backgrounds, objects and effects from this available asset summary when they fit, but invent original names/descriptions if needed:
{json.dumps(summary, indent=2)}

Avoid these previous titles and near-duplicate plots:
{json.dumps(avoid_titles or [], indent=2)}

{rl_guidance or ""}

Return JSON with exactly this structure:
{{
  "title": "string",
  "genre": "{genre}",
  "logline": "string",
  "duration_seconds": {duration_seconds},
  "characters": [
    {{"id":"lowercase_id","name":"Name","category":"Boys|Girls|Villains|Monsters|Ghosts|Animals","description":"fixed visual description","voice_profile":"boy|girl|villain|ghost|monster|animal|elder|narrator","asset_tags":["boy","blue"]}}
  ],
  "scenes": [
    {{
      "id":"scene_001",
      "duration_seconds": 12,
      "background":{{"category":"Forests|Schools|Cities|Houses|Bedrooms|Fantasy","query":"short search phrase","tags":["forest"]}},
      "camera":{{"movement":"static|push_in|pan_left|pan_right|shake"}},
      "characters":[{{"character_id":"lowercase_id","action":"walking|running|jumping|talking|fighting|sitting|sleeping|floating|idle","expression":"neutral|happy|sad|angry|scared|surprised","position":{{"x":0.35,"y":0.08,"scale":1.0,"flip":false}}}}],
      "dialogue":[{{"speaker":"lowercase_id or narrator","text":"short natural line","emotion":"neutral|happy|sad|angry|scared|surprised"}}],
      "sfx":[{{"type":"footsteps|running_footsteps|door_creak|ghost_whoosh|boing|rain|punch|sparkle","query":"sound search phrase","at_seconds":0.5}}],
      "music":{{"mood":"curious","query":"gentle adventure music"}},
      "objects":[{{"asset_tags":["key"],"position":{{"x":0.5,"y":0.4,"scale":1.0}},"action":"sparkle"}}]
    }}
  ]
}}

Rules:
- Scene durations must sum close to {duration_seconds} seconds.
- Every scene needs at least one character and one background.
- Dialogue lines must be short enough for text-to-speech.
- Use a strong hook in scene 1, a clear problem, escalation, and a satisfying ending.
- Do not repeat the same joke, line or plot beat.
""".strip()
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def generate_story(
    *,
    genre: str,
    duration_seconds: int,
    catalog: dict[str, Any],
    settings: dict[str, Any] | None = None,
    avoid_titles: list[str] | None = None,
    rl_guidance: str | None = None,
) -> dict[str, Any]:
    genre = genre.strip().lower()
    if genre not in GENRES:
        raise ValueError(f"genre must be one of {sorted(GENRES)}")
    settings = settings or {}
    groq_settings = settings.get("groq") or {}
    model = os.environ.get(str(groq_settings.get("model_env") or "GROQ_MODEL"), "").strip() or str(groq_settings.get("default_model") or DEFAULT_MODEL)
    endpoint = str(groq_settings.get("endpoint") or DEFAULT_ENDPOINT)
    temperature = float(groq_settings.get("temperature") or 0.85)
    max_tokens = int(groq_settings.get("max_tokens") or 7000)
    messages = build_prompt(
        genre=genre,
        duration_seconds=duration_seconds,
        catalog=catalog,
        avoid_titles=avoid_titles,
        rl_guidance=rl_guidance,
    )
    content = _call_groq(messages, model=model, temperature=temperature, max_tokens=max_tokens, endpoint=endpoint)
    try:
        return validate_story(_extract_json(content))
    except Exception as first_error:
        repair_messages = messages + [
            {"role": "assistant", "content": content[:12000]},
            {
                "role": "user",
                "content": f"The JSON failed validation: {first_error}. Return a corrected complete JSON object only, keeping the same story idea but fixing every schema problem.",
            },
        ]
        repaired = _call_groq(repair_messages, model=model, temperature=0.4, max_tokens=max_tokens, endpoint=endpoint)
        return validate_story(_extract_json(repaired))


def load_story_file(path: Path | str) -> dict[str, Any]:
    return validate_story(load_json(path))


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a structured cartoon story with Groq")
    parser.add_argument("--genre", default="adventure")
    parser.add_argument("--duration-seconds", type=int, default=60)
    parser.add_argument("--catalog", default=str(PROJECT_ROOT / "temp" / "asset_catalog.json"))
    parser.add_argument("--settings", default=str(PROJECT_ROOT / "config" / "settings.json"))
    parser.add_argument("--story-file", help="Load a local story JSON instead of calling Groq (tests/manual stories)")
    parser.add_argument("--out", default=str(PROJECT_ROOT / "temp" / "story.json"))
    args = parser.parse_args()
    if args.story_file:
        story = load_story_file(args.story_file)
    else:
        story = generate_story(
            genre=args.genre,
            duration_seconds=args.duration_seconds,
            catalog=load_json(args.catalog),
            settings=load_json(args.settings),
        )
    write_json(story, args.out)
    print(json.dumps({"title": story["title"], "genre": story["genre"], "scenes": len(story["scenes"]), "out": args.out}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
