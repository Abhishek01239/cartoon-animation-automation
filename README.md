# 3D Cartoon Animation Automation

Fully automated 3D cartoon production: Groq writes an original story as
structured JSON, the shot planner turns it into cinematic shots, Kokoro voices
the dialogue, Blender (Eevee) renders continuous 3D animation with rigged
characters, FFmpeg assembles a 60-second vertical Short (MP4), QC verifies it, and the video can publish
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
8. `scripts/video_editor.py` — FFmpeg assembly to 1080x1920 H.264/AAC MP4 with burned captions and loudness normalisation (-16 LUFS)
9. `scripts/quality_control.py` — duration, resolution, black-frame, motion (sampled across the video), audio and dialogue-fit checks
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

Requires Blender and FFmpeg on PATH. Rendering uses Eevee at 900x1600 and
upscales to 1080x1920 on assembly; a GPU runner renders native 1080p faster.

Run the tests with `python3 -m unittest discover -s tests`.

## GitHub Actions

`.github/workflows/cartoon.yml` runs the full pipeline on `ubuntu-latest`.
Required secret: `GROQ_API_KEY`; `YOUTUBE_TOKEN_JSON` for uploads.

A 60-second Short takes about 15 runs to render on a standard runner. Each run
renders until its time budget, saves frames to the Actions cache, and starts
the next run (exit code 75). Partial frames from a killed run are detected and
re-rendered. When the video is finished and uploaded, its cache is deleted and
the next Short starts with a new story. If a chain stops, the daily scheduled
run resumes the unfinished video instead of starting over.

Repository variables (all optional):

| Variable | Default | Meaning |
| --- | --- | --- |
| `YOUTUBE_PUBLISH` | `true` | Upload after QC passes |
| `YOUTUBE_PRIVACY_STATUS` | `public` | `public`, `unlisted` or `private` |
| `MAX_RESTARTS` | `30` | Restart runs allowed per video |

Each run uploads a `debug-<run id>` artifact (story, plan, audio timeline,
render progress, QC report). RL learning files are committed back after each
upload. `.github/workflows/tests.yml` runs the unit tests on every push.
