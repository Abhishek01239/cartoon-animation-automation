#!/usr/bin/env python3
"""Main controller for the automated 2D cartoon production pipeline."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from asset_manager import PROJECT_ROOT, scan_library, slugify  # noqa: E402
from cloudinary_upload import upload_video  # noqa: E402
from dialogue_engine import load_voice_profiles, synthesize_dialogue  # noqa: E402
from generate_starter_assets import generate as generate_starter_assets  # noqa: E402
from groq_story import generate_story, load_story_file  # noqa: E402
from lip_sync import build_lip_sync  # noqa: E402
from quality_control import run_qc, write_report  # noqa: E402
from render_engine import render_all, render_scene  # noqa: E402
from rl_feedback import guidance_and_genre, record_upload, refresh_from_analytics, rl_settings  # noqa: E402
from scene_planner import build_render_plan, load_json, write_json  # noqa: E402
from sound_engine import prepare_audio  # noqa: E402
from video_editor import combine  # noqa: E402
from youtube_publisher import publish_video  # noqa: E402


def log(stage: str, message: str) -> None:
    print(f"[{stage}] {message}", flush=True)


def _path(raw: str | Path) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _env_true(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _youtube_enabled(args: argparse.Namespace, settings: dict[str, Any]) -> bool:
    return bool(args.publish_youtube or _env_true("YOUTUBE_PUBLISH") or (settings.get("youtube") or {}).get("enabled"))


def _load_history(work_dir: Path) -> list[str]:
    history_path = work_dir / "story_history.json"
    if not history_path.exists():
        return []
    try:
        data = json.loads(history_path.read_text(encoding="utf-8"))
        return [str(item.get("title")) for item in data if isinstance(item, dict) and item.get("title")]
    except Exception:
        return []


def _append_history(work_dir: Path, story: dict[str, Any]) -> None:
    history_path = work_dir / "story_history.json"
    history: list[dict[str, Any]] = []
    if history_path.exists():
        try:
            loaded = json.loads(history_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                history = [item for item in loaded if isinstance(item, dict)]
        except Exception:
            history = []
    history.append({"title": story.get("title"), "genre": story.get("genre"), "logline": story.get("logline")})
    write_json({"stories": history}, history_path.with_suffix(".tmp.json"))
    # Keep the history file itself as a JSON list for simple inspection.
    history_path.write_text(json.dumps(history, indent=2), encoding="utf-8")
    history_path.with_suffix(".tmp.json").unlink(missing_ok=True)


def prepare(args: argparse.Namespace, settings: dict[str, Any], work_dir: Path) -> dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    library = _path(settings.get("paths", {}).get("asset_library") or "assets/ANIMATION_LIBRARY")
    if args.generate_starter_assets:
        log("assets", "Generating starter assets if the library has no characters")
        generate_starter_assets(library, force=False)
    log("assets", f"Scanning {library}")
    catalog = scan_library(library)
    write_json(catalog, work_dir / "asset_catalog.json")
    if catalog.get("errors"):
        raise RuntimeError("Asset catalogue has errors: " + "; ".join(catalog["errors"][:5]))
    if not catalog.get("characters"):
        raise RuntimeError("No character assets found. Upload assets or run with --generate-starter-assets.")

    duration_seconds = int(args.duration_seconds or (args.duration_minutes * 60))
    if args.story_file:
        log("story", f"Loading story file {args.story_file}")
        story = load_story_file(_path(args.story_file))
    elif args.sample_story:
        log("story", "Loading sample story for a local smoke test")
        story = load_story_file(PROJECT_ROOT / "config" / "sample_story.json")
    else:
        rl_guidance = None
        story_genre = args.genre
        if rl_settings(settings)["enabled"] and not args.no_rl:
            rl_guidance, story_genre, rl_refresh = guidance_and_genre(settings, requested_genre=args.genre)
            log("rl", f"Analytics refresh: {rl_refresh}; story genre: {story_genre}")
            write_json({"refresh": rl_refresh, "genre": story_genre, "guidance": rl_guidance}, work_dir / "rl_guidance.json")
        log("story", f"Generating {story_genre} story with Groq")
        story = generate_story(
            genre=story_genre,
            duration_seconds=duration_seconds,
            catalog=catalog,
            settings=settings,
            avoid_titles=_load_history(work_dir),
            rl_guidance=rl_guidance,
        )
        _append_history(work_dir, story)
    write_json(story, work_dir / "story.json")

    log("plan", "Building render plan")
    plan = build_render_plan(story, catalog, settings, target_duration=float(duration_seconds))
    write_json(plan, work_dir / "plan.json")

    log("dialogue", "Generating character voices")
    dialogue_manifest, plan = synthesize_dialogue(plan, work_dir=work_dir, voice_profiles=load_voice_profiles(PROJECT_ROOT / "config" / "voices.json"))
    write_json(dialogue_manifest, work_dir / "dialogue.json")
    write_json(plan, work_dir / "plan.json")

    log("lip_sync", "Computing mouth-shape timelines")
    lip_sync = build_lip_sync(dialogue_manifest, fps=int((plan.get("video") or {}).get("fps") or 30))
    write_json(lip_sync, work_dir / "lip_sync.json")
    plan["lip_sync"] = lip_sync
    write_json(plan, work_dir / "plan.json")

    log("audio", "Preparing verified music and sound effects")
    audio_manifest = prepare_audio(plan, work_dir=work_dir, settings=settings, allow_download=not args.no_download_audio)
    write_json(audio_manifest, work_dir / "audio.json")

    scene_ids = [scene["id"] for scene in plan.get("scenes", [])]
    write_json({"scene_ids": scene_ids}, work_dir / "scene_ids.json")
    return {
        "catalog": catalog,
        "story": story,
        "plan": plan,
        "dialogue": dialogue_manifest,
        "audio": audio_manifest,
        "scene_ids": scene_ids,
    }


def combine_and_qc(args: argparse.Namespace, settings: dict[str, Any], work_dir: Path, prepared: dict[str, Any] | None = None) -> dict[str, Any]:
    if prepared is None:
        plan = load_json(work_dir / "plan.json")
        dialogue_manifest = load_json(work_dir / "dialogue.json")
        audio_manifest = load_json(work_dir / "audio.json")
        catalog = load_json(work_dir / "asset_catalog.json") if (work_dir / "asset_catalog.json").exists() else None
    else:
        plan = prepared["plan"]
        dialogue_manifest = prepared["dialogue"]
        audio_manifest = prepared["audio"]
        catalog = prepared["catalog"]

    output_dir = _path(settings.get("paths", {}).get("output_dir") or "output")
    output_dir.mkdir(parents=True, exist_ok=True)
    slug = slugify(str(plan.get("title") or "cartoon"))
    final_video = _path(args.output) if args.output else output_dir / f"{slug}.mp4"
    log("video", f"Combining scenes into {final_video}")
    combine(plan, dialogue_manifest, audio_manifest, scene_dir=work_dir / "scenes", output_path=final_video)

    log("qc", "Running quality checks")
    report = run_qc(
        plan,
        final_video=final_video,
        scene_dir=work_dir / "scenes",
        dialogue_manifest=dialogue_manifest,
        audio_manifest=audio_manifest,
        asset_catalog=catalog,
        work_dir=work_dir,
    )
    report["title"] = plan.get("title")
    report["genre"] = plan.get("genre")
    report["scene_ids"] = [scene["id"] for scene in plan.get("scenes", [])]
    write_report(report, output_dir / "production_report.json", output_dir / "production_report.md")
    write_report(report, work_dir / "production_report.json", work_dir / "production_report.md")

    cloudinary_result: dict[str, Any] | None = None
    if args.upload_cloudinary:
        log("cloudinary", "Uploading finished video if Cloudinary secrets are configured")
        cloudinary_result = upload_video(final_video, public_id=f"cartoon-animation-automation/{slug}")
        write_json(cloudinary_result, output_dir / "cloudinary.json")
        report["cloudinary"] = cloudinary_result
        write_report(report, output_dir / "production_report.json", output_dir / "production_report.md")

    if not report.get("passed"):
        raise RuntimeError(f"Quality control failed. See {output_dir / 'production_report.md'}")

    if rl_settings(settings)["enabled"] and not args.no_rl:
        try:
            rl_refresh = refresh_from_analytics(settings)
            report["rl_refresh"] = rl_refresh
            log("rl", f"Analytics refresh before publish: {rl_refresh}")
            write_report(report, output_dir / "production_report.json", output_dir / "production_report.md")
            write_report(report, work_dir / "production_report.json", work_dir / "production_report.md")
        except Exception as exc:
            report["rl_refresh"] = {"status": "refresh_failed", "error": str(exc)}
            log("rl", f"Analytics refresh skipped: {exc}")

    youtube_result: dict[str, Any]
    if _youtube_enabled(args, settings):
        log("youtube", "Publishing finished video to YouTube")
        try:
            youtube_result = publish_video(final_video, plan=plan, settings=settings, privacy_override=args.youtube_privacy or None)
        except Exception as exc:
            youtube_result = {"status": "failed", "error": str(exc)}
            write_json(youtube_result, output_dir / "youtube_upload.json")
            write_json(youtube_result, work_dir / "youtube_upload.json")
            report["youtube"] = youtube_result
            write_report(report, output_dir / "production_report.json", output_dir / "production_report.md")
            write_report(report, work_dir / "production_report.json", work_dir / "production_report.md")
            raise RuntimeError(f"YouTube publishing failed: {exc}") from exc
        write_json(youtube_result, output_dir / "youtube_upload.json")
        write_json(youtube_result, work_dir / "youtube_upload.json")
        report["youtube"] = youtube_result
        if rl_settings(settings)["enabled"] and not args.no_rl:
            rl_record = record_upload(plan, youtube_result, settings)
            if rl_record:
                report["rl_recorded_video_id"] = rl_record["video_id"]
                log("rl", f"Recorded upload for future Analytics learning: {rl_record['video_id']}")
        write_report(report, output_dir / "production_report.json", output_dir / "production_report.md")
        write_report(report, work_dir / "production_report.json", work_dir / "production_report.md")
        log("youtube", f"Uploaded {youtube_result.get('url')}")
    else:
        youtube_result = {"status": "skipped"}
        write_json(youtube_result, output_dir / "youtube_upload.json")
        write_json(youtube_result, work_dir / "youtube_upload.json")

    return {"final_video": str(final_video), "report": report, "cloudinary": cloudinary_result, "youtube": youtube_result}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the automated 2D cartoon production pipeline")
    parser.add_argument("--genre", default="auto", choices=["auto", "comedy", "adventure", "mystery", "horror", "fantasy", "emotional", "educational"])
    parser.add_argument("--duration-minutes", type=int, default=1, choices=[1, 3, 5, 10])
    parser.add_argument("--duration-seconds", type=int, help="Override duration in seconds (mainly for smoke tests)")
    parser.add_argument("--story-file", help="Use a local story JSON instead of Groq")
    parser.add_argument("--sample-story", action="store_true", help="Use config/sample_story.json for a smoke test")
    parser.add_argument("--generate-starter-assets", action="store_true", help="Generate starter assets when no character sidecar exists")
    parser.add_argument("--no-download-audio", action="store_true", help="Skip Openverse downloads and use generated local audio")
    parser.add_argument("--prepare-only", action="store_true", help="Create story, plan, dialogue and audio manifests without rendering")
    parser.add_argument("--render-scene", help="Render only one scene from an existing prepared plan")
    parser.add_argument("--combine-only", action="store_true", help="Combine already rendered scenes and run QC")
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--blender", default="")
    parser.add_argument("--work-dir", default="")
    parser.add_argument("--output", default="")
    parser.add_argument("--upload-cloudinary", action="store_true")
    parser.add_argument("--no-rl", action="store_true", help="Disable reinforcement-learning Analytics feedback for this run")
    parser.add_argument("--publish-youtube", action="store_true", help="Publish the QC-passed final video to YouTube")
    parser.add_argument("--youtube-privacy", choices=["private", "unlisted", "public"], default="", help="Override YouTube privacy status")
    args = parser.parse_args()

    settings = load_json(PROJECT_ROOT / "config" / "settings.json")
    work_dir = _path(args.work_dir) if args.work_dir else _path(settings.get("paths", {}).get("work_dir") or "temp")
    work_dir.mkdir(parents=True, exist_ok=True)

    if args.render_scene:
        out = render_scene(work_dir / "plan.json", args.render_scene, work_dir=work_dir, retries=args.retries, blender_binary=args.blender or None)
        print(json.dumps({"scene_id": args.render_scene, "video": str(out)}, indent=2))
        return 0

    if args.combine_only:
        result = combine_and_qc(args, settings, work_dir)
        print(json.dumps({"final_video": result["final_video"], "passed": result["report"]["passed"], "youtube": result.get("youtube")}, indent=2))
        return 0

    prepared = prepare(args, settings, work_dir)
    if args.prepare_only:
        print(json.dumps({"title": prepared["plan"]["title"], "scene_ids": prepared["scene_ids"], "duration_seconds": prepared["plan"]["duration_seconds"]}, indent=2))
        return 0

    log("render", f"Rendering {len(prepared['scene_ids'])} scene(s) with Blender")
    render_all(work_dir / "plan.json", work_dir=work_dir, retries=args.retries, blender_binary=args.blender or None)
    result = combine_and_qc(args, settings, work_dir, prepared=prepared)
    print(json.dumps({"final_video": result["final_video"], "passed": result["report"]["passed"], "duration_seconds": result["report"].get("duration_seconds"), "youtube": result.get("youtube")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
