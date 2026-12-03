#!/usr/bin/env python3
"""Find verified open audio, download it, or generate local fallback audio.

Openverse results are used only when the returned licence identifier is CC0 or
public-domain mark (``pdm``) and a licence URL is present.  Every downloaded
file keeps its creator, source URL and licence metadata in the audio manifest.
If Openverse is unavailable or no verified result fits, the engine generates
simple project-owned WAV effects/music so the pipeline remains runnable without
using unverified recordings.
"""

from __future__ import annotations

import argparse
import array
import json
import math
import random
import subprocess
import wave
from pathlib import Path
from typing import Any

import requests

from asset_manager import PROJECT_ROOT, slugify
from scene_planner import load_json, write_json

OPENVERSE_AUDIO_ENDPOINT = "https://api.openverse.org/v1/audio/"
ALLOWED_LICENSES = {"cc0", "pdm"}
SAMPLE_RATE = 48000

SFX_QUERIES = {
    "footsteps": "footsteps grass",
    "running_footsteps": "running footsteps",
    "door_creak": "creaking door",
    "ghost_whoosh": "spooky whoosh",
    "boing": "cartoon boing",
    "rain": "rain ambience",
    "punch": "punch impact",
    "sparkle": "magic sparkle",
}

SFX_MAX_DURATIONS = {
    "footsteps": 2.0,
    "running_footsteps": 2.0,
    "door_creak": 3.0,
    "ghost_whoosh": 2.5,
    "boing": 1.5,
    "rain": 4.0,
    "punch": 1.0,
    "sparkle": 2.0,
}


def is_verified_openverse_result(result: dict[str, Any]) -> bool:
    license_id = str(result.get("license") or "").strip().lower()
    return license_id in ALLOWED_LICENSES and bool(result.get("license_url")) and bool(result.get("url") or result.get("download_url"))


def search_openverse(query: str, *, page_size: int = 10, timeout: int = 30) -> list[dict[str, Any]]:
    params = {
        "q": query,
        "license": "cc0,pdm",
        "page_size": page_size,
        "filter_dead": "false",
    }
    headers = {"User-Agent": "cartoon-animation-automation/1.0"}
    response = requests.get(OPENVERSE_AUDIO_ENDPOINT, params=params, headers=headers, timeout=timeout)
    response.raise_for_status()
    data = response.json()
    results = data.get("results") or []
    return [r for r in results if isinstance(r, dict) and is_verified_openverse_result(r)]


def _convert_to_wav(source: Path, out_path: Path, max_duration: float | None = None) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    command = ["ffmpeg", "-y", "-v", "error", "-i", str(source)]
    if max_duration:
        fade_start = max(0.0, max_duration - 0.25)
        command.extend(["-t", f"{max_duration:.3f}", "-af", f"afade=t=out:st={fade_start:.3f}:d=0.25"])
    command.extend(["-ac", "2", "-ar", str(SAMPLE_RATE), "-sample_fmt", "s16", str(out_path)])
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg audio conversion failed: {result.stderr[-1000:]}")
    return out_path


def download_openverse_result(result: dict[str, Any], out_path: Path, max_duration: float | None = None) -> dict[str, Any]:
    url = str(result.get("url") or result.get("download_url") or "")
    if not url:
        raise RuntimeError("Openverse result has no downloadable URL")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path = out_path.with_suffix(".download")
    with requests.get(url, headers={"User-Agent": "cartoon-animation-automation/1.0"}, timeout=60, stream=True) as response:
        response.raise_for_status()
        with raw_path.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 256):
                if chunk:
                    handle.write(chunk)
    try:
        _convert_to_wav(raw_path, out_path, max_duration=max_duration)
    finally:
        raw_path.unlink(missing_ok=True)
    return {
        "source": "openverse",
        "title": result.get("title"),
        "creator": result.get("creator"),
        "license": str(result.get("license") or "").lower(),
        "license_url": result.get("license_url"),
        "source_url": result.get("foreign_landing_url") or result.get("detail_url"),
        "download_url": url,
        "attribution": result.get("attribution"),
    }


def _write_wav(path: Path, samples: list[float], sample_rate: int = SAMPLE_RATE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    peak = max((abs(s) for s in samples), default=0.0)
    scale = 0.82 / peak if peak > 0.82 else 1.0
    pcm = array.array("h", [int(max(-1.0, min(1.0, s * scale)) * 32767) for s in samples])
    # Duplicate mono samples to stereo for consistent FFmpeg mixing.
    stereo = array.array("h")
    for sample in pcm:
        stereo.extend([sample, sample])
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(stereo.tobytes())
    return path


def _noise(rng: random.Random) -> float:
    return rng.uniform(-1.0, 1.0)


def generate_sfx(sfx_type: str, out_path: Path) -> dict[str, Any]:
    sfx_type = slugify(sfx_type)
    rng = random.Random(1234 + len(sfx_type))
    samples: list[float] = []
    if sfx_type in {"footsteps", "running_footsteps"}:
        duration = 1.4 if sfx_type == "footsteps" else 1.1
        taps = [0.05, 0.38, 0.71, 1.04] if sfx_type == "footsteps" else [0.03, 0.22, 0.41, 0.6, 0.79, 0.98]
        total = int(duration * SAMPLE_RATE)
        samples = [0.0] * total
        for tap in taps:
            start = int(tap * SAMPLE_RATE)
            for i in range(int(0.09 * SAMPLE_RATE)):
                if start + i < total:
                    envelope = math.exp(-i / (0.018 * SAMPLE_RATE))
                    samples[start + i] += _noise(rng) * 0.35 * envelope + math.sin(2 * math.pi * 95 * i / SAMPLE_RATE) * 0.18 * envelope
    elif sfx_type == "door_creak":
        duration = 1.3
        for i in range(int(duration * SAMPLE_RATE)):
            t = i / SAMPLE_RATE
            freq = 190 - 95 * (t / duration) + 18 * math.sin(2 * math.pi * 7 * t)
            samples.append((math.sin(2 * math.pi * freq * t) * 0.22 + math.sin(2 * math.pi * freq * 1.7 * t) * 0.08) * math.sin(math.pi * t / duration))
    elif sfx_type in {"ghost_whoosh", "whoosh"}:
        duration = 1.2
        last = 0.0
        for i in range(int(duration * SAMPLE_RATE)):
            t = i / SAMPLE_RATE
            envelope = math.sin(math.pi * t / duration)
            last = last * 0.82 + _noise(rng) * 0.18
            samples.append((last * 0.5 + math.sin(2 * math.pi * (520 - 260 * t) * t) * 0.08) * envelope)
    elif sfx_type == "boing":
        duration = 0.65
        phase = 0.0
        for i in range(int(duration * SAMPLE_RATE)):
            t = i / SAMPLE_RATE
            freq = 170 + 380 * math.sin(math.pi * t / duration)
            phase += 2 * math.pi * freq / SAMPLE_RATE
            samples.append(math.sin(phase) * 0.42 * math.exp(-2.2 * t))
    elif sfx_type == "rain":
        duration = 3.0
        last = 0.0
        for _ in range(int(duration * SAMPLE_RATE)):
            last = last * 0.72 + _noise(rng) * 0.28
            samples.append(last * 0.16)
    elif sfx_type == "punch":
        duration = 0.4
        for i in range(int(duration * SAMPLE_RATE)):
            t = i / SAMPLE_RATE
            samples.append((math.sin(2 * math.pi * 82 * t) * 0.55 + _noise(rng) * 0.12) * math.exp(-12 * t))
    else:  # sparkle and default
        duration = 1.0
        notes = [880, 1174.66, 1567.98, 2093]
        for i in range(int(duration * SAMPLE_RATE)):
            t = i / SAMPLE_RATE
            value = 0.0
            for idx, freq in enumerate(notes):
                start = idx * 0.16
                if t >= start:
                    value += math.sin(2 * math.pi * freq * (t - start)) * 0.16 * math.exp(-5 * (t - start))
            samples.append(value)
    _write_wav(out_path, samples)
    return {"source": "generated_local", "license": "project-generated", "license_url": None, "creator": "cartoon-animation-automation", "source_url": None, "title": sfx_type}


def generate_music(mood: str, out_path: Path, duration: float = 12.0) -> dict[str, Any]:
    mood = slugify(mood or "curious")
    chords_by_mood = {
        "mystery": [[220.0, 261.63, 329.63], [174.61, 220.0, 261.63], [196.0, 246.94, 293.66], [220.0, 261.63, 329.63]],
        "horror": [[196.0, 233.08, 293.66], [185.0, 220.0, 277.18], [174.61, 207.65, 261.63], [196.0, 233.08, 293.66]],
        "hopeful": [[261.63, 329.63, 392.0], [220.0, 261.63, 329.63], [174.61, 220.0, 261.63], [196.0, 246.94, 293.66]],
        "happy": [[261.63, 329.63, 392.0], [196.0, 246.94, 293.66], [220.0, 261.63, 329.63], [174.61, 220.0, 261.63]],
    }
    chords = chords_by_mood.get(mood, chords_by_mood["hopeful"])
    samples: list[float] = []
    chord_duration = duration / len(chords)
    for chord_index, chord in enumerate(chords):
        for i in range(int(chord_duration * SAMPLE_RATE)):
            t = i / SAMPLE_RATE
            envelope = min(1.0, t / 0.25) * min(1.0, max(0.0, (chord_duration - t) / 0.35))
            value = sum(math.sin(2 * math.pi * freq * t) for freq in chord) / len(chord)
            melody_freq = chord[(i // (SAMPLE_RATE // 2)) % len(chord)] * 2
            value += math.sin(2 * math.pi * melody_freq * t) * 0.12
            samples.append(value * 0.22 * envelope)
    _write_wav(out_path, samples)
    return {"source": "generated_local", "license": "project-generated", "license_url": None, "creator": "cartoon-animation-automation", "source_url": None, "title": f"{mood} generated music"}


def _relative(path: Path) -> str:
    return str(path.relative_to(PROJECT_ROOT)) if path.is_relative_to(PROJECT_ROOT) else str(path)


def prepare_audio(plan: dict[str, Any], *, work_dir: Path | str, settings: dict[str, Any] | None = None, allow_download: bool = True) -> dict[str, Any]:
    work_dir = Path(work_dir)
    if not work_dir.is_absolute():
        work_dir = PROJECT_ROOT / work_dir
    audio_dir = work_dir / "audio"
    settings = settings or {}
    audio_settings = settings.get("audio") or {}
    music_volume = float(audio_settings.get("music_volume") or 0.16)
    sfx_volume = float(audio_settings.get("sfx_volume") or 0.65)

    first_music = {}
    for scene in plan.get("scenes", []):
        if scene.get("music"):
            first_music = scene["music"]
            break
    mood = str(first_music.get("mood") or plan.get("genre") or "curious")
    music_query = str(first_music.get("query") or f"{mood} instrumental music")
    music_path = audio_dir / "music.wav"
    music_meta: dict[str, Any] | None = None
    if allow_download:
        try:
            results = search_openverse(music_query, page_size=12)
            # Prefer longer tracks when Openverse provides duration in milliseconds.
            results.sort(key=lambda r: float(r.get("duration") or 0), reverse=True)
            for result in results:
                try:
                    music_meta = download_openverse_result(result, music_path)
                    break
                except Exception:
                    continue
        except Exception:
            music_meta = None
    if music_meta is None:
        music_meta = generate_music(mood, music_path)
    music_meta = dict(music_meta)
    music_meta.update({"file": _relative(music_path), "volume": music_volume, "query": music_query, "mood": mood})

    events: list[dict[str, Any]] = []
    for scene in plan.get("scenes", []):
        for index, sfx in enumerate(scene.get("sfx") or []):
            sfx_type = slugify(str(sfx.get("type") or "sparkle"))
            query = str(sfx.get("query") or SFX_QUERIES.get(sfx_type) or sfx_type)
            out_path = audio_dir / f"{scene['id']}_{index:02d}_{sfx_type}.wav"
            meta: dict[str, Any] | None = None
            if allow_download:
                try:
                    for result in search_openverse(query, page_size=10):
                        try:
                            meta = download_openverse_result(result, out_path, max_duration=SFX_MAX_DURATIONS.get(sfx_type, 2.5))
                            break
                        except Exception:
                            continue
                except Exception:
                    meta = None
            if meta is None:
                meta = generate_sfx(sfx_type, out_path)
            event = dict(meta)
            event.update(
                {
                    "scene_id": scene["id"],
                    "type": sfx_type,
                    "query": query,
                    "at_seconds": float(sfx.get("at_seconds") or 0),
                    "file": _relative(out_path),
                    "volume": sfx_volume,
                }
            )
            events.append(event)

    return {"music": music_meta, "sfx": events, "allowed_openverse_licenses": sorted(ALLOWED_LICENSES)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare verified music and sound effects for a render plan")
    parser.add_argument("--plan", default=str(PROJECT_ROOT / "temp" / "plan.json"))
    parser.add_argument("--settings", default=str(PROJECT_ROOT / "config" / "settings.json"))
    parser.add_argument("--work-dir", default=str(PROJECT_ROOT / "temp"))
    parser.add_argument("--no-download", action="store_true", help="Skip Openverse and use generated local audio")
    parser.add_argument("--out", default=str(PROJECT_ROOT / "temp" / "audio.json"))
    args = parser.parse_args()
    manifest = prepare_audio(load_json(args.plan), work_dir=args.work_dir, settings=load_json(args.settings), allow_download=not args.no_download)
    write_json(manifest, args.out)
    print(json.dumps({"music_source": manifest["music"]["source"], "sfx": len(manifest["sfx"]), "out": args.out}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
