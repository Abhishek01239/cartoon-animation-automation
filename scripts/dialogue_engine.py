#!/usr/bin/env python3
"""Generate per-character dialogue audio with Kokoro, Edge TTS and Piper fallback."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from asset_manager import PROJECT_ROOT, slugify
from lip_sync import probe_duration
from scene_planner import load_json, recompute_timeline, write_json

EMOTION_ADJUSTMENTS = {
    "neutral": {"rate": 0, "pitch": 0, "volume": 0},
    "happy": {"rate": 6, "pitch": 6, "volume": 4},
    "sad": {"rate": -10, "pitch": -6, "volume": -4},
    "angry": {"rate": 4, "pitch": -4, "volume": 10},
    "scared": {"rate": 8, "pitch": 10, "volume": 4},
    "surprised": {"rate": 6, "pitch": 12, "volume": 6},
}


def _parse_signed(value: str, suffix: str) -> int:
    match = re.match(rf"([+-]?\d+){re.escape(suffix)}$", str(value).strip())
    return int(match.group(1)) if match else 0


def _format_signed(value: int, suffix: str) -> str:
    return f"{value:+d}{suffix}"


def load_voice_profiles(path: Path | str = PROJECT_ROOT / "config" / "voices.json") -> dict[str, Any]:
    return load_json(path)


def voice_settings(profile: dict[str, Any], emotion: str) -> dict[str, str]:
    adjustment = EMOTION_ADJUSTMENTS.get(emotion, EMOTION_ADJUSTMENTS["neutral"])
    rate = _parse_signed(str(profile.get("rate") or "+0%"), "%") + adjustment["rate"]
    pitch = _parse_signed(str(profile.get("pitch") or "+0Hz"), "Hz") + adjustment["pitch"]
    volume = _parse_signed(str(profile.get("volume") or "+0%"), "%") + adjustment["volume"]
    return {
        "voice": str(profile.get("voice") or "en-US-GuyNeural"),
        "kokoro_voice": str(profile.get("kokoro_voice") or "af_heart"),
        "rate": _format_signed(max(-50, min(80, rate)), "%"),
        "pitch": _format_signed(max(-50, min(50, pitch)), "Hz"),
        "volume": _format_signed(max(-50, min(50, volume)), "%"),
    }


async def _edge_tts(text: str, out_path: Path, settings: dict[str, str]) -> None:
    import edge_tts  # Imported lazily so Blender/render jobs do not need it.

    communicate = edge_tts.Communicate(
        text,
        settings["voice"],
        rate=settings["rate"],
        volume=settings["volume"],
        pitch=settings["pitch"],
    )
    await communicate.save(str(out_path))


def _process_pitch_rate(raw_path: Path, out_path: Path, settings: dict[str, str] | None = None) -> None:
    settings = settings or {}
    pitch_hz = _parse_signed(str(settings.get("pitch") or "+0Hz"), "Hz")
    rate_percent = _parse_signed(str(settings.get("rate") or "+0%"), "%")
    volume_percent = _parse_signed(str(settings.get("volume") or "+0%"), "%")
    if pitch_hz == 0 and rate_percent == 0 and volume_percent == 0:
        raw_path.replace(out_path)
        return
    pitch_factor = max(0.72, min(1.38, 2 ** (pitch_hz / 120.0)))
    tempo = max(0.55, min(1.8, 1.0 + rate_percent / 100.0))
    atempo = max(0.5, min(2.0, tempo / pitch_factor))
    volume = max(0.35, min(1.8, 1.0 + volume_percent / 100.0))
    filter_chain = f"asetrate=48000*{pitch_factor:.4f},aresample=48000,atempo={atempo:.4f},volume={volume:.4f}"
    processed = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(raw_path), "-af", filter_chain, "-ac", "1", "-ar", "48000", str(out_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    raw_path.unlink(missing_ok=True)
    if processed.returncode != 0:
        raise RuntimeError(f"Pitch/rate processing failed: {processed.stderr[-1000:]}")


KOKORO_MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/kokoro-v1.0.onnx"
KOKORO_VOICES_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/voices-v1.0.bin"
_KOKORO_INSTANCE: Any | None = None


def _kokoro_paths() -> tuple[Path, Path]:
    model_dir = Path(os.environ.get("KOKORO_MODEL_DIR", "").strip() or PROJECT_ROOT / "temp" / "kokoro")
    return model_dir / "kokoro-v1.0.onnx", model_dir / "voices-v1.0.bin"


def _download_file(url: str, path: Path) -> None:
    import requests

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with requests.get(url, stream=True, timeout=120) as response:
        response.raise_for_status()
        with tmp.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    handle.write(chunk)
    tmp.replace(path)


def _kokoro_instance() -> Any:
    global _KOKORO_INSTANCE
    if _KOKORO_INSTANCE is not None:
        return _KOKORO_INSTANCE
    model_path, voices_path = _kokoro_paths()
    if not model_path.exists():
        _download_file(KOKORO_MODEL_URL, model_path)
    if not voices_path.exists():
        _download_file(KOKORO_VOICES_URL, voices_path)
    from kokoro_onnx import Kokoro

    _KOKORO_INSTANCE = Kokoro(str(model_path), str(voices_path))
    return _KOKORO_INSTANCE


def _normalize_audio(raw_path: Path, out_path: Path, settings: dict[str, str]) -> None:
    volume_percent = _parse_signed(str(settings.get("volume") or "+0%"), "%")
    volume = max(0.55, min(1.35, 1.0 + volume_percent / 200.0))
    processed = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(raw_path), "-af", f"aresample=48000,volume={volume:.4f}", "-ac", "1", "-ar", "48000", str(out_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    raw_path.unlink(missing_ok=True)
    if processed.returncode != 0:
        raise RuntimeError(f"Audio normalization failed: {processed.stderr[-1000:]}")


def _kokoro_tts(text: str, out_path: Path, settings: dict[str, str]) -> None:
    import soundfile as sf

    kokoro = _kokoro_instance()
    voice = settings.get("kokoro_voice") or "af_heart"
    lang = "en-gb" if voice.startswith(("bf_", "bm_")) else "en-us"
    rate_percent = _parse_signed(str(settings.get("rate") or "+0%"), "%")
    # Kokoro sounds best with its native speed control. Avoid FFmpeg pitch shifting,
    # which made samples fast and harsh; distinct Kokoro voices carry character identity.
    speed = max(0.78, min(1.12, 0.92 + rate_percent / 200.0))
    samples, sample_rate = kokoro.create(text, voice=voice, speed=speed, lang=lang)
    raw_path = out_path.with_suffix(".raw.wav")
    sf.write(str(raw_path), samples, int(sample_rate))
    _normalize_audio(raw_path, out_path, settings)


def _piper_tts(text: str, out_path: Path, settings: dict[str, str] | None = None) -> None:
    piper = shutil.which("piper")
    if not piper:
        candidate = Path(sys.executable).with_name("piper")
        piper = str(candidate) if candidate.exists() else None
    model = os.environ.get("PIPER_MODEL", "").strip()
    if not piper:
        raise RuntimeError("Piper executable not found")
    if not model or not Path(model).exists():
        raise RuntimeError("PIPER_MODEL is not set to an existing Piper voice model")
    raw_path = out_path.with_suffix(".raw.wav")
    result = subprocess.run(
        [piper, "--model", model, "--output_file", str(raw_path)],
        input=text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Piper failed: {result.stderr[-1000:]}")
    _process_pitch_rate(raw_path, out_path, settings)


def synthesize_line(text: str, profile: dict[str, Any], emotion: str, out_dir: Path, stem: str) -> tuple[Path, str, dict[str, str]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    settings = voice_settings(profile, emotion)
    errors: list[str] = []
    provider = os.environ.get("CARTOON_TTS_PROVIDER", "kokoro").strip().lower()
    wav_path = out_dir / f"{stem}.wav"
    if provider not in {"edge", "edge_tts", "piper"}:
        try:
            _kokoro_tts(text, wav_path, settings)
            if wav_path.exists() and wav_path.stat().st_size > 0:
                return wav_path, "kokoro", settings
            errors.append("Kokoro produced an empty file")
        except Exception as exc:
            errors.append(f"Kokoro failed: {exc}")

    mp3_path = out_dir / f"{stem}.mp3"
    try:
        asyncio.run(_edge_tts(text, mp3_path, settings))
        if mp3_path.exists() and mp3_path.stat().st_size > 0:
            return mp3_path, "edge_tts", settings
        errors.append("Edge TTS produced an empty file")
    except Exception as exc:
        errors.append(f"Edge TTS failed: {exc}")

    try:
        _piper_tts(text, wav_path, settings)
        if wav_path.exists() and wav_path.stat().st_size > 0:
            return wav_path, "piper", settings
        errors.append("Piper produced an empty file")
    except Exception as exc:
        errors.append(f"Piper fallback failed: {exc}")
    raise RuntimeError("; ".join(errors))


def synthesize_dialogue(plan: dict[str, Any], *, work_dir: Path | str, voice_profiles: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    work_dir = Path(work_dir)
    if not work_dir.is_absolute():
        work_dir = PROJECT_ROOT / work_dir
    audio_dir = work_dir / "dialogue"
    profiles = voice_profiles or load_voice_profiles()
    characters = plan.get("characters") or {}
    lines: list[dict[str, Any]] = []

    for scene in plan.get("scenes", []):
        cursor = 0.25
        scene_lines: list[dict[str, Any]] = []
        for line in scene.get("dialogue") or []:
            speaker = slugify(str(line.get("speaker") or "narrator"))
            character = characters.get(speaker) or {}
            profile_name = str(character.get("voice_profile") or ("narrator" if speaker == "narrator" else "boy"))
            profile = profiles.get(profile_name) or profiles.get("narrator") or {"voice": "en-US-GuyNeural"}
            emotion = str(line.get("emotion") or "neutral")
            stem = f"{scene['id']}_{int(line.get('line_index', len(scene_lines))):02d}_{speaker}"
            audio_path, engine, settings = synthesize_line(str(line["text"]), profile, emotion, audio_dir, stem)
            duration = probe_duration(audio_path)
            start = cursor
            end = start + duration
            entry = {
                "scene_id": scene["id"],
                "line_index": int(line.get("line_index", len(scene_lines))),
                "speaker": speaker,
                "character_id": speaker if speaker != "narrator" else None,
                "text": line["text"],
                "emotion": emotion,
                "voice_profile": profile_name,
                "engine": engine,
                "voice_settings": settings,
                "file": str(audio_path.relative_to(PROJECT_ROOT)) if audio_path.is_relative_to(PROJECT_ROOT) else str(audio_path),
                "start_seconds": round(start, 3),
                "end_seconds": round(end, 3),
                "duration_seconds": round(duration, 3),
            }
            scene_lines.append(entry)
            lines.append(entry)
            cursor = end + 0.25
        if scene_lines:
            needed = round(cursor + 0.25, 3)
            if needed > float(scene["duration_seconds"]):
                scene["duration_seconds"] = needed
            scene["dialogue"] = scene_lines
        else:
            scene["dialogue"] = []

    recompute_timeline(plan)
    manifest = {"lines": lines, "total_lines": len(lines)}
    return manifest, plan


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate dialogue audio for a render plan")
    parser.add_argument("--plan", default=str(PROJECT_ROOT / "temp" / "plan.json"))
    parser.add_argument("--work-dir", default=str(PROJECT_ROOT / "temp"))
    parser.add_argument("--voices", default=str(PROJECT_ROOT / "config" / "voices.json"))
    parser.add_argument("--out", default=str(PROJECT_ROOT / "temp" / "dialogue.json"))
    parser.add_argument("--plan-out", default=str(PROJECT_ROOT / "temp" / "plan.json"))
    args = parser.parse_args()
    plan = load_json(args.plan)
    manifest, updated_plan = synthesize_dialogue(plan, work_dir=args.work_dir, voice_profiles=load_voice_profiles(args.voices))
    write_json(manifest, args.out)
    write_json(updated_plan, args.plan_out)
    print(json.dumps({"lines": manifest["total_lines"], "duration_seconds": updated_plan["duration_seconds"], "out": args.out}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
