# Cartoon Animation Automation

A production-oriented, fully automated 2D cartoon pipeline. It generates an original structured story, plans scenes against an asset library, creates character voices, prepares verified music/SFX, renders layered 2D animation in Blender, mixes the final MP4 with FFmpeg, and writes a quality-control report.

The pipeline is designed for GitHub Actions: a prepare job creates the story/plan/audio, separate matrix jobs render scenes in parallel, and a combine job produces the final artifact. Separate jobs exchange files only through GitHub Actions artifacts.

## What is implemented

- **Asset manager** (`scripts/asset_manager.py`): scans `assets/ANIMATION_LIBRARY`, validates transparent PNGs, reads `character.json` sidecars, generates metadata, and selects characters/backgrounds/objects/effects by category and tags.
- **Sprite extractor** (`scripts/sprite_extractor.py`): grid, manual-crop and alpha-gap auto splitting; optional flat-background removal and alpha trimming. It does not assume every image contains multiple assets.
- **Starter assets** (`scripts/generate_starter_assets.py`): original layered assets generated in CI when the library is empty: 15 characters with pivots, expression overlays and mouth shapes, 15 backgrounds, 13 objects, 5 vehicles and 11 effects. Replace them with uploaded assets using the same conventions for higher visual quality.
- **Groq story generation** (`scripts/groq_story.py`): calls the Groq OpenAI-compatible chat API with `GROQ_API_KEY`, requests structured JSON, validates it, and retries once with a repair prompt if validation fails.
- **Scene planner** (`scripts/scene_planner.py`): validates story JSON, scales scene durations to 1/3/5/10 minutes, resolves assets, positions characters, derives effects, and writes a render plan.
- **Dialogue** (`scripts/dialogue_engine.py`): Edge TTS first with consistent character voice profiles and emotion adjustments; Piper fallback when `PIPER_MODEL` is configured. Dialogue timing can extend scenes so speech is not clipped.
- **Lip-sync** (`scripts/lip_sync.py`): converts dialogue audio amplitude into closed/small/open/wide mouth-shape timelines.
- **Sound** (`scripts/sound_engine.py`): searches Openverse audio and downloads only results whose licence is CC0 or public-domain mark (`pdm`) with a licence URL. Creator/source/licence metadata is stored, downloaded effects are trimmed/faded to their scene beats, and if no verified result fits it generates local project-owned WAV music/SFX instead of using unverified audio.
- **Blender animation** (`scripts/blender_engine.py`, `scripts/character_animation.py`): renders 1080×1920, 30 FPS PNG sequences in background mode. Layered characters animate limbs around pivots, expressions and mouth shapes switch by timeline, cameras push/pan/shake, and effects animate. Sprite sequences and single sprites are supported as fallbacks.
- **FFmpeg production** (`scripts/video_editor.py`): crossfades scenes, delays dialogue/SFX to the timeline, loops music under dialogue, loudness-normalizes, limits peaks, and encodes H.264/AAC MP4.
- **Quality control** (`scripts/quality_control.py`): checks missing assets, positions, scene format/duration, black/blank frames, silent dialogue, audio licences, final codec/resolution/FPS, loudness and duration sync. It writes JSON and Markdown production reports.
- **Cloudinary** (`scripts/cloudinary_upload.py`): optional signed upload when Cloudinary secrets are present; otherwise the GitHub artifact remains the delivery route.
- **YouTube publishing** (`scripts/youtube_publisher.py`): after QC passes, uploads the finished MP4 with the YouTube Data API v3 resumable-upload protocol using OAuth refresh-token credentials from environment variables. It writes `output/youtube_upload.json` with the video id/URL and never logs secret values.

## Repository layout

```text
cartoon-animation-automation/
  .github/workflows/cartoon.yml
  assets/ANIMATION_LIBRARY/
  config/settings.json
  config/voices.json
  config/sample_story.json
  scripts/main.py
  scripts/groq_story.py
  scripts/scene_planner.py
  scripts/asset_manager.py
  scripts/sprite_extractor.py
  scripts/blender_engine.py
  scripts/character_animation.py
  scripts/lip_sync.py
  scripts/dialogue_engine.py
  scripts/sound_engine.py
  scripts/render_engine.py
  scripts/video_editor.py
  scripts/quality_control.py
  scripts/generate_starter_assets.py
  scripts/cloudinary_upload.py
  scripts/youtube_publisher.py
  scripts/youtube_auth.py
  tests/test_pipeline.py
  requirements.txt
  requirements-piper.txt
```

## Local setup

Requirements: Python 3.12, Blender, FFmpeg and ffprobe.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/generate_starter_assets.py --if-empty
.venv/bin/python scripts/asset_manager.py
```

For the Piper fallback, install the optional dependency and download a voice model:

```bash
.venv/bin/pip install -r requirements-piper.txt
mkdir -p temp/piper
curl -L -o temp/piper/en_US-lessac-medium.onnx https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx
curl -L -o temp/piper/en_US-lessac-medium.onnx.json https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json
export PIPER_MODEL=$PWD/temp/piper/en_US-lessac-medium.onnx
```

Edge TTS is tried first. Some networks block Microsoft's speech endpoint; in that case the Piper fallback keeps the pipeline runnable. Piper uses one fallback voice model with pitch/rate processing per character, so Edge TTS remains the better route for distinct character voices.

## Run a smoke test

This uses the bundled sample story and does not need a Groq key:

```bash
.venv/bin/python scripts/main.py --sample-story --duration-seconds 12 --generate-starter-assets
```

Outputs:

- `output/the_key_under_the_moon_bench.mp4`
- `output/production_report.json`
- `output/production_report.md`

## Run with Groq

Set the key in your shell or GitHub Secrets. Never commit it.

```bash
export GROQ_API_KEY="..."
export GROQ_MODEL="llama-3.3-70b-versatile"
.venv/bin/python scripts/main.py --genre adventure --duration-minutes 1
```

Supported genres: comedy, adventure, mystery, horror, fantasy, emotional and educational. Supported production durations: 1, 3, 5 and 10 minutes. `--duration-seconds` exists for smoke tests.

Useful stage commands:

```bash
.venv/bin/python scripts/main.py --prepare-only --genre mystery --duration-minutes 3
.venv/bin/python scripts/render_engine.py --scene-id scene_001
.venv/bin/python scripts/main.py --combine-only
.venv/bin/python scripts/main.py --combine-only --publish-youtube --youtube-privacy private
.venv/bin/python -m unittest discover -s tests
```

## GitHub Actions setup

1. Push this repository to GitHub.
2. Add repository secret `GROQ_API_KEY`.
3. Optional: add repository variable `GROQ_MODEL` if you want a different Groq model.
4. Optional Cloudinary secrets: `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET`.
5. For YouTube publishing, add repository secret `YOUTUBE_TOKEN_JSON` (see below). Optional variables: `YOUTUBE_PUBLISH=true` for scheduled uploads and `YOUTUBE_PRIVACY_STATUS=public` if uploads should be public instead of private.
6. Run **Actions → Cartoon Animation Automation → Run workflow**. Choose genre and duration. Use `sample_story=true` for a no-Groq smoke test.

The workflow also runs weekly on Monday at 03:00 UTC. Scheduled runs need `GROQ_API_KEY`; without it they fail clearly rather than producing a fake story. Scheduled YouTube uploads happen only when `YOUTUBE_PUBLISH=true` and the YouTube secret is present.

## YouTube publishing setup

The publisher uploads only after the production QC report passes. It builds the title, description and tags from the story plan, uploads with the YouTube Data API v3 resumable protocol, and writes `output/youtube_upload.json`.

1. In Google Cloud, enable **YouTube Data API v3** and create a Desktop OAuth client.
2. Generate a token locally with the channel owner's sign-in:

```bash
.venv/bin/python scripts/youtube_auth.py --client-secret-file client_secret.json --out youtube_token.json
```

3. Add the contents of `youtube_token.json` as the GitHub repository secret `YOUTUBE_TOKEN_JSON`. Do not commit the token file.
4. Run the workflow with `publish_to_youtube=true`. Keep `youtube_privacy=private` for a test upload, or set `YOUTUBE_PRIVACY_STATUS=public` when you want public uploads.

Instead of `YOUTUBE_TOKEN_JSON`, the publisher also accepts `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` and `YOUTUBE_REFRESH_TOKEN` as separate secrets. If the OAuth consent screen is in Testing mode, refresh tokens expire after 7 days; publish the OAuth app to production for long-lived refresh tokens.

## Reinforcement-learning feedback

When RL is enabled in `config/settings.json`, every successful YouTube upload is recorded in `data/rl_history.json` with the story attributes that produced it: genre, characters, actions, opening action/background, expressions, camera moves, music mood, sound effects and duration bucket. On later runs the pipeline reads YouTube Analytics for uploads older than 72 hours, converts watched percentage, views, likes, comments, shares and subscribers gained into a reward, and updates `data/rl_state.json`.

Future Groq story prompts receive the learned preferences: proven attributes are favoured, weak attributes are avoided, and a 20% exploration rate keeps fresh variations in the mix. With workflow genre `auto`, RL also chooses the next genre. This is a bandit-style feedback loop over production choices; it does not retrain Groq or Blender and does not guarantee views.

For GitHub Actions persistence, the workflow must be allowed to commit `data/rl_history.json` and `data/rl_state.json` back to the repository after the combine job. The included workflow does this with `contents: write` permission.

Long videos are split into scene render jobs. A 10-minute video can still be expensive on GitHub-hosted runners because Blender renders every frame; keep scene counts reasonable and expect the matrix jobs to be the bottleneck.

## Adding your own assets

Place assets under `assets/ANIMATION_LIBRARY` using the existing folders. Transparent PNGs are required for characters, character animations, expressions, objects, vehicles and effects. Backgrounds should be 1080×1920 for vertical output; other aspects are centre-cropped by the Blender background plane.

For a layered character, create a folder such as `Characters/Boys/my_hero/` containing part PNGs and `character.json`:

```json
{
  "id": "my_hero",
  "name": "My Hero",
  "category": "Boys",
  "description": "Fixed visual description used for consistency",
  "tags": ["boy", "hero", "red"],
  "canvas": {"width": 600, "height": 800},
  "height_world": 5.2,
  "parts": {
    "body": {"path": "assets/ANIMATION_LIBRARY/Characters/Boys/my_hero/body.png", "pivot": [120, 140], "anchor": [300, 430], "z": 0.4, "width": 240, "height": 280},
    "head": {"path": "assets/ANIMATION_LIBRARY/Characters/Boys/my_hero/head.png", "pivot": [140, 140], "anchor": [300, 235], "z": 0.8, "width": 280, "height": 280},
    "arm_left": {"path": "assets/ANIMATION_LIBRARY/Characters/Boys/my_hero/arm_left.png", "pivot": [40, 22], "anchor": [205, 385], "z": 0.2, "width": 80, "height": 230},
    "arm_right": {"path": "assets/ANIMATION_LIBRARY/Characters/Boys/my_hero/arm_right.png", "pivot": [40, 22], "anchor": [395, 385], "z": 0.6, "width": 80, "height": 230},
    "leg_left": {"path": "assets/ANIMATION_LIBRARY/Characters/Boys/my_hero/leg_left.png", "pivot": [45, 18], "anchor": [265, 555], "z": 0.0, "width": 90, "height": 230},
    "leg_right": {"path": "assets/ANIMATION_LIBRARY/Characters/Boys/my_hero/leg_right.png", "pivot": [45, 18], "anchor": [335, 555], "z": 0.0, "width": 90, "height": 230}
  },
  "expressions": {"neutral": "expression_neutral", "happy": "expression_happy"},
  "mouths": {"closed": "mouth_closed", "small": "mouth_small", "open": "mouth_open", "wide": "mouth_wide"}
}
```

Pivots are pixel coordinates inside each part image. Anchors are pixel coordinates in the character canvas. Arms and legs should pivot at the shoulder/hip so walk, run, jump, talk and fight cycles rotate naturally.

Sprite sheets can be split with:

```bash
.venv/bin/python scripts/sprite_extractor.py sheet.png --out-dir assets/ANIMATION_LIBRARY/Character_Animations/Walking/hero --mode grid --rows 1 --cols 4
.venv/bin/python scripts/sprite_extractor.py sheet.png --out-dir temp/frames --mode manual --manual-json crops.json --remove-background
```

## Quality and limits

The engine is a real layered 2D animation system, not a slideshow: limbs rotate around pivots, roots bob/squash/lean, expressions and mouths switch on timelines, cameras move, and effects animate. Final visual quality still depends on the uploaded artwork. Simple starter assets produce simple cartoons; professional results need professional layered character art, clean transparent edges, consistent proportions and enough expression/mouth variants.

The QC report is the source of truth for a run. If QC fails, the pipeline exits non-zero and the report names the failed scene, asset, audio or format check. Failed Blender scenes are retried by the render engine before the run is declared failed.
