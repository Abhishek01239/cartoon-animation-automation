#!/usr/bin/env python3
"""Render planned scenes with Blender and encode each scene with FFmpeg."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _run(command: list[str], *, cwd: Path = PROJECT_ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def expected_frames(scene: dict[str, Any], fps: int) -> int:
    return max(1, int(round(float(scene.get("duration_seconds") or 1) * fps)))


def encode_scene(frames_dir: Path, out_path: Path, fps: int) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-framerate",
        str(fps),
        "-i",
        str(frames_dir / "frame_%04d.png"),
        "-an",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-crf",
        "18",
        "-preset",
        "medium",
        str(out_path),
    ]
    result = _run(command)
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg scene encode failed for {out_path}: {result.stderr[-2000:]}")
    return out_path


def render_scene(
    plan_path: Path | str,
    scene_id: str,
    *,
    work_dir: Path | str = PROJECT_ROOT / "temp",
    retries: int = 2,
    blender_binary: str | None = None,
) -> Path:
    plan_path = Path(plan_path)
    if not plan_path.is_absolute():
        plan_path = PROJECT_ROOT / plan_path
    work_dir = Path(work_dir)
    if not work_dir.is_absolute():
        work_dir = PROJECT_ROOT / work_dir
    plan = _load_json(plan_path)
    scene = next((s for s in plan.get("scenes", []) if s.get("id") == scene_id), None)
    if scene is None:
        raise ValueError(f"Scene not found: {scene_id}")
    fps = int((plan.get("video") or {}).get("fps") or 30)
    frames_expected = expected_frames(scene, fps)
    blender = blender_binary or os.environ.get("BLENDER_BINARY") or shutil.which("blender") or "blender"
    frames_dir = work_dir / "frames" / scene_id
    scene_video = work_dir / "scenes" / f"{scene_id}.mp4"
    lip_sync = work_dir / "lip_sync.json"

    last_error = ""
    for attempt in range(retries + 1):
        if frames_dir.exists():
            shutil.rmtree(frames_dir)
        frames_dir.mkdir(parents=True, exist_ok=True)
        command = [
            blender,
            "--background",
            "--factory-startup",
            "--python",
            str(PROJECT_ROOT / "scripts" / "blender_engine.py"),
            "--",
            "--plan",
            str(plan_path),
            "--scene-id",
            scene_id,
            "--frames-dir",
            str(frames_dir),
            "--project-root",
            str(PROJECT_ROOT),
        ]
        if lip_sync.exists():
            command.extend(["--lip-sync", str(lip_sync)])
        result = _run(command)
        rendered = sorted(frames_dir.glob("frame_*.png"))
        if result.returncode == 0 and len(rendered) >= frames_expected:
            return encode_scene(frames_dir, scene_video, fps)
        last_error = (
            f"attempt {attempt + 1}: returncode={result.returncode}, frames={len(rendered)}/{frames_expected}\n"
            f"stdout tail:\n{result.stdout[-2000:]}\nstderr tail:\n{result.stderr[-2000:]}"
        )
    raise RuntimeError(f"Blender render failed for {scene_id} after {retries + 1} attempt(s).\n{last_error}")


def render_all(plan_path: Path | str, *, work_dir: Path | str = PROJECT_ROOT / "temp", retries: int = 2, blender_binary: str | None = None) -> list[Path]:
    plan = _load_json(Path(plan_path) if Path(plan_path).is_absolute() else PROJECT_ROOT / plan_path)
    outputs: list[Path] = []
    for scene in plan.get("scenes", []):
        outputs.append(render_scene(plan_path, scene["id"], work_dir=work_dir, retries=retries, blender_binary=blender_binary))
    return outputs


def main() -> int:
    parser = argparse.ArgumentParser(description="Render one or all cartoon scenes")
    parser.add_argument("--plan", default=str(PROJECT_ROOT / "temp" / "plan.json"))
    parser.add_argument("--scene-id", help="Render only this scene; omit to render all scenes")
    parser.add_argument("--work-dir", default=str(PROJECT_ROOT / "temp"))
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--blender", default="")
    args = parser.parse_args()
    blender = args.blender or None
    if args.scene_id:
        out = render_scene(args.plan, args.scene_id, work_dir=args.work_dir, retries=args.retries, blender_binary=blender)
        print(json.dumps({"scene_id": args.scene_id, "video": str(out)}, indent=2))
    else:
        outputs = render_all(args.plan, work_dir=args.work_dir, retries=args.retries, blender_binary=blender)
        print(json.dumps({"videos": [str(p) for p in outputs]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
