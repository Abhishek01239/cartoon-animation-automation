#!/usr/bin/env python3
"""QC for finished 3D cartoons: container, black frames, real motion, smooth playback, audio."""
from __future__ import annotations
import json, subprocess
from pathlib import Path
from typing import Any

def _probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "format=duration,size:stream=codec_name,width,height,r_frame_rate",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)

MOTION_SAMPLES = 10
SILENCE_DB = -50.0

def _gray_frame(video: Path, at: float) -> bytes:
    return subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, at):.3f}", "-i", str(video), "-frames:v", "1",
                           "-vf", "scale=160:90", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                          capture_output=True).stdout

def _sample_motion(video: Path, duration: float) -> list[float]:
    """Mean abs grey-level difference between frames ~0.5s apart, sampled across the whole video."""
    size = 160 * 90
    diffs: list[float] = []
    for k in range(MOTION_SAMPLES):
        t = duration * (k + 0.5) / MOTION_SAMPLES
        a, b = _gray_frame(video, t), _gray_frame(video, min(duration - 0.1, t + 0.5))
        if len(a) >= size and len(b) >= size:
            diffs.append(sum(abs(x - y) for x, y in zip(a[:size], b[:size])) / size)
    return diffs

POP_W, POP_H = 64, 36

def frame_differences(video: Path) -> tuple[list[float], float]:
    """Mean abs grey difference between every pair of consecutive frames (tiny resolution)."""
    probe = _probe(video)
    v = next(s for s in probe["streams"] if s.get("width"))
    num, _, den = str(v.get("r_frame_rate", "30/1")).partition("/")
    fps = float(num) / float(den or 1)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"scale={POP_W}:{POP_H}",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
    size = POP_W * POP_H
    frames = [raw[i:i + size] for i in range(0, len(raw) - size + 1, size)]
    diffs = [0.0]
    for a, b in zip(frames, frames[1:]):
        diffs.append(sum(abs(x - y) for x, y in zip(a, b)) / size)
    return diffs, fps

def find_pops(diffs: list[float], cut_frames: set[int], *, ratio: float = 4.0, floor: float = 6.0,
              window: int = 6) -> dict:
    """Frames where the picture jumps (pop / chunk seam / flicker) or freezes (stutter),
    ignoring planned shot cuts. A jump is a frame-to-frame change much bigger than its neighbours'."""
    pops, freezes = [], []
    for i in range(1, len(diffs)):
        if any(abs(i - c) <= 1 for c in cut_frames):
            continue
        near = sorted(diffs[max(1, i - window):i] + diffs[i + 1:i + 1 + window])
        if not near:
            continue
        med = near[len(near) // 2]
        if diffs[i] > floor and diffs[i] > ratio * max(med, 0.5):
            pops.append(i)
        elif diffs[i] < 0.02 and med > 1.5:      # identical frame in the middle of movement
            freezes.append(i)
    return {"pop_frames": pops, "freeze_frames": freezes}

def _db(line: str) -> float | None:
    try:
        return float(line.split(":")[-1].replace("dB", "").strip())
    except ValueError:
        return None

def dialogue_overflow(audio_timeline: dict[str, Any] | None, duration: float, margin: float = 0.3) -> float:
    """Seconds by which the last dialogue line runs past the end of the video (0 if it fits)."""
    end = 0.0
    for line in (audio_timeline or {}).get("timeline", []):
        end = max(end, float(line.get("start", 0)) + float(line.get("duration", 0)))
    return round(max(0.0, end - (duration - margin)), 3)

def run_qc(plan: dict[str, Any], *, final_video: Path | str, audio_timeline: dict[str, Any] | None = None,
           **_ignored: Any) -> dict[str, Any]:
    video = Path(final_video)
    probe = _probe(video)
    v = next(s for s in probe["streams"] if s["codec_name"] == "h264")
    has_audio = any(s.get("codec_name") == "aac" for s in probe["streams"])
    duration = float(probe["format"]["duration"])
    expected = float(plan.get("duration_seconds") or duration)
    vcfg = plan.get("video", {})
    black = subprocess.run(["ffmpeg", "-i", str(video), "-vf", "blackdetect=d=0.5:pix_th=0.10",
                            "-an", "-f", "null", "/dev/null"], capture_output=True, text=True)
    black_segments = black.stderr.count("black_start")
    motion = _sample_motion(video, duration)
    still = sum(1 for m in motion if m <= 1.0)
    vol = subprocess.run(["ffmpeg", "-i", str(video), "-af", "volumedetect", "-vn", "-f", "null", "/dev/null"],
                         capture_output=True, text=True)
    max_line = next((ln for ln in vol.stderr.splitlines() if "max_volume" in ln), "")
    mean_line = next((ln for ln in vol.stderr.splitlines() if "mean_volume" in ln), "")
    max_db, mean_db = _db(max_line), _db(mean_line)
    want_w, want_h = int(vcfg.get("output_width", v["width"])), int(vcfg.get("output_height", v["height"]))
    overflow = dialogue_overflow(audio_timeline, expected)
    diffs, fps = frame_differences(video)
    cuts = {int(round(float(sh.get("start", 0)) * fps)) for sh in plan.get("shots", [])}
    pops = find_pops(diffs, cuts)
    checks = {
        "duration_seconds": round(duration, 2),
        "duration_ok": abs(duration - expected) < 1.0,
        "shorts_ok": duration <= 60.5 and v["height"] > v["width"],
        "resolution": f"{v['width']}x{v['height']}",
        "resolution_ok": (v["width"], v["height"]) == (want_w, want_h),
        "black_segments": black_segments,
        "motion_samples": [round(m, 2) for m in motion],
        "motion_mean_abs_diff": round(sum(motion) / len(motion), 2) if motion else 0.0,
        # Allow a few calm moments, but most of the video must move.
        "motion_ok": bool(motion) and still <= len(motion) // 3,
        "audio_present": has_audio,
        "audio_max_volume": f"{max_db} dB" if max_db is not None else "unknown",
        "audio_mean_volume": f"{mean_db} dB" if mean_db is not None else "unknown",
        "audio_ok": has_audio and max_db is not None and max_db > SILENCE_DB,
        "dialogue_overflow_seconds": overflow,
        "dialogue_ok": overflow == 0.0,
        # Smooth playback: no pops, chunk seams, flicker or frozen frames outside planned cuts.
        "pop_frames": pops["pop_frames"][:20],
        "freeze_frames": pops["freeze_frames"][:20],
        "smooth_ok": not pops["pop_frames"] and len(pops["freeze_frames"]) <= 2,
    }
    checks["passed"] = bool(checks["duration_ok"] and checks["motion_ok"] and black_segments == 0
                            and checks["audio_ok"] and checks["resolution_ok"] and checks["dialogue_ok"]
                            and checks["smooth_ok"])
    return checks

def write_report(report: dict[str, Any], json_path: Path | str, markdown_path: Path | str | None = None) -> None:
    Path(json_path).parent.mkdir(parents=True, exist_ok=True)
    Path(json_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    if markdown_path:
        lines = ["# Production report", ""]
        for k, v in report.items():
            lines.append(f"- **{k}**: {v}")
        Path(markdown_path).write_text("\n".join(lines) + "\n", encoding="utf-8")
