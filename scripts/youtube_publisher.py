#!/usr/bin/env python3
"""Publish finished cartoons to YouTube with the Data API v3.

Credentials come only from environment variables (GitHub Secrets in CI):
``YOUTUBE_TOKEN_JSON`` or ``YOUTUBE_CLIENT_ID`` / ``YOUTUBE_CLIENT_SECRET`` /
``YOUTUBE_REFRESH_TOKEN``. ``YOUTUBE_CLIENT_SECRET_JSON`` is also accepted for
the client id/secret. Secret values are never logged.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Mapping

import requests

TOKEN_URI = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
DEFAULT_CHUNK_SIZE = 8 * 1024 * 1024
VALID_PRIVACY = {"private", "unlisted", "public"}


class YouTubePublishError(RuntimeError):
    pass


def _parse_json_env(name: str, env: Mapping[str, str]) -> dict[str, Any]:
    raw = env.get(name)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise YouTubePublishError(f"{name} is not valid JSON") from exc
    if not isinstance(data, dict):
        raise YouTubePublishError(f"{name} must contain a JSON object")
    return data


def _client_secret_parts(data: Mapping[str, Any]) -> Mapping[str, Any]:
    for key in ("installed", "web"):
        nested = data.get(key)
        if isinstance(nested, dict):
            return nested
    return data


def load_credentials(env: Mapping[str, str] | None = None) -> dict[str, str]:
    env = os.environ if env is None else env
    token = _parse_json_env("YOUTUBE_TOKEN_JSON", env)
    client = _client_secret_parts(_parse_json_env("YOUTUBE_CLIENT_SECRET_JSON", env))

    credentials = {
        "refresh_token": str(token.get("refresh_token") or env.get("YOUTUBE_REFRESH_TOKEN") or ""),
        "client_id": str(token.get("client_id") or client.get("client_id") or env.get("YOUTUBE_CLIENT_ID") or ""),
        "client_secret": str(token.get("client_secret") or client.get("client_secret") or env.get("YOUTUBE_CLIENT_SECRET") or ""),
        "token_uri": str(token.get("token_uri") or client.get("token_uri") or TOKEN_URI),
    }
    if not all(credentials[key] for key in ("refresh_token", "client_id", "client_secret")):
        raise YouTubePublishError(
            "Missing YouTube credentials. Set YOUTUBE_TOKEN_JSON, or set "
            "YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN."
        )
    return credentials


def _error_message(prefix: str, response: Any) -> str:
    message = ""
    try:
        data = response.json()
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict):
            message = str(error.get("message") or error.get("status") or "")
        elif error:
            message = str(data.get("error_description") or error)
    except Exception:
        message = str(getattr(response, "text", "") or "")[:200]
    return f"{prefix} (HTTP {response.status_code}): {message}".strip()[:500]


def refresh_access_token(credentials: Mapping[str, str], session: Any | None = None) -> str:
    session = session or requests.Session()
    response = session.post(
        credentials.get("token_uri") or TOKEN_URI,
        data={
            "client_id": credentials["client_id"],
            "client_secret": credentials["client_secret"],
            "refresh_token": credentials["refresh_token"],
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if response.status_code != 200:
        raise YouTubePublishError(_error_message("YouTube token refresh failed", response))
    access_token = response.json().get("access_token")
    if not access_token:
        raise YouTubePublishError("YouTube token refresh did not return an access token")
    return str(access_token)


def _clean_text(value: Any, max_len: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:max_len].rstrip()


def _build_tags(plan: Mapping[str, Any], settings: Mapping[str, Any]) -> list[str]:
    youtube = settings.get("youtube") or {}
    candidates: list[str] = []
    candidates.extend(str(tag) for tag in youtube.get("tags", []) if tag)
    if plan.get("genre"):
        candidates.append(str(plan["genre"]))
    characters = plan.get("characters") or {}
    if isinstance(characters, dict):
        for character in characters.values():
            if isinstance(character, dict) and character.get("name"):
                candidates.append(str(character["name"]))
    candidates.extend(["cartoon", "animation", "animated story"])

    tags: list[str] = []
    seen: set[str] = set()
    total = 0
    for raw in candidates:
        tag = _clean_text(raw, 100)
        key = tag.lower()
        if not tag or key in seen:
            continue
        if total + len(tag) + 1 > 450:
            break
        tags.append(tag)
        seen.add(key)
        total += len(tag) + 1
    return tags


def build_youtube_metadata(
    plan: Mapping[str, Any],
    settings: Mapping[str, Any],
    privacy_override: str | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    env = os.environ if env is None else env
    youtube = settings.get("youtube") or {}
    privacy = str(privacy_override or env.get("YOUTUBE_PRIVACY_STATUS") or youtube.get("privacy_status") or "private").lower()
    if privacy not in VALID_PRIVACY:
        raise YouTubePublishError("YouTube privacy status must be private, unlisted or public")

    duration = float(plan.get("duration_seconds") or 0)
    title = _clean_text(plan.get("title") or "Animated Cartoon", 100)
    if youtube.get("add_shorts_hashtag", True) and 0 < duration <= 180 and "#shorts" not in title.lower():
        suffix = " #Shorts"
        title = title + suffix if len(title) + len(suffix) <= 100 else title[: 100 - len(suffix)].rstrip() + suffix

    description_lines: list[str] = []
    logline = _clean_text(plan.get("logline"), 1000)
    if logline:
        description_lines.append(logline)
    description_lines.append("An original 3D animated cartoon story created with the Cartoon Animation Automation pipeline.")
    genre = _clean_text(plan.get("genre"), 50)
    if genre:
        description_lines.append(f"Genre: {genre.title()}")
    hashtags = ["#cartoon", "#animation"]
    if 0 < duration <= 180:
        hashtags.append("#shorts")
    description_lines.append(" ".join(hashtags))
    footer = _clean_text(youtube.get("description_footer"), 1000)
    if footer:
        description_lines.append(footer)

    return {
        "snippet": {
            "title": title,
            "description": "\n\n".join(description_lines)[:5000],
            "tags": _build_tags(plan, settings),
            "categoryId": str(env.get("YOUTUBE_CATEGORY_ID") or youtube.get("category_id") or "1"),
            "defaultLanguage": str(youtube.get("default_language") or "en"),
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": bool(youtube.get("made_for_kids", False)),
            "embeddable": True,
        },
    }


def _next_offset(range_header: str | None, fallback: int) -> int:
    if range_header:
        match = re.search(r"bytes=0-(\d+)", range_header)
        if match:
            return int(match.group(1)) + 1
    return fallback


def upload_video_resumable(
    video_path: str | Path,
    metadata: Mapping[str, Any],
    access_token: str,
    session: Any | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    sleep: Any = time.sleep,
) -> dict[str, Any]:
    path = Path(video_path)
    if not path.is_file() or path.stat().st_size <= 0:
        raise YouTubePublishError(f"Video file does not exist or is empty: {path}")

    session = session or requests.Session()
    size = path.stat().st_size
    response = session.post(
        UPLOAD_URL,
        params={"uploadType": "resumable", "part": "snippet,status"},
        json=dict(metadata),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": "video/mp4",
        },
        timeout=60,
    )
    if response.status_code not in (200, 201):
        raise YouTubePublishError(_error_message("YouTube upload session creation failed", response))
    location = response.headers.get("Location") or response.headers.get("location")
    if not location:
        raise YouTubePublishError("YouTube upload session did not return a Location header")

    offset = 0
    attempts = 0
    with path.open("rb") as handle:
        while offset < size:
            handle.seek(offset)
            chunk = handle.read(min(chunk_size, size - offset))
            if not chunk:
                break
            end = offset + len(chunk) - 1
            response = session.put(
                location,
                data=chunk,
                headers={
                    "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {offset}-{end}/{size}",
                    "Content-Type": "video/mp4",
                },
                timeout=120,
            )
            if response.status_code in (200, 201):
                data = response.json()
                if not data.get("id"):
                    raise YouTubePublishError("YouTube upload completed without a video id")
                return data
            if response.status_code == 308:
                offset = _next_offset(response.headers.get("Range") or response.headers.get("range"), offset + len(chunk))
                attempts = 0
                continue
            if response.status_code >= 500 and attempts < 3:
                attempts += 1
                sleep(min(2**attempts, 8))
                continue
            raise YouTubePublishError(_error_message("YouTube upload failed", response))
    raise YouTubePublishError("YouTube upload did not complete")


def set_thumbnail(video_id: str, thumbnail_path: str | Path, access_token: str, session: Any | None = None) -> dict[str, Any]:
    """Best-effort custom thumbnail; failures never fail the upload."""
    try:
        http = session or _requests()
        with open(thumbnail_path, "rb") as fh:
            response = http.post(
                "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
                params={"videoId": video_id, "uploadType": "media"},
                headers={"Authorization": f"Bearer {access_token}", "Content-Type": "image/jpeg"},
                data=fh.read(), timeout=120)
        if int(getattr(response, "status_code", 0)) >= 400:
            return {"status": "failed", "error": _error_message("Thumbnail set failed", response)}
        return {"status": "set"}
    except Exception as exc:  # noqa: BLE001 - thumbnail is optional
        return {"status": "failed", "error": str(exc)}

def publish_video(
    video_path: str | Path,
    plan: Mapping[str, Any],
    settings: Mapping[str, Any],
    privacy_override: str | None = None,
    session: Any | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    env = os.environ if env is None else env
    credentials = load_credentials(env)
    metadata = build_youtube_metadata(plan, settings, privacy_override=privacy_override, env=env)
    access_token = refresh_access_token(credentials, session=session)
    uploaded = upload_video_resumable(video_path, metadata, access_token, session=session)
    video_id = str(uploaded["id"])
    thumb = Path(video_path).with_name("thumbnail.jpg")
    thumbnail = set_thumbnail(video_id, thumb, access_token, session=session) if video_id and thumb.exists() else {"status": "skipped"}
    return {
        "status": "uploaded",
        "video_id": video_id,
        "url": f"https://youtu.be/{video_id}",
        "privacy_status": metadata["status"]["privacyStatus"],
        "title": metadata["snippet"]["title"],
        "thumbnail": thumbnail,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish a finished cartoon MP4 to YouTube")
    parser.add_argument("--video", required=True)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--settings", default="config/settings.json")
    parser.add_argument("--privacy", choices=sorted(VALID_PRIVACY), default="")
    args = parser.parse_args()

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    settings = json.loads(Path(args.settings).read_text(encoding="utf-8"))
    try:
        result = publish_video(args.video, plan=plan, settings=settings, privacy_override=args.privacy or None)
    except YouTubePublishError as exc:
        print(f"YouTube publishing failed: {exc}")
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
