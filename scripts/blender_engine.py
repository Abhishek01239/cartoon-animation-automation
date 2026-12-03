#!/usr/bin/env python3
"""Render one planned 2D cartoon scene with Blender in background mode.

Example:
    blender --background --factory-startup --python scripts/blender_engine.py -- \
        --plan temp/plan.json --scene-id scene_001 --frames-dir temp/frames/scene_001
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

# Blender does not automatically add the script directory in every invocation.
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import bpy  # noqa: E402

from character_animation import build_background, build_character, build_object_or_effect, keyframe  # noqa: E402


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser(description="Render one cartoon scene in Blender")
    parser.add_argument("--plan", required=True)
    parser.add_argument("--scene-id", required=True)
    parser.add_argument("--frames-dir", required=True)
    parser.add_argument("--lip-sync", default="")
    parser.add_argument("--project-root", default=str(PROJECT_ROOT))
    return parser.parse_args(argv)


def clear_scene() -> None:
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    for datablocks in (bpy.data.meshes, bpy.data.materials, bpy.data.images, bpy.data.cameras, bpy.data.lights):
        for block in list(datablocks):
            if block.users == 0:
                datablocks.remove(block)


def setup_world() -> None:
    world = bpy.context.scene.world or bpy.data.worlds.new("World")
    bpy.context.scene.world = world
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    if background:
        background.inputs[0].default_value = (0.04, 0.05, 0.09, 1.0)
        background.inputs[1].default_value = 1.0


def setup_camera(scene_plan: dict, fps: int, end_frame: int):
    camera_data = bpy.data.cameras.new("Camera")
    camera_data.type = "ORTHO"
    # For portrait renders Blender's AUTO sensor fit makes ortho_scale the
    # vertical view size, so the 9x16 stage needs a scale of 16.
    camera_data.ortho_scale = 16.0
    camera_data.clip_start = 0.1
    camera_data.clip_end = 100.0
    camera = bpy.data.objects.new("Camera", camera_data)
    bpy.context.collection.objects.link(camera)
    camera.location = (0, -10, 0)
    camera.rotation_euler = (math.pi / 2, 0, 0)
    bpy.context.scene.camera = camera

    movement = str((scene_plan.get("camera") or {}).get("movement") or "static")

    def set_camera(frame: int, x: float = 0.0, z: float = 0.0, scale: float = 16.0) -> None:
        camera.location.x = x
        camera.location.z = z
        camera_data.ortho_scale = scale
        keyframe(camera, "location", frame)
        camera_data.keyframe_insert(data_path="ortho_scale", frame=max(1, int(frame)))

    if movement == "push_in":
        set_camera(1, scale=17.2)
        set_camera(end_frame, scale=14.6)
    elif movement == "pan_left":
        set_camera(1, x=0.55)
        set_camera(end_frame, x=-0.55)
    elif movement == "pan_right":
        set_camera(1, x=-0.55)
        set_camera(end_frame, x=0.55)
    elif movement == "shake":
        for frame in range(1, end_frame + 1, 3):
            set_camera(frame, x=math.sin(frame * 1.7) * 0.08, z=math.cos(frame * 2.3) * 0.06, scale=16.3)
    else:
        set_camera(1)
        set_camera(end_frame)
    return camera


def setup_render(plan: dict, scene_plan: dict, frames_dir: Path) -> tuple[int, int]:
    scene = bpy.context.scene
    video = plan.get("video") or {}
    width = int(video.get("width") or 1080)
    height = int(video.get("height") or 1920)
    fps = int(video.get("fps") or 30)
    duration = float(scene_plan.get("duration_seconds") or 1)
    end_frame = max(1, int(round(duration * fps)))
    try:
        scene.render.engine = "BLENDER_EEVEE_NEXT"
    except Exception:
        scene.render.engine = "BLENDER_EEVEE"
    # Flat 2D emission planes do not need expensive Eevee sampling or effects.
    # Keeping samples at 1 makes headless GitHub-hosted runners practical.
    eevee = getattr(scene, "eevee", None)
    if eevee is not None:
        for attr, value in {
            "taa_render_samples": 1,
            "taa_samples": 1,
            "use_gtao": False,
            "use_bloom": False,
            "use_ssr": False,
            "use_motion_blur": False,
        }.items():
            if hasattr(eevee, attr):
                try:
                    setattr(eevee, attr, value)
                except Exception:
                    pass
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.fps = fps
    scene.render.fps_base = 1.0
    scene.frame_start = 1
    scene.frame_end = end_frame
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.compression = 0
    scene.render.use_persistent_data = True
    scene.render.film_transparent = False
    frames_dir.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(frames_dir / "frame_")
    scene.render.use_file_extension = True
    return fps, end_frame


def main() -> int:
    args = parse_args()
    project_root = Path(args.project_root).resolve()
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    scene_plan = next((s for s in plan.get("scenes", []) if s.get("id") == args.scene_id), None)
    if scene_plan is None:
        raise ValueError(f"Scene not found in plan: {args.scene_id}")
    lip_sync: dict = {}
    if args.lip_sync and Path(args.lip_sync).exists():
        lip_sync = json.loads(Path(args.lip_sync).read_text(encoding="utf-8"))
    elif isinstance(plan.get("lip_sync"), dict):
        lip_sync = plan["lip_sync"]

    clear_scene()
    setup_world()
    frames_dir = Path(args.frames_dir)
    fps, end_frame = setup_render(plan, scene_plan, frames_dir)
    setup_camera(scene_plan, fps, end_frame)
    build_background(project_root, scene_plan["background"])

    characters = plan.get("characters") or {}
    for scene_character in scene_plan.get("characters") or []:
        character = characters.get(scene_character["character_id"]) or {}
        asset = character.get("asset") or {}
        build_character(
            project_root=project_root,
            scene=scene_plan,
            scene_character=scene_character,
            character_asset=asset,
            fps=fps,
            end_frame=end_frame,
            lip_sync=lip_sync,
        )

    for index, obj in enumerate(scene_plan.get("objects") or []):
        build_object_or_effect(project_root, obj, f"object_{index:02d}", fps, end_frame, is_effect=False)
    for index, effect in enumerate(scene_plan.get("effects") or []):
        build_object_or_effect(project_root, effect, f"effect_{index:02d}", fps, end_frame, is_effect=True)

    bpy.context.view_layer.update()
    bpy.ops.render.render(animation=True)
    print(json.dumps({"scene_id": args.scene_id, "frames_dir": str(frames_dir), "end_frame": end_frame, "fps": fps}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
