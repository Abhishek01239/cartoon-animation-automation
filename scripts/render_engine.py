#!/usr/bin/env python3
"""Render the 3D cartoon timeline with Blender (Eevee) via blender_engine.py.

Rendering is resumable: frames are rendered in chunks, existing frames are
skipped, and progress is written to render_progress.json after every chunk.
If the time budget (RENDER_BUDGET_SECONDS) runs out before all frames exist,
IncompleteRender is raised so the caller can save progress and restart.
"""
from __future__ import annotations
import json, os, subprocess, sys, time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

class IncompleteRender(RuntimeError):
    """Raised when the render budget ends before every frame exists."""
    def __init__(self, progress: dict):
        super().__init__(f"Render incomplete: {progress.get('frames_done')}/{progress.get('frames_total')} frames")
        self.progress = progress

def _existing_frames(frames_dir: Path) -> set[int]:
    found = set()
    for f in frames_dir.glob("frame_*.jpg"):
        try:
            found.add(int(f.stem.split("_")[-1]))
        except ValueError:
            pass
    return found

def _missing_ranges(existing: set[int], total: int) -> list[tuple[int, int]]:
    ranges = []
    start = None
    for frame in range(1, total + 1):
        if frame not in existing and start is None:
            start = frame
        elif frame in existing and start is not None:
            ranges.append((start, frame - 1)); start = None
    if start is not None:
        ranges.append((start, total))
    return ranges

def _write_progress(work_dir: Path, done: int, total: int, complete: bool) -> dict:
    progress = {"frames_done": done, "frames_total": total, "complete": complete,
                "percent": round(100 * done / total, 1) if total else 100.0}
    (work_dir / "render_progress.json").write_text(json.dumps(progress, indent=2), encoding="utf-8")
    return progress

def render_frames(plan_path: Path | str, *, work_dir: Path | str, retries: int = 2,
                  blender_binary: str | None = None) -> Path:
    work_dir = Path(work_dir)
    frames_dir = work_dir / "frames"; frames_dir.mkdir(parents=True, exist_ok=True)
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    video = plan.get("video", {})
    blender = blender_binary or "blender"
    fps = int(video.get("fps", 30))
    total = int(round(float(plan["duration_seconds"]) * fps)) + 1
    chunk = int(os.environ.get("RENDER_CHUNK_FRAMES", "120"))
    budget = float(os.environ.get("RENDER_BUDGET_SECONDS", "0") or 0)
    started = time.time()

    def is_complete() -> bool:
        # Every frame matters: complete only when no frame is missing.
        return not _missing_ranges(_existing_frames(frames_dir), total)

    existing = _existing_frames(frames_dir)
    _write_progress(work_dir, len(existing), total, is_complete())
    if is_complete():
        return frames_dir

    for range_start, range_end in _missing_ranges(existing, total):
        cursor = range_start
        while cursor <= range_end:
            if budget and time.time() - started > budget:
                progress = _write_progress(work_dir, len(_existing_frames(frames_dir)), total, False)
                raise IncompleteRender(progress)
            chunk_end = min(cursor + chunk - 1, range_end)
            cmd = ["xvfb-run", "-a", blender, "--background", "--factory-startup",
                   "--python", str(PROJECT_ROOT / "scripts" / "blender_engine.py"), "--",
                   "--plan", str(plan_path), "--audio", str(work_dir / "audio_timeline.json"),
                   "--frames-dir", str(frames_dir),
                   "--width", str(video.get("width", 1600)), "--height", str(video.get("height", 900)),
                   "--frame-start", str(cursor), "--frame-end", str(chunk_end)]
            last_error = None
            for attempt in range(retries + 1):
                result = subprocess.run(cmd, capture_output=True, text=True)
                produced = _existing_frames(frames_dir)
                missing_chunk = [i for i in range(cursor, chunk_end + 1) if i not in produced]
                output_tail = (result.stdout + "\n" + result.stderr)[-1200:]
                if result.returncode == 0 and not missing_chunk and "Traceback" not in output_tail:
                    break
                last_error = (f"frames {cursor}-{chunk_end} attempt {attempt + 1}: rc={result.returncode} "
                              f"missing={missing_chunk[:5]} output: {output_tail}")
            else:
                raise RuntimeError(f"Blender 3D render failed: {last_error}")
            cursor = chunk_end + 1
            _write_progress(work_dir, len(_existing_frames(frames_dir)), total, is_complete())

    if is_complete():
        _write_progress(work_dir, len(_existing_frames(frames_dir)), total, True)
        return frames_dir
    progress = _write_progress(work_dir, len(_existing_frames(frames_dir)), total, False)
    raise IncompleteRender(progress)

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
    try:
        out = render_frames(args.plan, work_dir=args.work_dir, retries=args.retries)
    except IncompleteRender as exc:
        print(json.dumps({"status": "incomplete", **exc.progress}))
        return 75
    print(json.dumps({"frames_dir": str(out)}))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
