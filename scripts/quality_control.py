#!/usr/bin/env python3
"""QC for finished 3D cartoons: container, black frames, real motion, audio."""
from __future__ import annotations
import json, subprocess
from pathlib import Path
from typing import Any

def _probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "format=duration,size:stream=codec_name,width,height,r_frame_rate",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)

def run_qc(plan: dict[str, Any], *, final_video: Path | str, **_ignored: Any) -> dict[str, Any]:
    video = Path(final_video)
    probe = _probe(video)
    v = next(s for s in probe["streams"] if s["codec_name"] == "h264")
    duration = float(probe["format"]["duration"])
    expected = float(plan.get("duration_seconds") or duration)
    black = subprocess.run(["ffmpeg", "-i", str(video), "-vf", "blackdetect=d=0.5:pix_th=0.10",
                            "-an", "-f", "null", "/dev/null"], capture_output=True, text=True)
    black_segments = black.stderr.count("black_start")
    diff = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf",
                           "select='eq(n\\,60)+eq(n\\,120)',scale=160:90", "-vsync", "0",
                           "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True)
    frames = diff.stdout; motion = 0.0
    if len(frames) >= 160 * 90 * 2:
        a = frames[:160 * 90]; b = frames[160 * 90:160 * 90 * 2]
        motion = sum(abs(x - y) for x, y in zip(a, b)) / len(a)
    vol = subprocess.run(["ffmpeg", "-i", str(video), "-af", "volumedetect", "-vn", "-f", "null", "/dev/null"],
                         capture_output=True, text=True)
    max_vol = [ln for ln in vol.stderr.splitlines() if "max_volume" in ln]
    checks = {
        "duration_seconds": round(duration, 2),
        "duration_ok": abs(duration - expected) < 1.0,
        "resolution": f"{v['width']}x{v['height']}",
        "black_segments": black_segments,
        "motion_mean_abs_diff": round(motion, 2),
        "motion_ok": motion > 1.0,
        "audio_max_volume": max_vol[0].split("max_volume:")[-1].strip() if max_vol else "unknown",
    }
    checks["passed"] = bool(checks["duration_ok"] and checks["motion_ok"] and black_segments == 0)
    return checks

def write_report(report: dict[str, Any], json_path: Path | str, markdown_path: Path | str | None = None) -> None:
    Path(json_path).parent.mkdir(parents=True, exist_ok=True)
    Path(json_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    if markdown_path:
        lines = ["# Production report", ""]
        for k, v in report.items():
            lines.append(f"- **{k}**: {v}")
        Path(markdown_path).write_text("\n".join(lines) + "\n", encoding="utf-8")
