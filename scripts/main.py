#!/usr/bin/env python3
"""Main controller for the automated 3D cartoon production pipeline.

Stages: Groq 3D story -> shot plan -> dialogue (Kokoro-first) + music ->
Blender Eevee 3D render -> FFmpeg assembly -> QC -> optional YouTube publish
with RL Analytics feedback. The 2D sprite pipeline was fully replaced by this
3D system; no 2D rendering path remains.
"""
from __future__ import annotations
import argparse, json, os, shutil, sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
# The smoke test (--sample-story) plays the test story with the test cast (tests/fixtures/), so it runs
# even before any character model has been uploaded. Set before the cast is loaded below.
if "--sample-story" in sys.argv:
    os.environ.setdefault("CAST_FILE", str(SCRIPT_DIR.parent / "tests" / "fixtures" / "cast.json"))

from asset_manager import PROJECT_ROOT, scan_library, slugify
from cloudinary_upload import upload_video
from dialogue_engine import load_voice_profiles, synthesize_line
from groq_story import generate_story, load_story_file
from lip_sync import probe_duration
from quality_control import dialogue_overflow, run_qc, write_report
from render_engine import IncompleteRender, render_all, render_frames
from rl_feedback import guidance_and_genre, record_upload, refresh_from_analytics, rl_settings
from scene_planner import START_POSITIONS, build_render_plan, load_json, write_json
from physics_motion import choreograph, validate_motion, validate_smoothness, scene_changes
from camera_plan import camera_track, validate_camera
from sound_engine import prepare_audio
from video_editor import combine, make_thumbnail
from youtube_publisher import publish_video

import cast as series_cast
import library
VOICE_PROFILE_BY_CHARACTER = dict(series_cast.VOICE_PROFILES)

def log(stage: str, message: str) -> None:
    print(f"[{stage}] {message}", flush=True)

def _path(raw: str | Path) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path

def _env_true(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}

def _youtube_enabled(args, settings) -> bool:
    return bool(args.publish_youtube or _env_true("YOUTUBE_PUBLISH") or (settings.get("youtube") or {}).get("enabled"))

def _load_history(work_dir: Path) -> list[str]:
    titles: list[str] = []
    for p in (work_dir / "story_history.json", PROJECT_ROOT / "data" / "rl_history.json"):
        if not p.exists():
            continue
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            entries = loaded.get("uploads", loaded) if isinstance(loaded, dict) else loaded
            for i in entries if isinstance(entries, list) else []:
                if isinstance(i, dict) and i.get("title") and str(i["title"]) not in titles:
                    titles.append(str(i["title"]))
        except Exception:
            pass
    return titles

def _append_history(work_dir: Path, story: dict) -> None:
    p = work_dir / "story_history.json"
    history = []
    if p.exists():
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                history = [i for i in loaded if isinstance(i, dict)]
        except Exception:
            history = []
    history.append({"title": story.get("title"), "genre": story.get("genre")})
    p.write_text(json.dumps(history, indent=2), encoding="utf-8")

def build_dialogue_timeline(story: dict, work_dir: Path) -> dict:
    profiles = load_voice_profiles(PROJECT_ROOT / "config" / "voices.json")
    audio_dir = work_dir / "dialogue"
    timeline = []
    prev_end = 0.0
    index = 0
    for scene in story["scenes"]:
        for line in scene.get("dialogue", []):
            speaker = line["speaker"]
            spec_voice = next(((c.get("spec") or {}).get("voice") for c in story.get("characters", []) if c.get("id") == speaker), None)
            profile = profiles.get(spec_voice or VOICE_PROFILE_BY_CHARACTER.get(speaker, "narrator")) or profiles.get("narrator") or {"voice": "en-US-GuyNeural"}
            stem = f"{scene['id']}_{index:02d}_{speaker}"
            audio_path, engine, _settings = synthesize_line(str(line["text"]), profile, str(line.get("emotion") or "neutral"), audio_dir, stem)
            duration = probe_duration(audio_path)
            start = max(float(line["start"]), prev_end + 0.2)
            timeline.append({"speaker": speaker, "text": line["text"], "emotion": line.get("emotion") or "neutral",
                             "start": round(start, 3), "duration": round(duration, 3),
                             "file": str(audio_path), "engine": engine})
            prev_end = start + duration
            index += 1
    return {"timeline": timeline}


def physics_check(plan: dict, audio_timeline: dict) -> dict:
    """Simulate the exact choreography the renderer will use and check it obeys physics."""
    story = plan["story"]
    humans = [c for c in story["characters"] if c["id"] != "dog"]
    scales = {c["id"]: series_cast.scale_of(c["id"]) for c in humans}
    positions = {c["id"]: START_POSITIONS.get(c["id"], (-6.0 - 0.4 * i, 0.3 * ((i % 3) - 1)))
                 for i, c in enumerate(story["characters"])}
    with_chest = any(a.get("action") == "unlock" for s in plan["shots"] for a in s.get("actions", []))
    chor = choreograph(story, plan["shots"], audio_timeline, scales, positions, with_chest)
    duration = float(plan["duration_seconds"])
    report = validate_motion(chor["motions"], duration)
    # Smoothness: no joint may pop or jerk, and the camera must glide inside every shot.
    smooth = validate_smoothness(chor["motions"], duration)
    video = plan.get("video", {})
    cam = validate_camera(camera_track(plan["shots"], chor["motions"],
                                       int(video.get("width", 1080)), int(video.get("height", 1920))),
                          changes=scene_changes(plan["shots"]))
    report["max_acceleration"] = smooth["max_acceleration"]
    report["camera"] = {k: v for k, v in cam.items() if k != "violations"}
    report["violations"] = report["violations"] + smooth["violations"] + cam["violations"]
    report["passed"] = not report["violations"]
    return report

def prepare(args, settings, work_dir: Path) -> dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    catalog = scan_library(_path(settings.get("paths", {}).get("asset_library") or "assets/metadata/registry.json"))
    write_json(catalog, work_dir / "asset_catalog.json")
    if args.sample_story:      # the test cast is built in, not registered
        catalog["errors"] = [e for e in catalog.get("errors", []) if "character" not in e]
    if catalog.get("errors"):
        raise RuntimeError("3D asset registry has errors: " + "; ".join(catalog["errors"]))

    # A fresh prepare means a new story: drop leftovers from an older video so
    # --resume can never mix its frames or audio timeline into this one.
    (work_dir / "audio_timeline.json").unlink(missing_ok=True)
    shutil.rmtree(work_dir / "frames", ignore_errors=True)
    (work_dir / "render_progress.json").unlink(missing_ok=True)
    (work_dir / "published.json").unlink(missing_ok=True)

    # The story may only cast characters whose 3D models are in the library (the user's assets).
    pool, pool_reason = series_cast.story_pool(str(settings.get("story", {}).get("cast", "models")))
    log("cast", pool_reason)
    if not pool:
        raise RuntimeError("No characters yet: upload a character model to the private repo's Inbox/Characters/ "
                           "and let the Build models workflow finish, then run again.")
    catalog["characters"] = pool
    assets = library.story_assets()
    log("library", f"backgrounds: {', '.join(assets['environments'])}; objects: {', '.join(assets['objects'])}; "
                   f"set props: {', '.join(assets['props']) or 'none'}")
    write_json({"pool": pool, "reason": pool_reason, "assets": assets}, work_dir / "cast_pool.json")

    duration_seconds = int(args.duration_seconds) if args.duration_seconds is not None else 60
    generated = not (args.story_file or args.sample_story)
    attempts = 3 if generated else 1
    rl_guidance = None
    story_genre = args.genre
    if generated and rl_settings(settings)["enabled"] and not args.no_rl:
        rl_guidance, story_genre, rl_refresh = guidance_and_genre(settings, requested_genre=args.genre)
        log("rl", f"Analytics refresh: {rl_refresh}; story genre: {story_genre}")
        write_json({"refresh": rl_refresh, "genre": story_genre, "guidance": rl_guidance}, work_dir / "rl_guidance.json")
    for attempt in range(1, attempts + 1):
        if args.story_file:
            log("story", f"Loading story file {args.story_file}")
            story = load_story_file(_path(args.story_file))
        elif args.sample_story:
            log("story", "Loading sample 3D story for a local smoke test")
            story = load_story_file(PROJECT_ROOT / "tests" / "fixtures" / "sample_story.json")
        else:
            log("story", f"Generating {story_genre} 3D story with Groq (attempt {attempt}/{attempts})")
            story = generate_story(genre=story_genre, duration_seconds=duration_seconds, catalog=catalog,
                                   settings=settings, avoid_titles=_load_history(work_dir), rl_guidance=rl_guidance,
                                   pool=pool, assets=assets)
            log("cast", "Groq cast: " + ", ".join(c["id"] for c in story["characters"]))
        write_json(story, work_dir / "story.json")

        log("plan", "Building 3D shot plan")
        plan = build_render_plan(story, catalog, settings, target_duration=float(duration_seconds))
        write_json(plan, work_dir / "plan.json")

        log("dialogue", "Generating character voices")
        audio_timeline = build_dialogue_timeline(story, work_dir)
        # Catch dialogue that runs past the end now, before hours of rendering, not in final QC.
        overflow = dialogue_overflow(audio_timeline, float(plan["duration_seconds"]))
        physics = physics_check(plan, audio_timeline)
        write_json(physics, work_dir / "physics_report.json")
        log("physics", f"foot slide {physics['max_foot_slide_m']} m, min gap {physics['min_character_gap_m']} m, "
                       f"max speed {physics['max_speed_mps']} m/s, max turn {physics['max_turn_rate_rad_s']} rad/s")
        log("smooth", f"joint accel {physics['max_acceleration']}, camera {physics['camera']}")
        if not overflow and physics["passed"]:
            break
        message = (f"Dialogue runs {overflow}s past the {plan['duration_seconds']}s video" if overflow
                   else "Physics/smoothness check failed: " + "; ".join(physics["violations"]))
        if attempt < attempts:
            log("prepare", f"{message}; generating a new story")
            continue
        if generated:
            raise RuntimeError(f"{message} after {attempts} stories; not rendering")
        log("prepare", f"WARNING: {message}")
    if generated:
        _append_history(work_dir, story)
    log("audio", "Preparing music and sound effects")
    audio_manifest = prepare_audio(plan, work_dir=work_dir, settings=settings, allow_download=not args.no_download_audio)
    audio_timeline["music"] = audio_manifest["music"]
    write_json(audio_timeline, work_dir / "audio_timeline.json")
    write_json(audio_manifest, work_dir / "audio.json")
    scene_ids = [scene["id"] for scene in story.get("scenes", [])]
    write_json({"scene_ids": scene_ids}, work_dir / "scene_ids.json")
    return {"catalog": catalog, "story": story, "plan": plan, "audio_timeline": audio_timeline,
            "audio": audio_manifest, "scene_ids": scene_ids}

def combine_and_qc(args, settings, work_dir: Path, prepared: dict | None = None) -> dict[str, Any]:
    if prepared is None:
        plan = load_json(work_dir / "plan.json")
        audio_timeline = load_json(work_dir / "audio_timeline.json")
    else:
        plan = prepared["plan"]; audio_timeline = prepared["audio_timeline"]
    output_dir = _path(settings.get("paths", {}).get("output_dir") or "output")
    output_dir.mkdir(parents=True, exist_ok=True)
    slug = slugify(str(plan.get("title") or "cartoon3d"))
    final_video = _path(args.output) if args.output else output_dir / f"{slug}.mp4"
    log("video", f"Assembling 3D cartoon into {final_video}")
    combine(plan, audio_timeline, audio_timeline["music"], work_dir / "frames", final_video)
    make_thumbnail(plan, work_dir / "frames", Path(final_video).with_name("thumbnail.jpg"))

    log("qc", "Running quality checks")
    report = run_qc(plan, final_video=final_video, audio_timeline=audio_timeline)
    report["title"] = plan.get("title"); report["genre"] = plan.get("genre")
    write_report(report, output_dir / "production_report.json", output_dir / "production_report.md")
    write_report(report, work_dir / "production_report.json", work_dir / "production_report.md")
    if not report.get("passed"):
        raise RuntimeError(f"Quality control failed. See {output_dir / 'production_report.md'}")

    if args.upload_cloudinary:
        cloudinary_result = upload_video(final_video, public_id=f"cartoon-animation-automation/{slug}")
        write_json(cloudinary_result, output_dir / "cloudinary.json")
        report["cloudinary"] = cloudinary_result

    if rl_settings(settings)["enabled"] and not args.no_rl:
        try:
            report["rl_refresh"] = refresh_from_analytics(settings)
        except Exception as exc:
            report["rl_refresh"] = {"status": "refresh_failed", "error": str(exc)}

    youtube_result: dict[str, Any]
    if _youtube_enabled(args, settings):
        log("youtube", "Publishing finished video to YouTube")
        try:
            youtube_result = publish_video(final_video, plan=plan, settings=settings, privacy_override=args.youtube_privacy or None)
        except Exception as exc:
            youtube_result = {"status": "failed", "error": str(exc)}
            write_json(youtube_result, output_dir / "youtube_upload.json")
            raise RuntimeError(f"YouTube publishing failed: {exc}") from exc
        write_json(youtube_result, output_dir / "youtube_upload.json")
        report["youtube"] = youtube_result
        if rl_settings(settings)["enabled"] and not args.no_rl:
            rl_record = record_upload(plan, youtube_result, settings)
            if rl_record:
                report["rl_recorded_video_id"] = rl_record["video_id"]
        log("youtube", f"Uploaded {youtube_result.get('url')}")
    else:
        youtube_result = {"status": "skipped"}
        write_json(youtube_result, output_dir / "youtube_upload.json")
    write_report(report, output_dir / "production_report.json", output_dir / "production_report.md")
    # Marks the saved work as finished, so a later --resume starts a new story instead of redoing this one.
    write_json({"title": plan.get("title"), "youtube": youtube_result}, work_dir / "published.json")
    return {"final_video": str(final_video), "report": report, "youtube": youtube_result}

def main() -> int:
    parser = argparse.ArgumentParser(description="Run the automated 3D cartoon production pipeline")
    parser.add_argument("--genre", default="auto", choices=["auto", "comedy", "adventure", "mystery", "fantasy", "emotional", "educational"])
    parser.add_argument("--duration-minutes", type=int, default=1, choices=[1, 3, 5, 10])
    parser.add_argument("--duration-seconds", type=int, help="Override duration in seconds (mainly for smoke tests)")
    parser.add_argument("--story-file", help="Use a local story JSON instead of Groq")
    parser.add_argument("--sample-story", action="store_true", help="Smoke test: the test story and test cast in tests/fixtures/")
    parser.add_argument("--no-download-audio", action="store_true", help="Use synthesised local audio (default behaviour)")
    parser.add_argument("--prepare-only", action="store_true", help="Create story, plan and audio without rendering")
    parser.add_argument("--resume", action="store_true", help="Reuse an existing plan/audio in the work dir and render only missing frames")
    parser.add_argument("--render-scene", help="Render frames from an existing prepared plan")
    parser.add_argument("--combine-only", action="store_true", help="Assemble already rendered frames and run QC")
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--blender", default="")
    parser.add_argument("--work-dir", default="")
    parser.add_argument("--output", default="")
    parser.add_argument("--upload-cloudinary", action="store_true")
    parser.add_argument("--no-rl", action="store_true")
    parser.add_argument("--publish-youtube", action="store_true")
    parser.add_argument("--youtube-privacy", choices=["private", "unlisted", "public"], default="")
    args = parser.parse_args()
    # Honour short test renders (e.g. 20-second previews) instead of hard-coding 60s.
    if args.duration_seconds is not None:
        if args.duration_seconds < 1:
            parser.error("--duration-seconds must be at least 1")

    settings = load_json(PROJECT_ROOT / "config" / "settings.json")
    work_dir = _path(args.work_dir) if args.work_dir else _path(settings.get("paths", {}).get("work_dir") or "temp")
    if args.duration_seconds is not None:
        # Duration is consumed by prepare(); keep the selected value in args for that stage.
        pass
    work_dir.mkdir(parents=True, exist_ok=True)

    if args.render_scene:
        try:
            out = render_frames(work_dir / "plan.json", work_dir=work_dir, retries=args.retries, blender_binary=args.blender or None)
        except IncompleteRender as exc:
            print(json.dumps({"status": "incomplete", **exc.progress}, indent=2))
            return 75
        print(json.dumps({"frames_dir": str(out)}, indent=2))
        return 0
    if args.combine_only:
        result = combine_and_qc(args, settings, work_dir)
        print(json.dumps({"final_video": result["final_video"], "passed": result["report"]["passed"], "youtube": result.get("youtube")}, indent=2))
        return 0
    # Saved work whose frames were all rendered was finished by the run that rendered the last
    # frame (it was uploaded, or it failed its checks). Never assemble or upload it a second time.
    finished = (work_dir / "published.json").exists()
    if not finished and (work_dir / "render_progress.json").exists():
        finished = bool(load_json(work_dir / "render_progress.json").get("complete"))
    if args.resume and finished:
        log("resume", "Saved video is already finished; starting a new story")
    if (args.resume and not finished
            and (work_dir / "plan.json").exists() and (work_dir / "audio_timeline.json").exists()):
        log("resume", "Reusing existing plan and audio; rendering only missing frames")
        prepared = {"plan": load_json(work_dir / "plan.json"), "audio_timeline": load_json(work_dir / "audio_timeline.json"),
                    "scene_ids": [scene["id"] for scene in load_json(work_dir / "plan.json").get("story", {}).get("scenes", [])]}
    else:
        prepared = prepare(args, settings, work_dir)
    if args.prepare_only:
        print(json.dumps({"title": prepared["plan"]["title"], "scene_ids": prepared["scene_ids"],
                          "duration_seconds": prepared["plan"]["duration_seconds"]}, indent=2))
        return 0
    log("render", "Rendering 3D cartoon with Blender")
    try:
        render_all(work_dir / "plan.json", work_dir=work_dir, retries=args.retries, blender_binary=args.blender or None)
    except IncompleteRender as exc:
        log("render", f"Render budget reached at {exc.progress.get('percent')}%; progress saved for restart")
        print(json.dumps({"status": "incomplete", **exc.progress}, indent=2))
        return 75
    result = combine_and_qc(args, settings, work_dir, prepared=prepared)
    print(json.dumps({"final_video": result["final_video"], "passed": result["report"]["passed"],
                      "duration_seconds": result["report"].get("duration_seconds"), "youtube": result.get("youtube")}, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
