#!/usr/bin/env python3
"""FFmpeg assembly of rendered 3D frames + dialogue/music into the final MP4."""
from __future__ import annotations
import subprocess
from pathlib import Path
from typing import Any

SPEAKER_COLORS = ["&H00FFFFFF", "&H0000FFFF", "&H00FFB0FF", "&H0090FF90", "&H00FFA040"]

def _ass_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600); m = int(seconds % 3600 // 60); sec = seconds % 60
    return f"{h}:{m:02d}:{sec:05.2f}"

def build_captions_ass(plan: dict[str, Any], audio_timeline: dict[str, Any], out_w: int, out_h: int) -> str:
    names = {c.get("id"): c.get("name", c.get("id")) for c in plan.get("story", {}).get("characters", [])}
    font = max(36, out_w // 16)
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {out_w}", f"PlayResY: {out_h}", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV",
        f"Style: Cap,Arial,{font},&H00FFFFFF,&H00000000,&H64000000,1,1,3,1,2,40,40,{max(60, out_h // 10)}",
        f"Style: Hook,Arial,{font + 8},&H0000FFFF,&H00000000,&H64000000,1,1,4,1,8,40,40,{max(80, out_h // 12)}",
        "", "[Events]", "Format: Layer, Start, End, Style, Text",
    ]
    title = str(plan.get("title", "")).replace("{", "").replace("}", "")
    if title:
        lines.append(f"Dialogue: 0,{_ass_time(0)},{_ass_time(3)},Hook,{{\\fad(0,300)}}{title}")
    speakers = {}
    for line in audio_timeline.get("timeline", []):
        sp = line.get("speaker", "")
        speakers.setdefault(sp, SPEAKER_COLORS[len(speakers) % len(SPEAKER_COLORS)])
        start = float(line["start"]); end = start + float(line["duration"]) + 0.2
        text = str(line.get("text", "")).replace("{", "").replace("}", "").replace("\n", " ")
        name = names.get(sp, sp)
        lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Cap,{{\\fad(150,150)\\c{speakers[sp]}}}{name}: {text}")
    return "\n".join(lines) + "\n"

def make_thumbnail(plan: dict[str, Any], frames_dir: Path | str, output_path: Path | str) -> Path | None:
    """Pick the payoff frame (end of pick_up/unlock shot, else 75% mark)."""
    duration = float(plan.get("duration_seconds", 60)); fps = int(plan.get("video", {}).get("fps", 30))
    at = duration * 0.75
    for shot in plan.get("shots", []):
        if any(a.get("action") in ("pick_up", "unlock") for a in shot.get("actions", [])):
            at = float(shot["end"]) - 0.3
    frame = Path(frames_dir) / f"frame_{max(1, int(at * fps) + 1):04d}.jpg"
    if not frame.exists():
        return None
    out = Path(output_path); out.parent.mkdir(parents=True, exist_ok=True)
    video = plan.get("video", {})
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(frame),
                    "-vf", f"scale={int(video.get('output_width', 1080))}:{int(video.get('output_height', 1920))}",
                    "-q:v", "3", str(out)], check=True)
    return out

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
    lufs = float(video.get("target_loudness_lufs", -16.0))
    # Normalise to the YouTube-friendly loudness target, then limit peaks.
    filters.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0,"
                   f"loudnorm=I={lufs}:TP=-1.5:LRA=11,alimiter=limit=0.95[a]")
    out = Path(output_path); out.parent.mkdir(parents=True, exist_ok=True)
    captions = out.parent / "captions.ass"
    captions.write_text(build_captions_ass(plan, audio_timeline, out_w, out_h), encoding="utf-8")
    vf = f"scale={out_w}:{out_h}:flags=lanczos,unsharp=5:5:0.4,subtitles={captions.as_posix()}"
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(filters),
           "-map", "0:v", "-map", "[a]",
           "-vf", vf,
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "19", "-preset", "medium",
           "-r", str(fps), "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", str(duration),
           "-movflags", "+faststart", str(out)]
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError:
        cmd[cmd.index("-vf") + 1] = f"scale={out_w}:{out_h}:flags=lanczos,unsharp=5:5:0.4"
        subprocess.run(cmd, check=True)
    return out
