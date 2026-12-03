#!/usr/bin/env python3
"""Reinforcement-learning style feedback from YouTube Analytics.

This is a lightweight contextual bandit over story/production attributes. It
does not retrain Groq or Blender. Each uploaded cartoon is recorded with the
attributes that produced it; later, YouTube Analytics metrics are converted to
a reward and attribute scores are updated. Future story prompts receive the
learned preferences, with a small exploration rate so the system keeps trying
fresh variations instead of copying one past video forever.
"""

from __future__ import annotations

import json
import math
import os
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

import requests

from asset_manager import PROJECT_ROOT
from youtube_publisher import load_credentials, refresh_access_token

ANALYTICS_ENDPOINT = "https://youtubeanalytics.googleapis.com/v2/reports"
METRICS = [
    "views",
    "estimatedMinutesWatched",
    "averageViewDuration",
    "averageViewPercentage",
    "likes",
    "comments",
    "shares",
    "subscribersGained",
]
GENRES = ["comedy", "adventure", "mystery", "horror", "fantasy", "emotional", "educational"]


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def rl_settings(settings: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = dict((settings or {}).get("rl") or {})
    return {
        "enabled": bool(raw.get("enabled", True)),
        "history_path": str(raw.get("history_path") or "data/rl_history.json"),
        "state_path": str(raw.get("state_path") or "data/rl_state.json"),
        "min_age_hours": float(raw.get("min_age_hours", 72)),
        "exploration_rate": float(raw.get("exploration_rate", 0.2)),
        "exploration_weight": float(raw.get("exploration_weight", 0.35)),
    }


def _path(raw: str | Path) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def load_history(settings: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    cfg = rl_settings(settings)
    data = _load_json(_path(cfg["history_path"]), [])
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def save_history(history: list[dict[str, Any]], settings: Mapping[str, Any] | None = None) -> None:
    cfg = rl_settings(settings)
    _write_json(_path(cfg["history_path"]), history)


def default_state() -> dict[str, Any]:
    return {"version": 1, "updated_at": None, "total_scored": 0, "attributes": {}, "scored_video_ids": []}


def load_state(settings: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cfg = rl_settings(settings)
    data = _load_json(_path(cfg["state_path"]), default_state())
    if not isinstance(data, dict):
        return default_state()
    data.setdefault("version", 1)
    data.setdefault("total_scored", 0)
    data.setdefault("attributes", {})
    data.setdefault("scored_video_ids", [])
    return data


def save_state(state: Mapping[str, Any], settings: Mapping[str, Any] | None = None) -> None:
    cfg = rl_settings(settings)
    _write_json(_path(cfg["state_path"]), dict(state))


def _duration_bucket(seconds: float) -> str:
    if seconds <= 60:
        return "short_1m"
    if seconds <= 180:
        return "medium_3m"
    if seconds <= 300:
        return "long_5m"
    return "episode_10m"


def _scene_count_bucket(count: int) -> str:
    if count <= 4:
        return "few_scenes"
    if count <= 8:
        return "medium_scenes"
    return "many_scenes"


def _add(attrs: dict[str, list[str]], dimension: str, value: Any) -> None:
    if value is None:
        return
    text = str(value).strip().lower()
    if not text:
        return
    values = attrs.setdefault(dimension, [])
    if text not in values:
        values.append(text)


def extract_attributes(plan: Mapping[str, Any]) -> dict[str, list[str]]:
    attrs: dict[str, list[str]] = {}
    _add(attrs, "genre", plan.get("genre"))
    duration = float(plan.get("duration_seconds") or 0)
    _add(attrs, "duration_bucket", _duration_bucket(duration))
    scenes = [scene for scene in plan.get("scenes", []) if isinstance(scene, Mapping)]
    _add(attrs, "scene_count_bucket", _scene_count_bucket(len(scenes)))

    characters = plan.get("characters") or {}
    if isinstance(characters, Mapping):
        for char_id, char in characters.items():
            _add(attrs, "character", char_id)
            if isinstance(char, Mapping):
                _add(attrs, "character_category", char.get("category"))
                _add(attrs, "voice_profile", char.get("voice_profile"))

    for index, scene in enumerate(scenes):
        background = scene.get("background") or {}
        if isinstance(background, Mapping):
            _add(attrs, "background_category", background.get("category"))
            _add(attrs, "background", background.get("name") or background.get("id"))
            if index == 0:
                _add(attrs, "first_background_category", background.get("category"))
        camera = scene.get("camera") or {}
        if isinstance(camera, Mapping):
            _add(attrs, "camera", camera.get("movement"))
        for char in scene.get("characters", []) or []:
            if not isinstance(char, Mapping):
                continue
            _add(attrs, "action", char.get("action"))
            _add(attrs, "expression", char.get("expression"))
            if index == 0:
                _add(attrs, "first_action", char.get("action"))
                _add(attrs, "first_expression", char.get("expression"))
        for effect in scene.get("effects", []) or []:
            if isinstance(effect, Mapping):
                _add(attrs, "effect", effect.get("type") or effect.get("name") or effect.get("id"))
            else:
                _add(attrs, "effect", effect)
        for sfx in scene.get("sfx", []) or []:
            if isinstance(sfx, Mapping):
                _add(attrs, "sfx_type", sfx.get("type"))
        music = scene.get("music") or {}
        if isinstance(music, Mapping):
            _add(attrs, "music_mood", music.get("mood"))
    return attrs


def record_upload(plan: Mapping[str, Any], youtube_result: Mapping[str, Any], settings: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    video_id = str(youtube_result.get("video_id") or "").strip()
    if not video_id:
        return None
    history = load_history(settings)
    if any(str(item.get("video_id")) == video_id for item in history):
        return None
    record = {
        "video_id": video_id,
        "url": youtube_result.get("url"),
        "title": youtube_result.get("title") or plan.get("title"),
        "privacy_status": youtube_result.get("privacy_status"),
        "published_at": _iso(_now()),
        "attributes": extract_attributes(plan),
        "scored": False,
        "metrics": None,
        "reward": None,
    }
    history.append(record)
    save_history(history, settings)
    return record


def compute_reward(metrics: Mapping[str, Any]) -> float:
    def num(name: str) -> float:
        try:
            return float(metrics.get(name) or 0)
        except (TypeError, ValueError):
            return 0.0

    views = max(num("views"), 0.0)
    avg_pct = num("averageViewPercentage")
    if avg_pct <= 0 and num("averageViewDuration") > 0:
        # averageViewDuration alone is not comparable across durations; treat a
        # present value as weak retention evidence rather than inventing %.
        retention = 0.35
    else:
        retention = min(max(avg_pct / 100.0, 0.0), 1.0)
    views_score = min(math.log10(views + 1.0) / 4.0, 1.0) if views > 0 else 0.0
    like_rate = (num("likes") / views) if views > 0 else 0.0
    comment_rate = (num("comments") / views) if views > 0 else 0.0
    share_rate = (num("shares") / views) if views > 0 else 0.0
    subs_score = min(max(num("subscribersGained"), 0.0) / 10.0, 1.0)
    reward = (
        0.55 * retention
        + 0.20 * views_score
        + 0.10 * min(like_rate * 10.0, 1.0)
        + 0.05 * min(comment_rate * 50.0, 1.0)
        + 0.05 * min(share_rate * 50.0, 1.0)
        + 0.05 * subs_score
    )
    return round(min(max(reward, 0.0), 1.0), 6)


def fetch_video_analytics(
    video_ids: list[str],
    *,
    access_token: str,
    session: Any | None = None,
    start_date: str,
    end_date: str,
) -> dict[str, dict[str, Any]]:
    if not video_ids:
        return {}
    session = session or requests.Session()
    response = session.get(
        ANALYTICS_ENDPOINT,
        params={
            "ids": "channel==MINE",
            "startDate": start_date,
            "endDate": end_date,
            "metrics": ",".join(METRICS),
            "dimensions": "video",
            "filters": "video==" + ",".join(video_ids),
            "sort": "-views",
        },
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=60,
    )
    if response.status_code != 200:
        try:
            error = response.json().get("error", {})
            message = error.get("message") or error.get("status") or response.text[:300]
        except Exception:
            message = response.text[:300]
        raise RuntimeError(f"YouTube Analytics request failed (HTTP {response.status_code}): {message}")
    data = response.json()
    headers = [str(item.get("name")) for item in data.get("columnHeaders", [])]
    result: dict[str, dict[str, Any]] = {}
    for row in data.get("rows", []) or []:
        item = {headers[index]: row[index] for index in range(min(len(headers), len(row)))}
        video_id = str(item.pop("video", "")).strip()
        if video_id:
            result[video_id] = item
    return result


def _attribute_score(entry: Mapping[str, Any], total_scored: int, exploration_weight: float) -> float:
    count = int(entry.get("count") or 0)
    reward_sum = float(entry.get("reward_sum") or 0.0)
    average = reward_sum / count if count else 0.0
    bonus = exploration_weight * math.sqrt((2.0 * math.log(total_scored + 2.0)) / (count + 1.0))
    return average + bonus


def ranked_attributes(state: Mapping[str, Any], dimension: str, *, exploration_weight: float = 0.35) -> list[dict[str, Any]]:
    total = int(state.get("total_scored") or 0)
    entries = ((state.get("attributes") or {}).get(dimension) or {})
    ranked = []
    for value, entry in entries.items():
        if not isinstance(entry, Mapping):
            continue
        count = int(entry.get("count") or 0)
        average = float(entry.get("reward_sum") or 0.0) / count if count else 0.0
        ranked.append(
            {
                "value": value,
                "count": count,
                "average_reward": round(average, 4),
                "score": round(_attribute_score(entry, total, exploration_weight), 4),
            }
        )
    return sorted(ranked, key=lambda item: (item["score"], item["average_reward"], item["count"]), reverse=True)


def update_state_from_history(
    history: list[dict[str, Any]],
    state: dict[str, Any],
    *,
    now: datetime | None = None,
    min_age_hours: float = 72,
    analytics_by_video: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    now = now or _now()
    analytics_by_video = analytics_by_video or {}
    scored_ids = {str(item) for item in state.get("scored_video_ids", [])}
    attributes = state.setdefault("attributes", {})
    newly_scored = 0
    for record in history:
        video_id = str(record.get("video_id") or "")
        if not video_id or video_id in scored_ids or record.get("scored"):
            continue
        published = _parse_dt(record.get("published_at"))
        if published and (now - published) < timedelta(hours=min_age_hours):
            continue
        metrics = analytics_by_video.get(video_id)
        if metrics is None:
            continue
        reward = compute_reward(metrics)
        record["metrics"] = dict(metrics)
        record["reward"] = reward
        record["scored"] = True
        record["scored_at"] = _iso(now)
        scored_ids.add(video_id)
        newly_scored += 1
        for dimension, values in (record.get("attributes") or {}).items():
            dim_state = attributes.setdefault(str(dimension), {})
            for value in values or []:
                entry = dim_state.setdefault(str(value), {"count": 0, "reward_sum": 0.0, "last_reward": None})
                entry["count"] = int(entry.get("count") or 0) + 1
                entry["reward_sum"] = float(entry.get("reward_sum") or 0.0) + reward
                entry["last_reward"] = reward
    state["scored_video_ids"] = sorted(scored_ids)
    state["total_scored"] = len(scored_ids)
    state["updated_at"] = _iso(now)
    state["last_newly_scored"] = newly_scored
    return state


def refresh_from_analytics(
    settings: Mapping[str, Any] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    session: Any | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    cfg = rl_settings(settings)
    if not cfg["enabled"]:
        return {"status": "disabled", "newly_scored": 0}
    history = load_history(settings)
    state = load_state(settings)
    now = now or _now()
    pending: list[dict[str, Any]] = []
    scored_ids = {str(item) for item in state.get("scored_video_ids", [])}
    for record in history:
        video_id = str(record.get("video_id") or "")
        if not video_id or record.get("scored") or video_id in scored_ids:
            continue
        published = _parse_dt(record.get("published_at"))
        if published and (now - published) < timedelta(hours=cfg["min_age_hours"]):
            continue
        pending.append(record)
    if not pending:
        return {"status": "no_pending", "newly_scored": 0, "total_scored": state.get("total_scored", 0)}
    try:
        credentials = load_credentials(env or os.environ)
        access_token = refresh_access_token(credentials, session=session)
    except Exception as exc:
        return {"status": "skipped_no_credentials", "newly_scored": 0, "error": str(exc)}
    published_dates = [_parse_dt(item.get("published_at")) for item in pending]
    published_dates = [item for item in published_dates if item]
    start = min(published_dates).date().isoformat() if published_dates else (now - timedelta(days=365)).date().isoformat()
    analytics = fetch_video_analytics(
        [str(item["video_id"]) for item in pending],
        access_token=access_token,
        session=session,
        start_date=start,
        end_date=now.date().isoformat(),
    )
    state = update_state_from_history(
        history,
        state,
        now=now,
        min_age_hours=cfg["min_age_hours"],
        analytics_by_video=analytics,
    )
    save_history(history, settings)
    save_state(state, settings)
    return {
        "status": "updated",
        "newly_scored": int(state.get("last_newly_scored") or 0),
        "total_scored": int(state.get("total_scored") or 0),
        "pending_checked": len(pending),
    }


def choose_genre(state: Mapping[str, Any], settings: Mapping[str, Any] | None = None, *, rng: random.Random | None = None) -> str:
    cfg = rl_settings(settings)
    ranked = ranked_attributes(state, "genre", exploration_weight=cfg["exploration_weight"])
    if not ranked:
        return "adventure"
    rng = rng or random.Random()
    if rng.random() < cfg["exploration_rate"]:
        tried = {item["value"] for item in ranked}
        untried = [genre for genre in GENRES if genre not in tried]
        if untried:
            return rng.choice(untried)
        return rng.choice([item["value"] for item in ranked[-2:]])
    return str(ranked[0]["value"])


def build_guidance(state: Mapping[str, Any], settings: Mapping[str, Any] | None = None, *, requested_genre: str | None = None) -> str:
    cfg = rl_settings(settings)
    total = int(state.get("total_scored") or 0)
    if total <= 0:
        return (
            "Reinforcement-learning guidance: no scored YouTube Analytics history yet. "
            "Make a strong original story with a clear first-scene hook; this video will become training data."
        )
    lines = [
        f"Reinforcement-learning guidance from {total} scored cartoon upload(s):",
        "Make a new original story that uses the proven attributes below, but do not copy a previous plot or dialogue.",
        f"Exploit proven attributes about {round((1 - cfg['exploration_rate']) * 100)}% of the time and include one fresh variation for exploration.",
    ]
    dimensions = [
        ("genre", "Genres"),
        ("character_category", "Character categories"),
        ("character", "Characters"),
        ("action", "Actions"),
        ("first_action", "Opening actions"),
        ("expression", "Expressions"),
        ("background_category", "Backgrounds"),
        ("first_background_category", "Opening backgrounds"),
        ("camera", "Camera moves"),
        ("music_mood", "Music moods"),
        ("sfx_type", "Sound effects"),
        ("duration_bucket", "Durations"),
    ]
    for dimension, label in dimensions:
        ranked = ranked_attributes(state, dimension, exploration_weight=cfg["exploration_weight"])
        if not ranked:
            continue
        top = ", ".join(f"{item['value']} (avg {item['average_reward']}, n={item['count']})" for item in ranked[:3])
        lines.append(f"- {label}: prefer {top}.")
        weak = [item for item in ranked if item["count"] >= 2 and item["average_reward"] < 0.25]
        if weak:
            lines.append(f"  Avoid weak {label.lower()}: {', '.join(item['value'] for item in weak[:3])}.")
    if requested_genre and requested_genre != "auto":
        lines.append(f"The requested genre is {requested_genre}; keep that genre and apply the other proven attributes inside it.")
    return "\n".join(lines)


def guidance_and_genre(
    settings: Mapping[str, Any] | None,
    *,
    requested_genre: str,
    refresh: bool = True,
) -> tuple[str, str, dict[str, Any]]:
    refresh_result: dict[str, Any] = {"status": "not_refreshed"}
    if refresh:
        try:
            refresh_result = refresh_from_analytics(settings)
        except Exception as exc:  # Analytics must never block production.
            refresh_result = {"status": "refresh_failed", "error": str(exc)}
    state = load_state(settings)
    genre = choose_genre(state, settings) if requested_genre == "auto" else requested_genre
    guidance = build_guidance(state, settings, requested_genre=requested_genre)
    return guidance, genre, refresh_result
