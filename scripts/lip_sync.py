#!/usr/bin/env python3
"""Compute simple mouth-shape timelines from dialogue audio amplitude."""

from __future__ import annotations

import argparse
import array
import json
import math
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

from asset_manager import PROJECT_ROOT

MOUTH_SHAPES = ("closed", "small", "open", "wide")


def _run(command: list[str]) -> None:
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(command)}\n{result.stderr[-2000:]}")


def probe_duration(path: Path | str) -> float:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {result.stderr[-1000:]}")
    return float(result.stdout.strip())


def _decode_wav(path: Path) -> Path:
    if path.suffix.lower() == ".wav":
        return path
    tmp = Path(tempfile.mkstemp(suffix=".wav")[1])
    _run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", str(tmp)])
    return tmp


def _rms(samples: array.array) -> float:
    if not samples:
        return 0.0
    return math.sqrt(sum(float(s) * float(s) for s in samples) / len(samples)) / 32768.0


def mouth_timeline_for_audio(path: Path | str, *, fps: int = 30, start_frame: int = 0) -> list[dict[str, Any]]:
    audio_path = Path(path)
    wav_path = _decode_wav(audio_path)
    cleanup = wav_path != audio_path
    try:
        with wave.open(str(wav_path), "rb") as wav:
            frame_rate = wav.getframerate()
            channels = wav.getnchannels()
            sample_width = wav.getsampwidth()
            frames = wav.getnframes()
            raw = wav.readframes(frames)
        if sample_width != 2:
            # Re-decode through ffmpeg to 16-bit PCM if a provider returns another width.
            tmp = Path(tempfile.mkstemp(suffix=".wav")[1])
            _run(["ffmpeg", "-y", "-v", "error", "-i", str(audio_path), "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", str(tmp)])
            return mouth_timeline_for_audio(tmp, fps=fps, start_frame=start_frame)
        samples = array.array("h")
        samples.frombytes(raw)
        if channels > 1:
            samples = samples[::channels]
        samples_per_frame = max(1, int(frame_rate / fps))
        rms_values: list[float] = []
        for offset in range(0, len(samples), samples_per_frame):
            rms_values.append(_rms(samples[offset : offset + samples_per_frame]))
        peak = max(rms_values) if rms_values else 0.0
        timeline: list[dict[str, Any]] = []
        previous = "closed"
        for index, rms in enumerate(rms_values):
            openness = 0.0 if peak <= 0 else min(1.0, rms / peak)
            if openness < 0.08:
                shape = "closed"
            elif openness < 0.32:
                shape = "small"
            elif openness < 0.68:
                shape = "open"
            else:
                shape = "wide"
            # Avoid one-frame flicker between neighbouring open shapes.
            if shape != previous and previous in {"open", "wide"} and shape in {"open", "wide"} and openness > 0.25:
                shape = previous
            timeline.append({"frame": start_frame + index, "shape": shape, "openness": round(openness, 3)})
            previous = shape
        return timeline
    finally:
        if cleanup:
            wav_path.unlink(missing_ok=True)


def build_lip_sync(dialogue_manifest: dict[str, Any], *, fps: int = 30) -> dict[str, Any]:
    """Return {scene_id: {character_id: [{frame, shape, openness}]}}.

    Frames are scene-local and zero-based.  Blender converts them to its
    one-based frame numbers.
    """

    result: dict[str, Any] = {}
    for line in dialogue_manifest.get("lines", []):
        speaker = line.get("speaker")
        if not speaker or speaker == "narrator":
            continue
        scene_id = line["scene_id"]
        start_frame = int(round(float(line.get("start_seconds") or 0) * fps))
        audio_file = line.get("file")
        if not audio_file:
            continue
        path = Path(audio_file)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        timeline = mouth_timeline_for_audio(path, fps=fps, start_frame=start_frame)
        result.setdefault(scene_id, {}).setdefault(speaker, []).extend(timeline)
    for scene in result.values():
        for character in scene.values():
            character.sort(key=lambda item: item["frame"])
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Build mouth-shape timelines from a dialogue manifest")
    parser.add_argument("--dialogue", default=str(PROJECT_ROOT / "temp" / "dialogue.json"))
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--out", default=str(PROJECT_ROOT / "temp" / "lip_sync.json"))
    args = parser.parse_args()
    manifest = json.loads(Path(args.dialogue).read_text(encoding="utf-8"))
    data = build_lip_sync(manifest, fps=args.fps)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"scenes": sorted(data.keys()), "out": args.out}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
