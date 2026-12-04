#!/usr/bin/env python3
"""FFmpeg assembly of rendered 3D frames + dialogue/music into the final MP4."""
from __future__ import annotations
import subprocess
from pathlib import Path
from typing import Any

def combine(plan: dict[str, Any], audio_timeline: dict[str, Any], music_path: str | Path,
            frames_dir: Path | str, output_path: Path | str) -> Path:
    video = plan.get("video", {})
    fps = int(video.get("fps", 30))
    out_w = int(video.get("output_width", 1920)); out_h = int(video.get("output_height", 1080))
    duration = float(plan["duration_seconds"])
    total_frames = int(round(duration * fps)) + 1
    frames_path = Path(frames_dir)
    missing = [i for i in range(1, total_frames + 1) if not (frames_path / f"frame_{i:04d}.jpg").exists()]
    if missing:
        raise RuntimeError(f"Refusing to assemble: {len(missing)} of {total_frames} frames missing (first missing: {missing[:5]})")
    inputs = ["-framerate", str(fps), "-i", str(Path(frames_dir) / "frame_%04d.jpg"), "-i", str(music_path)]
    filters = ["[1:a]volume=0.85[m]"]; labels = ["[m]"]
    for i, line in enumerate(audio_timeline["timeline"], start=2):
        inputs += ["-i", line["file"]]
        ms = int(float(line["start"]) * 1000)
        filters.append(f"[{i}:a]adelay={ms}|{ms},volume=1.7[l{i}]")
        labels.append(f"[l{i}]")
    filters.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0,alimiter=limit=0.95[a]")
    out = Path(output_path); out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(filters),
           "-map", "0:v", "-map", "[a]",
           "-vf", f"scale={out_w}:{out_h}:flags=lanczos,unsharp=5:5:0.4",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "19", "-preset", "medium",
           "-r", str(fps), "-c:a", "aac", "-b:a", "160k", "-t", str(duration),
           "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    return out
