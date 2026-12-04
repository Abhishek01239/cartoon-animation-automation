#!/usr/bin/env python3
"""Render the 3D cartoon timeline with Blender (Eevee) via blender_engine.py."""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

def render_frames(plan_path: Path | str, *, work_dir: Path | str, retries: int = 2,
                  blender_binary: str | None = None) -> Path:
    work_dir = Path(work_dir)
    frames_dir = work_dir / "frames"; frames_dir.mkdir(parents=True, exist_ok=True)
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    video = plan.get("video", {})
    blender = blender_binary or "blender"
    cmd = ["xvfb-run", "-a", blender, "--background", "--factory-startup",
           "--python", str(PROJECT_ROOT / "scripts" / "blender_engine.py"), "--",
           "--plan", str(plan_path), "--audio", str(work_dir / "audio_timeline.json"),
           "--frames-dir", str(frames_dir),
           "--width", str(video.get("width", 1600)), "--height", str(video.get("height", 900))]
    expected = int(round(float(plan["duration_seconds"]) * int(video.get("fps", 30))))
    last_error = None
    for attempt in range(retries + 1):
        result = subprocess.run(cmd, capture_output=True, text=True)
        count = len(list(frames_dir.glob("frame_*.jpg")))
        if result.returncode == 0 and count >= expected - 2:
            return frames_dir
        last_error = f"attempt {attempt + 1}: rc={result.returncode} frames={count}/{expected} {result.stderr[-400:]}"
    raise RuntimeError(f"Blender 3D render failed: {last_error}")

def render_all(plan_path: Path | str, *, work_dir: Path | str = PROJECT_ROOT / "temp",
               retries: int = 2, blender_binary: str | None = None) -> Path:
    return render_frames(plan_path, work_dir=work_dir, retries=retries, blender_binary=blender_binary)

def render_scene(plan_path: Path | str, scene_id: str, *, work_dir: Path | str = PROJECT_ROOT / "temp",
                 retries: int = 2, blender_binary: str | None = None) -> Path:
    """Compatibility entry point: the 3D timeline renders as one continuous shot sequence."""
    return render_frames(plan_path, work_dir=work_dir, retries=retries, blender_binary=blender_binary)

def main() -> int:
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--plan", required=True)
    p.add_argument("--scene-id", default="")
    p.add_argument("--work-dir", default=str(PROJECT_ROOT / "temp"))
    p.add_argument("--retries", type=int, default=2)
    args = p.parse_args()
    out = render_frames(args.plan, work_dir=args.work_dir, retries=args.retries)
    print(json.dumps({"frames_dir": str(out)}))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
