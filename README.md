# 3D Cartoon Animation Automation

Fully automated 3D cartoon production: Groq writes an original story as
structured JSON, the shot planner turns it into cinematic shots, Kokoro voices
the dialogue, Blender (Eevee) renders continuous 3D animation with rigged
characters, FFmpeg assembles the MP4, QC verifies it, and the video can publish
to YouTube with reinforcement-learning feedback from YouTube Analytics.

This system completely replaced the earlier 2D sprite pipeline. No 2D rendering
path remains.

## Pipeline

1. `scripts/groq_story.py` — Groq story JSON (validated; one correction retry)
2. `scripts/scene_planner.py` — story validation + cinematic shot/camera planning
3. `scripts/main.py` — controller: story -> plan -> dialogue -> music -> render -> QC -> publish
4. `scripts/dialogue_engine.py` — Kokoro-first voices (Edge TTS / Piper fallback)
5. `scripts/sound_engine.py` — synthesised music and sound effects
6. `scripts/blender_engine.py` — rigged 3D characters, park environment, procedural motion, expressions, lip-sync
7. `scripts/render_engine.py` — Blender Eevee frame rendering with retries
8. `scripts/video_editor.py` — FFmpeg assembly to 1920x1080 H.264/AAC MP4
9. `scripts/quality_control.py` — duration, black-frame, motion and audio checks
10. `scripts/rl_feedback.py` — Analytics learning loop for future stories
11. `scripts/youtube_publisher.py` — YouTube upload after QC passes

3D assets are tracked in `assets/metadata/registry.json` with explicit
statuses; only `READY_FOR_BLENDER` assets are used. A reference image is never
treated as a finished 3D model.

## Run locally

```bash
python3 -m pip install -r requirements.txt
python3 scripts/main.py --sample-story          # smoke test without Groq
GROQ_API_KEY=... python3 scripts/main.py --genre adventure --duration-minutes 1
```

Requires Blender and FFmpeg on PATH. Rendering uses Eevee at 1600x900 and
upscales to 1920x1080 on assembly; a GPU runner renders native 1080p faster.

## GitHub Actions

`.github/workflows/cartoon.yml` runs the full pipeline on `ubuntu-latest`.
Required secret: `GROQ_API_KEY`. Optional: `YOUTUBE_TOKEN_JSON` plus repository
variables `YOUTUBE_PUBLISH=true` and `YOUTUBE_PRIVACY_STATUS=public` for
scheduled public uploads. RL learning files are committed back after each run.
