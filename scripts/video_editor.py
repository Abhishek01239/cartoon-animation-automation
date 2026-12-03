#!/usr/bin/env python3
"""Combine rendered scenes, dialogue, music and SFX into the final MP4."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any

from asset_manager import PROJECT_ROOT
from lip_sync import probe_duration
from scene_planner import load_json


def _resolve(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _delay_ms(seconds: float) -> int:
    return max(0, int(round(seconds * 1000)))


def combine(
    plan: dict[str, Any],
    dialogue_manifest: dict[str, Any],
    audio_manifest: dict[str, Any],
    *,
    scene_dir: Path | str,
    output_path: Path | str,
) -> Path:
    scene_dir = Path(scene_dir)
    if not scene_dir.is_absolute():
        scene_dir = PROJECT_ROOT / scene_dir
    output_path = Path(output_path)
    if not output_path.is_absolute():
        output_path = PROJECT_ROOT / output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)

    scenes = plan.get("scenes") or []
    if not scenes:
        raise ValueError("plan has no scenes")
    scene_videos: list[Path] = []
    scene_durations: list[float] = []
    scene_starts: dict[str, float] = {}
    for scene in scenes:
        video = scene_dir / f"{scene['id']}.mp4"
        if not video.exists():
            raise FileNotFoundError(f"Rendered scene video is missing: {video}")
        scene_videos.append(video)
        scene_durations.append(probe_duration(video))
        scene_starts[scene["id"]] = float(scene.get("timeline_start_seconds") or 0)

    transition = float((plan.get("video") or {}).get("transition_seconds") or 0.25)
    total_duration = float(plan.get("duration_seconds") or (sum(scene_durations) - transition * max(0, len(scenes) - 1)))
    fps = int((plan.get("video") or {}).get("fps") or 30)
    loudness = float((plan.get("video") or {}).get("target_loudness_lufs") or -16.0)

    command: list[str] = ["ffmpeg", "-y", "-v", "error"]
    for video in scene_videos:
        command.extend(["-i", str(video)])

    audio_inputs: list[dict[str, Any]] = []
    for line in dialogue_manifest.get("lines", []):
        audio_inputs.append(
            {
                "file": _resolve(str(line["file"])),
                "start": scene_starts.get(line["scene_id"], 0.0) + float(line.get("start_seconds") or 0),
                "volume": 1.0,
                "kind": "dialogue",
            }
        )
    for event in audio_manifest.get("sfx", []):
        audio_inputs.append(
            {
                "file": _resolve(str(event["file"])),
                "start": scene_starts.get(event["scene_id"], 0.0) + float(event.get("at_seconds") or 0),
                "volume": float(event.get("volume") or 0.65),
                "kind": "sfx",
            }
        )
    music = audio_manifest.get("music") or {}
    music_index: int | None = None
    if music.get("file"):
        music_index = len(scene_videos) + len(audio_inputs)
        command.extend(["-stream_loop", "-1", "-i", str(_resolve(str(music["file"])))])
    for item in audio_inputs:
        command.extend(["-i", str(item["file"])])

    filters: list[str] = []
    if len(scene_videos) == 1:
        filters.append("[0:v]null[vout]")
    else:
        previous = "0:v"
        cumulative = 0.0
        for index in range(1, len(scene_videos)):
            cumulative += scene_durations[index - 1]
            offset = max(0.0, cumulative - transition * index)
            label = f"v{index}"
            filters.append(f"[{previous}][{index}:v]xfade=transition=fade:duration={transition:.3f}:offset={offset:.3f}[{label}]")
            previous = label
        filters.append(f"[{previous}]null[vout]")

    audio_labels: list[str] = []
    input_offset = len(scene_videos)
    for index, item in enumerate(audio_inputs):
        input_index = input_offset + index
        label = f"a{index}"
        delay = _delay_ms(float(item["start"]))
        filters.append(f"[{input_index}:a]adelay={delay}|{delay},volume={float(item['volume']):.3f}[{label}]")
        audio_labels.append(label)
    if music_index is not None:
        filters.append(f"[{music_index}:a]atrim=0:{total_duration:.3f},asetpts=N/SR/TB,volume={float(music.get('volume') or 0.16):.3f}[amusic]")
        audio_labels.append("amusic")

    if audio_labels:
        mix_inputs = "".join(f"[{label}]" for label in audio_labels)
        filters.append(f"{mix_inputs}amix=inputs={len(audio_labels)}:duration=longest:dropout_transition=0:normalize=0[amix]")
        filters.append(f"[amix]atrim=0:{total_duration:.3f},asetpts=N/SR/TB,loudnorm=I={loudness:.1f}:TP=-1.5:LRA=11,alimiter=limit=0.95[aout]")
    else:
        filters.append(f"anullsrc=channel_layout=stereo:sample_rate=48000,atrim=0:{total_duration:.3f}[aout]")

    command.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            "18",
            "-preset",
            "medium",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-t",
            f"{total_duration:.3f}",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    )
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg final combine failed: {result.stderr[-3000:]}")
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Combine rendered scenes and audio into the final MP4")
    parser.add_argument("--plan", default=str(PROJECT_ROOT / "temp" / "plan.json"))
    parser.add_argument("--dialogue", default=str(PROJECT_ROOT / "temp" / "dialogue.json"))
    parser.add_argument("--audio", default=str(PROJECT_ROOT / "temp" / "audio.json"))
    parser.add_argument("--scene-dir", default=str(PROJECT_ROOT / "temp" / "scenes"))
    parser.add_argument("--out", default=str(PROJECT_ROOT / "output" / "cartoon.mp4"))
    args = parser.parse_args()
    out = combine(load_json(args.plan), load_json(args.dialogue), load_json(args.audio), scene_dir=args.scene_dir, output_path=args.out)
    print(json.dumps({"video": str(out), "duration_seconds": probe_duration(out)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
