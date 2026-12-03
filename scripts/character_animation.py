"""Blender helpers for layered 2D character animation.

This module is imported only inside Blender.  Characters are built as image
planes in the XZ stage plane, parented to an Empty root.  Layered characters
animate arms, legs, head, expressions and mouth shapes around real pivots;
sprite-sequence characters cycle frames; single-sprite fallbacks still get
root squash, bob and lean rather than a plain translation.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import bpy

STAGE_WIDTH = 9.0
STAGE_HEIGHT = 16.0


def resolve_path(project_root: Path, raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else project_root / path


def load_image(path: Path):
    image = bpy.data.images.load(str(path), check_existing=True)
    image.alpha_mode = "STRAIGHT"
    return image


def make_image_material(name: str, image) -> bpy.types.Material:
    material = bpy.data.materials.new(name=name)
    material.use_nodes = True
    material.blend_method = "BLEND"
    material.shadow_method = "NONE"
    material.use_backface_culling = False
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    mix = nodes.new("ShaderNodeMixShader")
    transparent = nodes.new("ShaderNodeBsdfTransparent")
    emission = nodes.new("ShaderNodeEmission")
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.interpolation = "Linear"
    links.new(texture.outputs["Color"], emission.inputs["Color"])
    links.new(texture.outputs["Alpha"], mix.inputs["Fac"])
    links.new(transparent.outputs["BSDF"], mix.inputs[1])
    links.new(emission.outputs["Emission"], mix.inputs[2])
    links.new(mix.outputs["Shader"], output.inputs["Surface"])
    return material


def _uv_rect_for_fill(image_size: tuple[int, int], target_aspect: float) -> tuple[float, float, float, float]:
    width, height = image_size
    if width <= 0 or height <= 0:
        return (0.0, 0.0, 1.0, 1.0)
    image_aspect = width / height
    if image_aspect > target_aspect:
        visible = target_aspect / image_aspect
        left = (1.0 - visible) / 2.0
        return (left, 0.0, left + visible, 1.0)
    visible = image_aspect / target_aspect
    bottom = (1.0 - visible) / 2.0
    return (0.0, bottom, 1.0, bottom + visible)


def create_image_plane(
    name: str,
    image_path: Path,
    *,
    width: float,
    height: float,
    pivot_px: tuple[float, float] | None = None,
    image_size_px: tuple[int, int] | None = None,
    fill_aspect: bool = False,
):
    image = load_image(image_path)
    img_w, img_h = image_size_px or tuple(image.size)
    if pivot_px is None:
        pivot_px = (img_w / 2.0, img_h / 2.0)
    scale_x = width / max(1, img_w)
    scale_z = height / max(1, img_h)
    px, py = pivot_px
    # Vertices are ordered so the face normal points toward the camera at -Y.
    verts = [
        (-px * scale_x, 0.0, py * scale_z),
        (-px * scale_x, 0.0, (py - img_h) * scale_z),
        ((img_w - px) * scale_x, 0.0, (py - img_h) * scale_z),
        ((img_w - px) * scale_x, 0.0, py * scale_z),
    ]
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    mesh.from_pydata(verts, [], [(0, 1, 2, 3)])
    mesh.update()
    uv_layer = mesh.uv_layers.new(name="UVMap")
    if fill_aspect:
        u0, v0, u1, v1 = _uv_rect_for_fill((img_w, img_h), width / height)
    else:
        u0, v0, u1, v1 = (0.0, 0.0, 1.0, 1.0)
    uvs = [(u0, v1), (u0, v0), (u1, v0), (u1, v1)]
    for loop_index, uv in enumerate(uvs):
        uv_layer.data[loop_index].uv = uv
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(make_image_material(f"{name}Material", image))
    return obj


def keyframe(obj, data_path: str, frame: int) -> None:
    obj.keyframe_insert(data_path=data_path, frame=max(1, int(frame)))


def set_visibility(obj, visible: bool, frame: int) -> None:
    obj.hide_render = not visible
    obj.hide_viewport = not visible
    keyframe(obj, "hide_render", frame)
    keyframe(obj, "hide_viewport", frame)


def _visibility_runs(frames: list[tuple[int, str]], end_frame: int) -> dict[str, list[tuple[int, int]]]:
    """Convert [(frame, value)] to {value: [(start, end_exclusive)]}."""
    runs: dict[str, list[tuple[int, int]]] = {}
    if not frames:
        return runs
    frames = sorted(frames)
    current_value = frames[0][1]
    current_start = frames[0][0]
    for frame, value in frames[1:]:
        if value != current_value:
            runs.setdefault(current_value, []).append((current_start, frame))
            current_value = value
            current_start = frame
    runs.setdefault(current_value, []).append((current_start, end_frame + 1))
    return runs


def animate_visibility_from_timeline(objects: dict[str, Any], timeline: list[tuple[int, str]], end_frame: int, default: str) -> None:
    if not timeline:
        timeline = [(1, default)]
    if timeline[0][0] > 1:
        timeline = [(1, default)] + timeline
    runs = _visibility_runs(timeline, end_frame)
    all_boundaries = sorted({1, end_frame} | {frame for frame, _ in timeline})
    for name, obj in objects.items():
        # Start hidden unless this object owns frame 1.
        set_visibility(obj, any(start <= 1 < end for start, end in runs.get(name, [])), 1)
        for frame in all_boundaries:
            visible = any(start <= frame < end for start, end in runs.get(name, []))
            set_visibility(obj, visible, frame)
        set_visibility(obj, any(start <= end_frame < end for start, end in runs.get(name, [])), end_frame)


def _world_position(position: dict[str, Any], character_height: float) -> tuple[float, float]:
    x = (float(position.get("x", 0.5)) - 0.5) * STAGE_WIDTH
    z = -STAGE_HEIGHT / 2.0 + float(position.get("y", 0.08)) * STAGE_HEIGHT + character_height / 2.0
    return x, z


def _animate_root(root, scene_character: dict[str, Any], start_frame: int, end_frame: int, fps: int) -> None:
    action = scene_character.get("action") or "idle"
    position = scene_character.get("position") or {}
    base_x, base_z = root.location.x, root.location.z
    flip = bool(position.get("flip"))
    direction = -1.0 if flip else 1.0
    duration_frames = max(1, end_frame - start_frame)

    def set_root(frame: int, x: float, z: float, lean: float = 0.0, squash: float = 1.0) -> None:
        root.location.x = x
        root.location.z = z
        root.rotation_euler.y = lean
        base_scale = abs(root.scale.z) or 1.0
        root.scale.z = base_scale * squash
        keyframe(root, "location", frame)
        keyframe(root, "rotation_euler", frame)
        keyframe(root, "scale", frame)

    if action in {"walking", "running"}:
        travel = 1.25 if action == "walking" else 1.9
        cycle = 14 if action == "walking" else 9
        for frame in range(start_frame, end_frame + 1, 3):
            t = (frame - start_frame) / duration_frames
            bob = abs(math.sin(2 * math.pi * (frame - start_frame) / cycle)) * (0.07 if action == "walking" else 0.11)
            set_root(frame, base_x - direction * travel / 2 + direction * travel * t, base_z + bob, lean=direction * (0.03 if action == "walking" else 0.09))
    elif action == "jumping":
        mid = start_frame + duration_frames // 2
        set_root(start_frame, base_x, base_z, squash=0.92)
        set_root(mid, base_x, base_z + 0.95, squash=1.06)
        set_root(end_frame, base_x, base_z, squash=0.94)
    elif action == "fighting":
        for frame in range(start_frame, end_frame + 1, 6):
            phase = math.sin(2 * math.pi * (frame - start_frame) / 18)
            set_root(frame, base_x + direction * 0.12 * phase, base_z + 0.04 * abs(phase), lean=direction * 0.12 * phase)
    elif action == "floating":
        for frame in range(start_frame, end_frame + 1, 4):
            bob = math.sin(2 * math.pi * (frame - start_frame) / max(20, fps)) * 0.22
            set_root(frame, base_x, base_z + bob, lean=math.sin(2 * math.pi * (frame - start_frame) / 50) * 0.04)
    elif action == "sitting":
        set_root(start_frame, base_x, base_z - 0.72)
        set_root(end_frame, base_x, base_z - 0.72)
    elif action == "sleeping":
        for frame in range(start_frame, end_frame + 1, 10):
            set_root(frame, base_x, base_z - 0.55 + math.sin(2 * math.pi * (frame - start_frame) / 60) * 0.03, lean=0.08)
    else:  # talking and idle
        for frame in range(start_frame, end_frame + 1, 5):
            bob = math.sin(2 * math.pi * (frame - start_frame) / 24) * (0.045 if action == "talking" else 0.025)
            set_root(frame, base_x, base_z + bob, lean=math.sin(2 * math.pi * (frame - start_frame) / 36) * 0.025)


def _animate_limbs(parts: dict[str, Any], action: str, start_frame: int, end_frame: int) -> None:
    def rotate(name: str, frame: int, angle: float) -> None:
        obj = parts.get(name)
        if obj:
            obj.rotation_euler.y = angle
            keyframe(obj, "rotation_euler", frame)

    if action in {"walking", "running"}:
        cycle = 14 if action == "walking" else 9
        amplitude = 0.52 if action == "walking" else 0.78
        for frame in range(start_frame, end_frame + 1, 3):
            phase = math.sin(2 * math.pi * (frame - start_frame) / cycle)
            rotate("leg_left", frame, amplitude * phase)
            rotate("leg_right", frame, -amplitude * phase)
            rotate("arm_left", frame, -amplitude * 0.72 * phase)
            rotate("arm_right", frame, amplitude * 0.72 * phase)
            rotate("head", frame, 0.05 * phase)
    elif action == "jumping":
        mid = start_frame + (end_frame - start_frame) // 2
        for name, start_angle, mid_angle in [
            ("arm_left", 0.1, -2.35),
            ("arm_right", -0.1, 2.35),
            ("leg_left", 0.0, 0.65),
            ("leg_right", 0.0, -0.65),
        ]:
            rotate(name, start_frame, start_angle)
            rotate(name, mid, mid_angle)
            rotate(name, end_frame, start_angle)
    elif action == "talking":
        for frame in range(start_frame, end_frame + 1, 5):
            phase = math.sin(2 * math.pi * (frame - start_frame) / 22)
            rotate("arm_right", frame, -0.55 + 0.38 * phase)
            rotate("arm_left", frame, 0.16 * phase)
            rotate("head", frame, 0.06 * phase)
    elif action == "fighting":
        for frame in range(start_frame, end_frame + 1, 4):
            phase = math.sin(2 * math.pi * (frame - start_frame) / 16)
            rotate("arm_right", frame, -1.25 + 0.75 * phase)
            rotate("arm_left", frame, 0.45 - 0.3 * phase)
            rotate("leg_left", frame, 0.25 * phase)
            rotate("leg_right", frame, -0.25 * phase)
    elif action == "sitting":
        rotate("leg_left", start_frame, 1.25)
        rotate("leg_right", start_frame, 1.25)
        rotate("arm_left", start_frame, 0.25)
        rotate("arm_right", start_frame, -0.25)
    elif action == "sleeping":
        rotate("head", start_frame, 0.22)
        rotate("arm_left", start_frame, 0.35)
        rotate("arm_right", start_frame, -0.35)
    elif action == "floating":
        for frame in range(start_frame, end_frame + 1, 6):
            phase = math.sin(2 * math.pi * (frame - start_frame) / 34)
            rotate("arm_left", frame, 0.35 * phase)
            rotate("arm_right", frame, -0.35 * phase)
            rotate("leg_left", frame, 0.12 * phase)
            rotate("leg_right", frame, -0.12 * phase)
    else:
        for frame in range(start_frame, end_frame + 1, 8):
            phase = math.sin(2 * math.pi * (frame - start_frame) / 40)
            rotate("arm_left", frame, 0.08 * phase)
            rotate("arm_right", frame, -0.08 * phase)
            rotate("head", frame, 0.03 * phase)


def _expression_timeline(scene: dict[str, Any], character_id: str, default_expression: str, fps: int) -> list[tuple[int, str]]:
    timeline: list[tuple[int, str]] = [(1, default_expression)]
    for line in scene.get("dialogue") or []:
        if line.get("speaker") != character_id:
            continue
        start = int(round(float(line.get("start_seconds") or line.get("estimated_start_seconds") or 0) * fps)) + 1
        end = int(round(float(line.get("end_seconds") or (float(line.get("estimated_start_seconds") or 0) + float(line.get("estimated_duration_seconds") or 1))) * fps)) + 1
        timeline.append((max(1, start), str(line.get("emotion") or default_expression)))
        timeline.append((max(start + 1, end), default_expression))
    return sorted(timeline)


def _mouth_timeline(scene: dict[str, Any], character_id: str, lip_sync: dict[str, Any], fps: int, end_frame: int) -> list[tuple[int, str]]:
    scene_lip = (lip_sync.get(scene["id"]) or {}).get(character_id) or []
    if scene_lip:
        timeline = [(1, "closed")]
        for item in scene_lip:
            timeline.append((int(item.get("frame") or 0) + 1, str(item.get("shape") or "closed")))
        timeline.append((end_frame, "closed"))
        return sorted(timeline)
    timeline = [(1, "closed")]
    for line in scene.get("dialogue") or []:
        if line.get("speaker") != character_id:
            continue
        start_s = float(line.get("start_seconds") or line.get("estimated_start_seconds") or 0)
        end_s = float(line.get("end_seconds") or (start_s + float(line.get("estimated_duration_seconds") or 1)))
        frame = int(round(start_s * fps)) + 1
        end = int(round(end_s * fps)) + 1
        toggle = False
        while frame <= end:
            timeline.append((frame, "open" if toggle else "small"))
            toggle = not toggle
            frame += 3
        timeline.append((min(end_frame, end + 1), "closed"))
    return sorted(timeline)


def build_character(
    *,
    project_root: Path,
    scene: dict[str, Any],
    scene_character: dict[str, Any],
    character_asset: dict[str, Any],
    fps: int,
    end_frame: int,
    lip_sync: dict[str, Any],
):
    character_id = scene_character["character_id"]
    position = scene_character.get("position") or {}
    pos_scale = float(position.get("scale") or 1.0)
    base_height = float(character_asset.get("height_world") or 5.2)
    effective_height = base_height * pos_scale
    root_x, root_z = _world_position(position, effective_height)
    root = bpy.data.objects.new(f"{character_id}_root", None)
    bpy.context.collection.objects.link(root)
    root.location = (root_x, -0.45 - float(scene_character.get("z_order") or 0) * 0.08, root_z)
    root.scale = (-pos_scale if position.get("flip") else pos_scale, pos_scale, pos_scale)

    parts_meta = character_asset.get("parts") or {}
    canvas = character_asset.get("canvas") or {"width": 600, "height": 800}
    canvas_w = float(canvas.get("width") or 600)
    canvas_h = float(canvas.get("height") or 800)
    px_scale = base_height / canvas_h

    part_objects: dict[str, Any] = {}
    if isinstance(parts_meta, dict) and parts_meta:
        for part_name, part in parts_meta.items():
            if not isinstance(part, dict) or not part.get("path"):
                continue
            path = resolve_path(project_root, str(part["path"]))
            if not path.exists():
                continue
            width_px = float(part.get("width") or canvas_w)
            height_px = float(part.get("height") or canvas_h)
            pivot = part.get("pivot") or [width_px / 2, height_px / 2]
            anchor = part.get("anchor") or [canvas_w / 2, canvas_h / 2]
            obj = create_image_plane(
                f"{character_id}_{part_name}",
                path,
                width=width_px * px_scale,
                height=height_px * px_scale,
                pivot_px=(float(pivot[0]), float(pivot[1])),
                image_size_px=(int(width_px), int(height_px)),
            )
            obj.parent = root
            obj.location = (
                (float(anchor[0]) - canvas_w / 2.0) * px_scale,
                -float(part.get("z") or 0) * 0.05,
                (canvas_h / 2.0 - float(anchor[1])) * px_scale,
            )
            part_objects[part_name] = obj
    elif character_asset.get("frames"):
        frames_by_action = character_asset.get("frames") or {}
        frame_paths = frames_by_action.get(scene_character.get("action")) or next(iter(frames_by_action.values()), [])
        frame_objects: dict[str, Any] = {}
        for index, frame_path in enumerate(frame_paths):
            path = resolve_path(project_root, str(frame_path))
            if not path.exists():
                continue
            image = load_image(path)
            aspect = image.size[0] / max(1, image.size[1])
            obj = create_image_plane(
                f"{character_id}_frame_{index:03d}",
                path,
                width=base_height * aspect,
                height=base_height,
                pivot_px=(image.size[0] / 2, image.size[1]),
                image_size_px=tuple(image.size),
            )
            obj.parent = root
            obj.location = (0, 0, -base_height / 2)
            frame_objects[str(index)] = obj
        if frame_objects:
            timeline: list[tuple[int, str]] = []
            frame_hold = max(2, fps // 8)
            keys = list(frame_objects.keys())
            frame = 1
            index = 0
            while frame <= end_frame:
                timeline.append((frame, keys[index % len(keys)]))
                frame += frame_hold
                index += 1
            animate_visibility_from_timeline(frame_objects, timeline, end_frame, keys[0])
            part_objects.update(frame_objects)
    elif character_asset.get("sprite"):
        path = resolve_path(project_root, str(character_asset["sprite"]))
        if path.exists():
            image = load_image(path)
            aspect = image.size[0] / max(1, image.size[1])
            obj = create_image_plane(
                f"{character_id}_sprite",
                path,
                width=base_height * aspect,
                height=base_height,
                pivot_px=(image.size[0] / 2, image.size[1]),
                image_size_px=tuple(image.size),
            )
            obj.parent = root
            obj.location = (0, 0, -base_height / 2)
            part_objects["sprite"] = obj

    _animate_root(root, scene_character, 1, end_frame, fps)
    _animate_limbs(part_objects, scene_character.get("action") or "idle", 1, end_frame)

    expressions = character_asset.get("expressions") or {}
    if isinstance(expressions, dict) and expressions:
        expression_objects = {expr: part_objects[key] for expr, key in expressions.items() if key in part_objects}
        if expression_objects:
            default_expression = scene_character.get("expression") or character_asset.get("default_expression") or "neutral"
            if default_expression not in expression_objects:
                default_expression = next(iter(expression_objects))
            timeline = _expression_timeline(scene, character_id, default_expression, fps)
            timeline = [(frame, expr if expr in expression_objects else default_expression) for frame, expr in timeline]
            animate_visibility_from_timeline(expression_objects, timeline, end_frame, default_expression)

    mouths = character_asset.get("mouths") or {}
    if isinstance(mouths, dict) and mouths:
        mouth_objects = {shape: part_objects[key] for shape, key in mouths.items() if key in part_objects}
        if mouth_objects:
            timeline = _mouth_timeline(scene, character_id, lip_sync, fps, end_frame)
            timeline = [(frame, shape if shape in mouth_objects else "closed") for frame, shape in timeline]
            animate_visibility_from_timeline(mouth_objects, timeline, end_frame, "closed")

    return root


def build_background(project_root: Path, background_asset: dict[str, Any]):
    path = resolve_path(project_root, str(background_asset["path"]))
    obj = create_image_plane(
        "background",
        path,
        # Oversize the background so push-ins and pans never reveal the world
        # colour at the frame edge.
        width=STAGE_WIDTH * 1.2,
        height=STAGE_HEIGHT * 1.2,
        fill_aspect=True,
    )
    obj.location = (0, 0, 0)
    return obj


def build_object_or_effect(project_root: Path, item: dict[str, Any], name: str, fps: int, end_frame: int, *, is_effect: bool = False):
    asset = item.get("asset") or {}
    if not asset.get("path"):
        return None
    path = resolve_path(project_root, str(asset["path"]))
    if not path.exists():
        return None
    image = load_image(path)
    aspect = image.size[0] / max(1, image.size[1])
    position = item.get("position") or {"x": 0.5, "y": 0.4, "scale": 1.0}
    width = (2.4 if is_effect else 1.7) * float(position.get("scale") or 1.0)
    height = width / max(0.05, aspect)
    obj = create_image_plane(name, path, width=width, height=height, image_size_px=tuple(image.size))
    x = (float(position.get("x", 0.5)) - 0.5) * STAGE_WIDTH
    z = -STAGE_HEIGHT / 2 + float(position.get("y", 0.4)) * STAGE_HEIGHT
    obj.location = (x, -0.85 if is_effect else -0.65, z)
    effect_type = item.get("type") or item.get("action") or ""
    if effect_type == "sparkle":
        for frame in range(1, end_frame + 1, 4):
            scale = 0.82 + 0.28 * abs(math.sin(2 * math.pi * frame / 18))
            obj.scale = (scale, scale, scale)
            obj.rotation_euler.y = math.sin(2 * math.pi * frame / 24) * 0.35
            keyframe(obj, "scale", frame)
            keyframe(obj, "rotation_euler", frame)
    elif effect_type == "rain":
        cycle = max(12, fps // 2)
        for frame in range(1, end_frame + 1, 3):
            obj.location.z = z + 0.8 - ((frame % cycle) / cycle) * 1.6
            keyframe(obj, "location", frame)
    elif effect_type == "whoosh":
        start = int(round(float(item.get("at_seconds") or 0) * fps)) + 1
        set_visibility(obj, False, 1)
        if start > 1:
            set_visibility(obj, False, start - 1)
        set_visibility(obj, True, start)
        obj.location.x = x - 1.2
        keyframe(obj, "location", start)
        obj.location.x = x + 1.2
        keyframe(obj, "location", min(end_frame, start + fps))
        set_visibility(obj, False, min(end_frame, start + fps + 1))
    return obj
