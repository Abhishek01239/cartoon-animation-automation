#!/usr/bin/env python3
"""Automated production quality checks and report generation."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image

from asset_manager import PROJECT_ROOT
from lip_sync import probe_duration
from scene_planner import load_json, write_json


def _resolve(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _ffprobe(path: Path) -> dict[str, Any]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate",
            "-of",
            "json",
            str(path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-1000:])
    return json.loads(result.stdout)


def _fps(stream: dict[str, Any]) -> float:
    raw = str(stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1")
    if "/" in raw:
        num, den = raw.split("/", 1)
        return float(num) / float(den or 1)
    return float(raw or 0)


def _volume_stats(path: Path) -> dict[str, float | None]:
    result = subprocess.run(
        ["ffmpeg", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    text = result.stderr
    mean = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?) dB", text)
    maximum = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?) dB", text)
    return {
        "mean_volume_db": float(mean.group(1)) if mean else None,
        "max_volume_db": float(maximum.group(1)) if maximum else None,
    }


def _black_segments(path: Path) -> list[dict[str, float]]:
    result = subprocess.run(
        ["ffmpeg", "-i", str(path), "-vf", "blackdetect=d=0.4:pix_th=0.10", "-an", "-f", "null", "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    segments: list[dict[str, float]] = []
    for match in re.finditer(r"black_start:(\d+(?:\.\d+)?) black_end:(\d+(?:\.\d+)?) black_duration:(\d+(?:\.\d+)?)", result.stderr):
        segments.append({"start": float(match.group(1)), "end": float(match.group(2)), "duration": float(match.group(3))})
    return segments


def _frame_brightness(video: Path, at_seconds: float, out_path: Path) -> float:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", f"{at_seconds:.3f}", "-i", str(video), "-frames:v", "1", str(out_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0 or not out_path.exists():
        raise RuntimeError(result.stderr[-1000:])
    with Image.open(out_path) as image:
        gray = image.convert("L").resize((64, 64))
        pixels = list(gray.getdata())
    return sum(pixels) / len(pixels)


def _check(checks: list[dict[str, Any]], name: str, status: str, detail: str) -> None:
    checks.append({"name": name, "status": status, "detail": detail})


def run_qc(
    plan: dict[str, Any],
    *,
    final_video: Path | str,
    scene_dir: Path | str,
    dialogue_manifest: dict[str, Any],
    audio_manifest: dict[str, Any],
    asset_catalog: dict[str, Any] | None = None,
    work_dir: Path | str = PROJECT_ROOT / "temp",
) -> dict[str, Any]:
    final_video = _resolve(str(final_video)) if not Path(final_video).is_absolute() else Path(final_video)
    scene_dir = _resolve(str(scene_dir)) if not Path(scene_dir).is_absolute() else Path(scene_dir)
    work_dir = _resolve(str(work_dir)) if not Path(work_dir).is_absolute() else Path(work_dir)
    checks: list[dict[str, Any]] = []
    video_settings = plan.get("video") or {}
    expected_width = int(video_settings.get("width") or 1080)
    expected_height = int(video_settings.get("height") or 1920)
    expected_fps = float(video_settings.get("fps") or 30)

    if asset_catalog:
        if asset_catalog.get("errors"):
            _check(checks, "asset_catalog_errors", "fail", "; ".join(asset_catalog["errors"][:5]))
        else:
            _check(checks, "asset_catalog_errors", "pass", "No asset catalogue errors")
        if asset_catalog.get("warnings"):
            _check(checks, "asset_catalog_warnings", "warn", "; ".join(asset_catalog["warnings"][:5]))
        else:
            _check(checks, "asset_catalog_warnings", "pass", "No asset catalogue warnings")

    missing_assets: list[str] = []
    for scene in plan.get("scenes", []):
        bg = (scene.get("background") or {}).get("path")
        if bg and not _resolve(str(bg)).exists():
            missing_assets.append(str(bg))
        for obj in scene.get("objects") or []:
            path = (obj.get("asset") or {}).get("path")
            if path and not _resolve(str(path)).exists():
                missing_assets.append(str(path))
        for effect in scene.get("effects") or []:
            path = (effect.get("asset") or {}).get("path")
            if path and not _resolve(str(path)).exists():
                missing_assets.append(str(path))
    for character in (plan.get("characters") or {}).values():
        asset = character.get("asset") or {}
        for part in (asset.get("parts") or {}).values():
            if isinstance(part, dict) and part.get("path") and not _resolve(str(part["path"])).exists():
                missing_assets.append(str(part["path"]))
        if asset.get("sprite") and not _resolve(str(asset["sprite"])).exists():
            missing_assets.append(str(asset["sprite"]))
    _check(checks, "missing_assets", "fail" if missing_assets else "pass", "; ".join(missing_assets[:8]) if missing_assets else "All planned assets exist")

    bad_positions: list[str] = []
    for scene in plan.get("scenes", []):
        for character in scene.get("characters") or []:
            pos = character.get("position") or {}
            x = float(pos.get("x", 0.5))
            y = float(pos.get("y", 0.08))
            scale = float(pos.get("scale", 1.0))
            if not (0.05 <= x <= 0.95 and 0.0 <= y <= 0.8 and 0.4 <= scale <= 1.7):
                bad_positions.append(f"{scene['id']}:{character.get('character_id')} x={x} y={y} scale={scale}")
    _check(checks, "character_positions", "fail" if bad_positions else "pass", "; ".join(bad_positions) if bad_positions else "Character positions are inside the stage")

    for scene in plan.get("scenes", []):
        scene_video = scene_dir / f"{scene['id']}.mp4"
        if not scene_video.exists():
            _check(checks, f"scene_video:{scene['id']}", "fail", f"Missing {scene_video}")
            continue
        try:
            probe = _ffprobe(scene_video)
            vstream = next(s for s in probe.get("streams", []) if s.get("codec_type") == "video")
            duration = float((probe.get("format") or {}).get("duration") or 0)
            ok = (
                int(vstream.get("width") or 0) == expected_width
                and int(vstream.get("height") or 0) == expected_height
                and abs(_fps(vstream) - expected_fps) < 0.6
                and abs(duration - float(scene.get("duration_seconds") or 0)) < 0.35
            )
            _check(
                checks,
                f"scene_video:{scene['id']}",
                "pass" if ok else "fail",
                f"{vstream.get('width')}x{vstream.get('height')} fps={_fps(vstream):.2f} duration={duration:.2f}s expected={scene.get('duration_seconds')}s",
            )
            brightness = _frame_brightness(scene_video, min(0.5, duration / 2), work_dir / "qc_frames" / f"{scene['id']}.png")
            _check(checks, f"scene_brightness:{scene['id']}", "pass" if brightness > 8 else "fail", f"mean brightness {brightness:.1f}")
        except Exception as exc:
            _check(checks, f"scene_video:{scene['id']}", "fail", str(exc))

    silent_lines: list[str] = []
    missing_dialogue: list[str] = []
    for line in dialogue_manifest.get("lines", []):
        path = _resolve(str(line.get("file") or ""))
        if not path.exists():
            missing_dialogue.append(str(path))
            continue
        stats = _volume_stats(path)
        if stats["mean_volume_db"] is None or stats["mean_volume_db"] < -55:
            silent_lines.append(f"{line.get('scene_id')}:{line.get('speaker')} mean={stats['mean_volume_db']}")
    _check(checks, "dialogue_files", "fail" if missing_dialogue else "pass", "; ".join(missing_dialogue) if missing_dialogue else "All dialogue files exist")
    _check(checks, "dialogue_silence", "fail" if silent_lines else "pass", "; ".join(silent_lines) if silent_lines else "Dialogue audio is audible")

    unverified_audio: list[str] = []
    music = audio_manifest.get("music") or {}
    audio_items = [music] + list(audio_manifest.get("sfx") or [])
    for item in audio_items:
        if item.get("source") == "openverse" and str(item.get("license") or "").lower() not in {"cc0", "pdm"}:
            unverified_audio.append(str(item.get("title") or item.get("file")))
        if item.get("file") and not _resolve(str(item["file"])).exists():
            unverified_audio.append(f"missing {item['file']}")
    _check(checks, "audio_licences", "fail" if unverified_audio else "pass", "; ".join(unverified_audio) if unverified_audio else "Downloaded audio is CC0/PDM or generated locally")

    if not final_video.exists():
        _check(checks, "final_output", "fail", f"Missing final video: {final_video}")
    else:
        try:
            probe = _ffprobe(final_video)
            streams = probe.get("streams") or []
            vstream = next(s for s in streams if s.get("codec_type") == "video")
            astream = next((s for s in streams if s.get("codec_type") == "audio"), None)
            duration = float((probe.get("format") or {}).get("duration") or 0)
            expected_duration = float(plan.get("duration_seconds") or 0)
            format_ok = (
                int(vstream.get("width") or 0) == expected_width
                and int(vstream.get("height") or 0) == expected_height
                and abs(_fps(vstream) - expected_fps) < 0.6
                and vstream.get("codec_name") == "h264"
                and astream is not None
                and astream.get("codec_name") == "aac"
            )
            _check(checks, "final_format", "pass" if format_ok else "fail", f"video={vstream.get('codec_name')} {vstream.get('width')}x{vstream.get('height')} fps={_fps(vstream):.2f}; audio={astream.get('codec_name') if astream else None}")
            _check(checks, "final_duration_sync", "pass" if abs(duration - expected_duration) <= 0.75 else "fail", f"final={duration:.2f}s planned={expected_duration:.2f}s")
            stats = _volume_stats(final_video)
            audio_ok = stats["mean_volume_db"] is not None and stats["mean_volume_db"] > -45 and (stats["max_volume_db"] is None or stats["max_volume_db"] <= 0.0)
            _check(checks, "final_audio", "pass" if audio_ok else "fail", f"mean={stats['mean_volume_db']} dB max={stats['max_volume_db']} dB")
            black = [seg for seg in _black_segments(final_video) if seg["duration"] > 0.5]
            _check(checks, "black_frames", "fail" if black else "pass", f"black segments: {black}" if black else "No black segment longer than 0.5s")
            for label, at in [("start", min(0.5, duration / 4)), ("middle", duration / 2), ("end", max(0.1, duration - 0.5))]:
                brightness = _frame_brightness(final_video, at, work_dir / "qc_frames" / f"final_{label}.png")
                _check(checks, f"final_brightness:{label}", "pass" if brightness > 8 else "fail", f"mean brightness {brightness:.1f}")
        except Exception as exc:
            _check(checks, "final_output", "fail", str(exc))

    failed = [c for c in checks if c["status"] == "fail"]
    warnings = [c for c in checks if c["status"] == "warn"]
    return {
        "passed": not failed,
        "failed": len(failed),
        "warnings": len(warnings),
        "checks": checks,
        "final_video": str(final_video),
        "duration_seconds": probe_duration(final_video) if final_video.exists() else None,
    }


def write_report(report: dict[str, Any], json_path: Path | str, markdown_path: Path | str | None = None) -> None:
    write_json(report, json_path)
    if markdown_path:
        lines = ["# Production Report", "", f"Result: {'PASS' if report.get('passed') else 'FAIL'}", f"Final video: `{report.get('final_video')}`", f"Duration: {report.get('duration_seconds')}", "", "| Check | Status | Detail |", "|---|---|---|"]
        for check in report.get("checks", []):
            detail = str(check.get("detail") or "").replace("|", "\\|")
            lines.append(f"| {check.get('name')} | {check.get('status')} | {detail} |")
        Path(markdown_path).parent.mkdir(parents=True, exist_ok=True)
        Path(markdown_path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run production quality checks")
    parser.add_argument("--plan", default=str(PROJECT_ROOT / "temp" / "plan.json"))
    parser.add_argument("--final-video", required=True)
    parser.add_argument("--scene-dir", default=str(PROJECT_ROOT / "temp" / "scenes"))
    parser.add_argument("--dialogue", default=str(PROJECT_ROOT / "temp" / "dialogue.json"))
    parser.add_argument("--audio", default=str(PROJECT_ROOT / "temp" / "audio.json"))
    parser.add_argument("--catalog", default=str(PROJECT_ROOT / "temp" / "asset_catalog.json"))
    parser.add_argument("--work-dir", default=str(PROJECT_ROOT / "temp"))
    parser.add_argument("--out", default=str(PROJECT_ROOT / "output" / "production_report.json"))
    parser.add_argument("--markdown-out", default=str(PROJECT_ROOT / "output" / "production_report.md"))
    args = parser.parse_args()
    catalog = load_json(args.catalog) if Path(args.catalog).exists() else None
    report = run_qc(
        load_json(args.plan),
        final_video=args.final_video,
        scene_dir=args.scene_dir,
        dialogue_manifest=load_json(args.dialogue),
        audio_manifest=load_json(args.audio),
        asset_catalog=catalog,
        work_dir=args.work_dir,
    )
    write_report(report, args.out, args.markdown_out)
    print(json.dumps({"passed": report["passed"], "failed": report["failed"], "warnings": report["warnings"], "out": args.out}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
