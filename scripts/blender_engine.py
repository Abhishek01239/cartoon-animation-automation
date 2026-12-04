#!/usr/bin/env python3
"""Blender (bpy) 3D cartoon renderer for cartoon-animation-automation.

Builds rigged 3D characters and the park environment, applies the shot plan
(cameras, actions, dialogue expressions and lip-sync) and renders continuous
frames. Run inside Blender via scripts/render_engine.py.
"""
from __future__ import annotations
import argparse, json, math, sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import bpy
from mathutils import Vector
from character_animation import (F, key_bone, key_obj, walk_cycle, idle, talk_gesture,
                                 point_at, bend_pickup, wave, set_expression, blink,
                                 lip_sync, move_along)

CHARACTERS = {
    "milo": {"name": "Milo", "height": 1.85, "skin": (1.0, 0.76, 0.58), "hair": (0.25, 0.12, 0.05),
             "top": (0.92, 0.12, 0.14), "bottom": (0.10, 0.28, 0.85), "shoes": (0.95, 0.95, 0.95), "girl": False},
    "mia": {"name": "Mia", "height": 1.78, "skin": (1.0, 0.78, 0.60), "hair": (0.10, 0.06, 0.04),
            "top": (1.0, 0.35, 0.55), "bottom": (0.15, 0.35, 0.90), "shoes": (1.0, 0.45, 0.65), "girl": True},
}
START_POSITIONS = {"milo": (-6.0, 0.0), "mia": (-6.8, 0.9)}
KEY_POS = (0.5, 0.2)

FPS = 30

def mat(name, rgb, rough=0.5, metal=0.0, emit=None, emit_strength=0.0):
    m = bpy.data.materials.new(name); m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    if emit:
        bsdf.inputs["Emission Color"].default_value = (*emit, 1)
        bsdf.inputs["Emission Strength"].default_value = emit_strength
    return m

def finish(o, material=None, smooth=True):
    if material: o.data.materials.append(material)
    if smooth:
        for p in o.data.polygons: p.use_smooth = True
    return o

def sphere(name, loc, scale, material):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=28, ring_count=14, location=loc)
    o = bpy.context.active_object; o.name = name; o.scale = scale
    return finish(o, material)

def box(name, loc, scale, material, rot=(0, 0, 0), bevel=0.02):
    bpy.ops.mesh.primitive_cube_add(location=loc, rotation=rot)
    o = bpy.context.active_object; o.name = name; o.scale = scale
    if bevel:
        mod = o.modifiers.new("soft", "BEVEL"); mod.width = bevel; mod.segments = 2
    return finish(o, material, smooth=False)

def cyl(name, loc, radius, depth, material, rot=(0, 0, 0), verts=20):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=radius, depth=depth, location=loc, rotation=rot)
    o = bpy.context.active_object; o.name = name
    return finish(o, material)

def cone(name, loc, r1, r2, depth, material, rot=(0, 0, 0), verts=20):
    bpy.ops.mesh.primitive_cone_add(vertices=verts, radius1=r1, radius2=r2, depth=depth, location=loc, rotation=rot)
    o = bpy.context.active_object; o.name = name
    return finish(o, material)

def torus(name, loc, major, minor, material, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_torus_add(major_radius=major, minor_radius=minor, major_segments=40, minor_segments=12, location=loc, rotation=rot)
    o = bpy.context.active_object; o.name = name
    return finish(o, material)

def empty(name, loc=(0, 0, 0)):
    o = bpy.data.objects.new(name, None); o.location = loc
    bpy.context.collection.objects.link(o)
    return o

def bone_parent(obj, arm, bone_name):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = arm
    arm.data.bones.active = arm.data.bones[bone_name]
    bpy.ops.object.parent_set(type="BONE", keep_transform=True)

def obj_parent(child, parent):
    bpy.ops.object.select_all(action="DESELECT")
    child.select_set(True)
    bpy.context.view_layer.objects.active = parent
    bpy.ops.object.parent_set(type="OBJECT", keep_transform=True)

BONES = [
    ("hips", (0, 0, 0.80), (0, 0, 0.98), None),
    ("spine", (0, 0, 0.98), (0, 0, 1.28), "hips"),
    ("head", (0, 0, 1.28), (0, 0, 1.58), "spine"),
    ("upper_arm.L", (0, 0.30, 1.24), (0, 0.38, 0.98), "spine"),
    ("forearm.L", (0, 0.38, 0.98), (0, 0.40, 0.72), "upper_arm.L"),
    ("upper_arm.R", (0, -0.30, 1.24), (0, -0.38, 0.98), "spine"),
    ("forearm.R", (0, -0.38, 0.98), (0, -0.40, 0.72), "upper_arm.R"),
    ("thigh.L", (0, 0.13, 0.80), (0, 0.14, 0.44), "hips"),
    ("shin.L", (0, 0.14, 0.44), (0, 0.14, 0.10), "thigh.L"),
    ("thigh.R", (0, -0.13, 0.80), (0, -0.14, 0.44), "hips"),
    ("shin.R", (0, -0.14, 0.44), (0, -0.14, 0.10), "thigh.R"),
]

def build_character(cid: str, spec: dict):
    skin = mat(cid + "_skin", spec["skin"], 0.5)
    hair = mat(cid + "_hair", spec["hair"], 0.6)
    top = mat(cid + "_top", spec["top"], 0.55)
    bottom = mat(cid + "_bottom", spec["bottom"], 0.55)
    shoes = mat(cid + "_shoes", spec["shoes"], 0.4)
    white = mat(cid + "_white", (0.98, 0.98, 0.98), 0.3)
    black = mat(cid + "_black", (0.03, 0.03, 0.05), 0.3)
    pink = mat(cid + "_cheek", (1.0, 0.55, 0.65), 0.5)

    arm_data = bpy.data.armatures.new(cid + "_rig")
    arm = bpy.data.objects.new(cid + "_rig", arm_data)
    bpy.context.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, head, tail, parent in BONES:
        b = arm_data.edit_bones.new(name)
        b.head = head; b.tail = tail
        if parent: b.parent = arm_data.edit_bones[parent]
    bpy.ops.object.mode_set(mode="OBJECT")

    parts = {}
    parts["torso"] = sphere(cid + "_torso", (0, 0, 1.06), (0.24, 0.30, 0.34), top)
    bone_parent(parts["torso"], arm, "spine")
    parts["hips"] = sphere(cid + "_hips", (0, 0, 0.78), (0.22, 0.26, 0.18), bottom)
    bone_parent(parts["hips"], arm, "hips")
    if spec["girl"]:
        skirt = cone(cid + "_skirt", (0, 0, 0.66), 0.34, 0.17, 0.38, bottom)
        bone_parent(skirt, arm, "hips")
    neck = cyl(cid + "_neck", (0, 0, 1.34), 0.07, 0.14, skin)
    bone_parent(neck, arm, "spine")
    head_mesh = sphere(cid + "_head", (0.02, 0, 1.54), (0.27, 0.26, 0.29), skin)
    bone_parent(head_mesh, arm, "head")
    hair_top = sphere(cid + "_hair", (-0.04, 0, 1.68), (0.27, 0.27, 0.19), hair)
    bone_parent(hair_top, arm, "head")
    if spec["girl"]:
        back = sphere(cid + "_hairback", (-0.19, 0, 1.40), (0.15, 0.23, 0.32), hair)
        bone_parent(back, arm, "head")
        for side, sy in (("L", 0.28), ("R", -0.28)):
            bun = sphere(cid + "_bun" + side, (-0.02, sy, 1.72), (0.12, 0.12, 0.12), hair)
            bone_parent(bun, arm, "head")
        bow = box(cid + "_bow", (0.05, 0, 1.80), (0.05, 0.11, 0.04), mat(cid + "_bow", (0.92, 0.1, 0.12), 0.4))
        bone_parent(bow, arm, "head")
    else:
        for i, (hx, hy, hz) in enumerate([(0.10, -0.10, 1.80), (0.12, 0.02, 1.84), (0.08, 0.13, 1.79)]):
            tuft = cone(cid + f"_tuft{i}", (hx, hy, hz), 0.09, 0.01, 0.20, hair, rot=(0, -0.3, 0))
            bone_parent(tuft, arm, "head")

    face = {}
    for side, sy in (("L", 0.10), ("R", -0.10)):
        eye = sphere(cid + "_eye" + side, (0.24, sy, 1.58), (0.05, 0.075, 0.09), white)
        obj_parent(eye, head_mesh); face[f"eye{side}"] = eye; face[f"eye{side}_scale"] = tuple(eye.scale)
        pupil = sphere(cid + "_pupil" + side, (0.275, sy, 1.58), (0.02, 0.035, 0.05), black)
        obj_parent(pupil, head_mesh)
        cheek = sphere(cid + "_cheek" + side, (0.22, sy * 1.7, 1.46), (0.02, 0.05, 0.03), pink)
        obj_parent(cheek, head_mesh)
        brow = box(cid + "_brow" + side, (0.25, sy, 1.70), (0.02, 0.085, 0.016), hair, bevel=0.005)
        obj_parent(brow, head_mesh); face[f"brow{side}"] = brow; face[f"brow{side}_base"] = tuple(brow.location)
    nose = sphere(cid + "_nose", (0.27, 0, 1.50), (0.035, 0.03, 0.035), skin)
    obj_parent(nose, head_mesh)
    mouth = sphere(cid + "_mouth", (0.245, 0, 1.42), (0.025, 0.07, 0.03), black)
    obj_parent(mouth, head_mesh); face["mouth"] = mouth; face["mouth_scale"] = tuple(mouth.scale)

    hands = {}
    for side, sy in (("L", 1), ("R", -1)):
        ua = cyl(cid + "_uarm" + side, (0, sy * 0.35, 1.11), 0.065, 0.28, top)
        bone_parent(ua, arm, f"upper_arm.{side}")
        fa = cyl(cid + "_farm" + side, (0, sy * 0.39, 0.85), 0.055, 0.27, skin)
        bone_parent(fa, arm, f"forearm.{side}")
        hand = sphere(cid + "_hand" + side, (0, sy * 0.40, 0.70), (0.075, 0.075, 0.075), skin)
        bone_parent(hand, arm, f"forearm.{side}"); hands[side] = hand
        th = cyl(cid + "_thigh" + side, (0, sy * 0.135, 0.62), 0.075, 0.38, bottom)
        bone_parent(th, arm, f"thigh.{side}")
        shin_mat = skin if spec["girl"] else bottom
        sh = cyl(cid + "_shin" + side, (0, sy * 0.14, 0.27), 0.06, 0.36, shin_mat)
        bone_parent(sh, arm, f"shin.{side}")
        shoe = box(cid + "_shoe" + side, (0.06, sy * 0.14, 0.05), (0.16, 0.09, 0.06), shoes)
        bone_parent(shoe, arm, f"shin.{side}")

    scale = spec["height"] / 1.85
    arm.scale = (scale, scale, scale)
    return {"arm": arm, "face": face, "hands": hands, "head_mesh": head_mesh}

def build_environment():
    green = mat("grass", (0.20, 0.62, 0.25), 0.8)
    dgreen = mat("tree_green", (0.09, 0.44, 0.17), 0.75)
    brown = mat("trunk", (0.36, 0.20, 0.10), 0.75)
    sand = mat("path", (0.92, 0.82, 0.60), 0.85)
    cream = mat("house", (0.98, 0.90, 0.72), 0.65)
    red = mat("roof", (0.85, 0.25, 0.20), 0.6)
    white = mat("cloud", (0.98, 0.98, 1.0), 0.9)
    gold = mat("gold", (1.0, 0.75, 0.15), 0.25, metal=0.4, emit=(1.0, 0.65, 0.1), emit_strength=0.5)
    darkwood = mat("chest", (0.42, 0.24, 0.10), 0.65)
    grey = mat("lamp", (0.35, 0.38, 0.42), 0.5)
    lamp_glow = mat("lamp_glow", (1.0, 0.9, 0.6), 0.3, emit=(1.0, 0.85, 0.5), emit_strength=1.2)

    bpy.ops.mesh.primitive_plane_add(size=44, location=(0, 4, 0))
    ground = bpy.context.active_object; ground.name = "Ground"; finish(ground, green, smooth=False)
    box("Path", (0, 0.45, 0.015), (9.0, 0.85, 0.015), sand, bevel=0)
    # house backdrop
    box("House", (-5.5, 6.5, 1.1), (1.6, 0.9, 1.1), cream)
    cone("Roof", (-5.5, 6.5, 2.7), 2.0, 0.1, 1.1, red, rot=(0, 0, math.radians(45)), verts=4)
    box("Door", (-5.5, 5.58, 0.55), (0.3, 0.04, 0.55), brown, bevel=0)
    for i, wx in enumerate((-6.3, -4.7)):
        box(f"Window{i}", (wx, 5.58, 1.35), (0.28, 0.04, 0.28), lamp_glow, bevel=0)
    # trees, bushes, fence, lamps, bench
    for i, (tx, ty, s) in enumerate([(-3.6, 3.2, 1.1), (3.4, 3.4, 1.2), (-6.5, 1.2, 0.9), (6.2, 1.6, 1.0), (0.5, 5.2, 1.3), (-1.8, 4.2, 0.8)]):
        cyl(f"Trunk{i}", (tx, ty, 0.7 * s), 0.14 * s, 1.4 * s, brown)
        sphere(f"Tree{i}", (tx, ty, 1.9 * s), (0.9 * s, 0.9 * s, 1.0 * s), dgreen)
        sphere(f"TreeTop{i}", (tx + 0.35 * s, ty, 2.5 * s), (0.55 * s, 0.55 * s, 0.6 * s), green)
    for i, (bx, by) in enumerate([(-2.2, 2.2), (2.0, 2.4), (-4.6, 2.6), (5.0, 2.8)]):
        sphere(f"Bush{i}", (bx, by, 0.35), (0.55, 0.5, 0.4), dgreen)
    for i in range(9):
        box(f"Fence{i}", (-6.4 + i * 1.6, 4.6, 0.35), (0.07, 0.05, 0.35), brown, bevel=0)
    box("FenceRail", (0, 4.6, 0.5), (6.6, 0.04, 0.06), brown, bevel=0)
    for i, lx in enumerate((-3.0, 2.6)):
        cyl(f"LampPost{i}", (lx, 1.9, 0.9), 0.05, 1.8, grey)
        sphere(f"LampBall{i}", (lx, 1.9, 1.9), (0.14, 0.14, 0.14), lamp_glow)
    box("BenchSeat", (4.6, 2.0, 0.45), (0.8, 0.25, 0.06), brown)
    box("BenchBack", (4.6, 2.22, 0.75), (0.8, 0.05, 0.25), brown)
    # flowers and grass tufts
    flower_mats = [mat("fl_pink", (1.0, 0.4, 0.6), 0.5), mat("fl_yellow", (1.0, 0.85, 0.2), 0.5), mat("fl_purple", (0.6, 0.4, 1.0), 0.5)]
    for i in range(26):
        fx = -7 + (i * 0.57) % 14; fy = -1.6 + (i * 0.83) % 3.2
        if abs(fy - 0.45) < 0.9: fy += 1.6
        sphere(f"Flower{i}", (fx, fy, 0.09), (0.07, 0.07, 0.07), flower_mats[i % 3])
    clouds = []
    for i, (cx, cy, cz) in enumerate([(-4, 7, 6.5), (2, 8, 7.2), (6, 6.5, 6.0)]):
        c = empty(f"Cloud{i}", (cx, cy, cz))
        for j, off in enumerate([(0, 0, 0), (0.7, 0, -0.1), (-0.7, 0, -0.05)]):
            s = sphere(f"Cloud{i}_{j}", (cx + off[0], cy + off[1], cz + off[2]), (0.8, 0.5, 0.35), white)
            obj_parent(s, c)
        clouds.append(c)
    # golden key on the path
    key = empty("KeyGround", (0.5, 0.2, 0.07))
    ring = torus("KeyRing", (0.5, 0.2, 0.07), 0.09, 0.022, gold); obj_parent(ring, key)
    shaft = cyl("KeyShaft", (0.68, 0.2, 0.07), 0.022, 0.24, gold, rot=(0, math.radians(90), 0)); obj_parent(shaft, key)
    tooth = box("KeyTooth", (0.76, 0.24, 0.07), (0.03, 0.05, 0.02), gold, bevel=0); obj_parent(tooth, key)
    sparkle = sphere("KeySparkle", (0.55, 0.2, 0.35), (0.05, 0.05, 0.05), mat("sparkle", (1, 0.9, 0.3), 0.2, emit=(1, 0.85, 0.2), emit_strength=2.5))
    # treasure chest
    chest = empty("Chest", (3.1, 0.5, 0))
    base = box("ChestBase", (3.1, 0.5, 0.26), (0.45, 0.30, 0.26), darkwood); obj_parent(base, chest)
    trim = box("ChestTrim", (3.1, 0.5, 0.50), (0.47, 0.32, 0.04), gold, bevel=0); obj_parent(trim, chest)
    lock = box("ChestLock", (3.1, 0.18, 0.42), (0.09, 0.03, 0.11), gold, bevel=0); obj_parent(lock, chest)
    lid_pivot = empty("ChestLidPivot", (3.1, 0.80, 0.52))
    lid = box("ChestLid", (3.1, 0.5, 0.62), (0.45, 0.30, 0.12), darkwood); obj_parent(lid, lid_pivot)
    coins = []
    for i in range(7):
        c = sphere(f"Coin{i}", (2.85 + (i % 3) * 0.22, 0.42 + (i // 3) * 0.16, 0.55), (0.09, 0.09, 0.05), gold)
        c["base_scale"] = (0.09, 0.09, 0.05)
        c.scale = (0.001, 0.001, 0.001); coins.append(c)
    stars = []
    for i in range(5):
        s = sphere(f"Star{i}", (3.1, 0.5, 0.7), (0.06, 0.06, 0.06), mat(f"star{i}", (1, 0.85, 0.2), 0.2, emit=(1, 0.8, 0.15), emit_strength=2.0))
        s["base_scale"] = (0.06, 0.06, 0.06)
        s.scale = (0.001, 0.001, 0.001); stars.append(s)
    butterflies = []
    for i, col in enumerate([(1.0, 0.5, 0.7), (0.4, 0.7, 1.0)]):
        b = empty(f"Butterfly{i}", (3.1, 0.5, 0.8))
        body = sphere(f"BBody{i}", (3.1, 0.5, 0.8), (0.03, 0.03, 0.08), mat(f"bb{i}", (0.1, 0.1, 0.1), 0.5)); obj_parent(body, b)
        wings = []
        for side, sy in (("L", 0.09), ("R", -0.09)):
            w = sphere(f"BWin{i}{side}", (3.1, 0.5 + sy, 0.85), (0.09, 0.07, 0.015), mat(f"bw{i}{side}", col, 0.4))
            obj_parent(w, b); wings.append(w)
        b.scale = (0.001, 0.001, 0.001)
        butterflies.append((b, wings))
    return {"key": key, "sparkle": sparkle, "lid_pivot": lid_pivot, "coins": coins, "stars": stars,
            "butterflies": butterflies, "clouds": clouds, "gold": gold}

def set_visibility(obj, visible: bool, seconds: float):
    for o in [obj, *obj.children_recursive]:
        o.hide_render = not visible; o.hide_viewport = not visible
        o.keyframe_insert("hide_render", frame=F(seconds))
        o.keyframe_insert("hide_viewport", frame=F(seconds))

def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--plan", required=True)
    p.add_argument("--audio", required=True)
    p.add_argument("--frames-dir", required=True)
    p.add_argument("--width", type=int, default=1920)
    p.add_argument("--height", type=int, default=1080)
    p.add_argument("--test", action="store_true")
    args = p.parse_args(argv)
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    audio = json.loads(Path(args.audio).read_text(encoding="utf-8"))
    story = plan["story"]; shots = plan["shots"]
    duration = float(story["duration_seconds"]); end_frame = F(duration)

    bpy.ops.object.select_all(action="SELECT"); bpy.ops.object.delete()
    scene = bpy.context.scene
    scene.frame_start = 1; scene.frame_end = end_frame; scene.render.fps = FPS
    try:
        scene.render.engine = "BLENDER_EEVEE_NEXT"
    except Exception:
        scene.render.engine = "BLENDER_EEVEE"
    eevee = getattr(scene, "eevee", None)
    if eevee is not None:
        for attr, val in {"taa_render_samples": 2, "taa_samples": 2, "use_soft_shadows": True, "use_bloom": False}.items():
            if hasattr(eevee, attr):
                try: setattr(eevee, attr, val)
                except Exception: pass
    scene.render.resolution_x = args.width; scene.render.resolution_y = args.height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "JPEG"; scene.render.image_settings.quality = 92
    frames_dir = Path(args.frames_dir); frames_dir.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(frames_dir / "frame_"); scene.render.use_file_extension = True
    world = bpy.data.worlds.new("World"); scene.world = world; world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.55, 0.78, 1.0, 1)
    world.node_tree.nodes["Background"].inputs[1].default_value = 0.55
    scene.view_settings.view_transform = "Standard"

    chars = {cid: build_character(cid, CHARACTERS[cid]) for cid in ("milo", "mia")}
    env = build_environment()
    milo, mia = chars["milo"], chars["mia"]

    sun_data = bpy.data.lights.new("Sun", "SUN"); sun_data.energy = 2.6; sun_data.angle = 0.35
    sun = bpy.data.objects.new("Sun", sun_data); sun.rotation_euler = (math.radians(48), 0, math.radians(-35))
    bpy.context.collection.objects.link(sun)
    area_data = bpy.data.lights.new("Key", "AREA"); area_data.energy = 180; area_data.shape = "DISK"; area_data.size = 5
    area = bpy.data.objects.new("Key", area_data); area.location = (-3, -5, 6); bpy.context.collection.objects.link(area)

    cam_data = bpy.data.cameras.new("Cam"); cam_data.lens = 36
    cam = bpy.data.objects.new("Cam", cam_data); bpy.context.collection.objects.link(cam); scene.camera = cam
    target = empty("CamTarget", (0, 0, 1.1))
    con = cam.constraints.new("TRACK_TO"); con.target = target; con.track_axis = "TRACK_NEGATIVE_Z"; con.up_axis = "UP_Y"
    prev_cam = None; prev_tgt = None
    for shot in shots:
        cam_pos = shot["camera"]["position"]; tgt = shot["camera"]["target"]
        start = float(shot["start"]); end = float(shot["end"])
        if prev_cam is not None:
            key_obj(cam, start - 1 / FPS, loc=tuple(prev_cam)); key_obj(target, start - 1 / FPS, loc=tuple(prev_tgt))
        key_obj(cam, start, loc=tuple(cam_pos)); key_obj(target, start, loc=tuple(tgt))
        end_pos = shot["camera"].get("move_to", cam_pos)
        key_obj(cam, end, loc=tuple(end_pos)); key_obj(target, end, loc=tuple(tgt))
        prev_cam, prev_tgt = end_pos, tgt

    # --- choreography (data-driven from the shot plan) ---
    positions = dict(START_POSITIONS)
    for cid, ch in chars.items():
        key_obj(ch["arm"], 0, loc=(positions[cid][0], positions[cid][1], 0), rot=(0, 0, 0))
    grab_time = None
    open_time = None
    sparkle_from = None
    pickup_intervals = []
    for shot in shots:
        s0 = float(shot["start"]); s1 = float(shot["end"])
        acted = set()
        for action in shot.get("actions", []):
            cid = action["character"]; ch = chars[cid]; kind = action["action"]
            acted.add(cid)
            if kind == "walk":
                frm = tuple(action.get("from") or positions[cid])
                to = tuple(action.get("to") or positions[cid])
                d = move_along(ch["arm"], [frm, to], s0, s1)
                walk_cycle(ch["arm"], s0, s1, d)
                facing = math.atan2(to[1] - frm[1], to[0] - frm[0])
                key_obj(ch["arm"], s0, rot=(0, 0, facing)); key_obj(ch["arm"], s1, rot=(0, 0, facing))
                positions[cid] = to
            elif kind == "point":
                if sparkle_from is None: sparkle_from = s0
                key_obj(ch["arm"], s0, rot=(0, 0, -1.15)); key_obj(ch["arm"], s1, rot=(0, 0, -1.15))
                point_at(ch["arm"], s0 + 0.3, s1 - 0.3)
            elif kind == "pick_up":
                if sparkle_from is None: sparkle_from = s0
                stand = (KEY_POS[0] - 0.5, KEY_POS[1] - 0.1)
                key_obj(ch["arm"], s0, loc=(positions[cid][0], positions[cid][1], 0), rot=(0, 0, -1.15))
                key_obj(ch["arm"], s0 + 0.8, loc=(stand[0], stand[1], 0), rot=(0, 0, 0))
                grab_time = s0 + (s1 - s0) * 0.55
                bend_pickup(ch["arm"], s0 + 0.8, grab_time, s1 - 0.3)
                pickup_intervals.append((cid, s0, s1))
                positions[cid] = stand
                key_obj(ch["arm"], s1, rot=(0, 0, -1.15))
            elif kind == "unlock":
                open_time = s0 + (s1 - s0) * 0.55
                key_obj(ch["arm"], s0, rot=(0, 0, 0)); key_obj(ch["arm"], s1, rot=(0, 0, -1.15))
                key_bone(ch["arm"], "upper_arm.R", s0 + 0.5, (0, 0, -1.2))
                key_bone(ch["arm"], "upper_arm.R", open_time, (0, 0, -1.2))
                key_bone(ch["arm"], "upper_arm.R", open_time + 0.6, (0, 0, -0.3))
            elif kind == "wave":
                key_obj(ch["arm"], s0, rot=(0, 0, -1.15)); key_obj(ch["arm"], s1, rot=(0, 0, -1.15))
                wave(ch["arm"], s0 + 0.2, s1)
            else:  # idle / talk / look
                key_obj(ch["arm"], s0, rot=(0, 0, -1.15)); key_obj(ch["arm"], s1, rot=(0, 0, -1.15))
                idle(ch["arm"], s0, s1)
        for cid, ch in chars.items():
            if cid not in acted:
                key_obj(ch["arm"], s0, rot=(0, 0, -1.15)); key_obj(ch["arm"], s1, rot=(0, 0, -1.15))
                idle(ch["arm"], s0, s1)
    for cid, ch in chars.items():
        key_obj(ch["arm"], duration, loc=(positions[cid][0], positions[cid][1], 0))

    # key pickup swap
    hand_key = empty("KeyHand", (0, 0, 0))
    ring = torus("KeyRingH", (0.1, -0.40, 0.62), 0.09, 0.022, env["gold"]); obj_parent(ring, hand_key)
    shaft = cyl("KeyShaftH", (0.28, -0.40, 0.62), 0.022, 0.24, env["gold"], rot=(0, math.radians(90), 0)); obj_parent(shaft, hand_key)
    obj_parent(hand_key, milo["hands"]["R"])
    if grab_time is not None:
        set_visibility(env["key"], True, 0); set_visibility(env["key"], True, grab_time); set_visibility(env["key"], False, grab_time + 0.05)
        set_visibility(hand_key, False, 0); set_visibility(hand_key, False, grab_time); set_visibility(hand_key, True, grab_time + 0.05)
    else:
        set_visibility(hand_key, False, 0)
    if sparkle_from is not None and grab_time is not None:
        t = sparkle_from
        while t < grab_time:
            key_obj(env["sparkle"], t, scale=(0.05, 0.05, 0.05))
            key_obj(env["sparkle"], t + 0.4, scale=(0.11, 0.11, 0.11))
            t += 1.2
        set_visibility(env["sparkle"], False, 0); set_visibility(env["sparkle"], True, sparkle_from)
        set_visibility(env["sparkle"], False, grab_time + 0.2)
    else:
        set_visibility(env["sparkle"], False, 0)
    # chest opens
    if open_time is not None:
        key_obj(env["lid_pivot"], open_time - 0.3, rot=(0, 0, 0))
        key_obj(env["lid_pivot"], open_time + 0.5, rot=(math.radians(-105), 0, 0))
        key_obj(env["lid_pivot"], duration, rot=(math.radians(-105), 0, 0))
        for c in env["coins"]:
            key_obj(c, open_time, scale=(0.001, 0.001, 0.001)); key_obj(c, open_time + 0.6, scale=tuple(c["base_scale"]))
        for i, s in enumerate(env["stars"]):
            key_obj(s, open_time, loc=(3.1, 0.5, 0.7), scale=(0.001, 0.001, 0.001))
            key_obj(s, open_time + 1.6, loc=(2.6 + i * 0.25, 0.3 + (i % 2) * 0.4, 1.6 + (i % 3) * 0.3), scale=tuple(s["base_scale"]))
            key_obj(s, duration, loc=(2.6 + i * 0.25, 0.3 + (i % 2) * 0.4, 2.0 + (i % 3) * 0.3), scale=tuple(s["base_scale"]))
        for i, (b, wings) in enumerate(env["butterflies"]):
            key_obj(b, open_time + 0.6, loc=(3.1, 0.5, 0.8), scale=(0.001, 0.001, 0.001))
            key_obj(b, open_time + 1.2, loc=(3.1, 0.5, 0.9), scale=(1, 1, 1))
            step = 0
            t = open_time + 1.2
            while t < duration:
                key_obj(b, t, loc=(3.1 + math.sin(step * 1.3 + i * 2) * 0.8, 0.5 + math.cos(step * 1.1 + i) * 0.5, 1.2 + 0.25 * math.sin(step * 2)))
                for w in wings:
                    key_obj(w, t, rot=(0, 0.5 * math.sin(step * 6), 0))
                step += 1; t += 0.55
    for i, c in enumerate(env["clouds"]):
        loc = tuple(c.location)
        key_obj(c, 0, loc=loc); key_obj(c, duration, loc=(loc[0] + 1.2 + i * 0.4, loc[1], loc[2]))

    # faces + lip sync
    lines_by_speaker = {"milo": [], "mia": []}
    for line in audio["timeline"]:
        lines_by_speaker[line["speaker"]].append(line)
    for cid, ch in chars.items():
        set_expression(ch["face"], "neutral", 0)
        blink(ch["face"], 0, duration)
        lip_sync(ch["face"], lines_by_speaker[cid])
    for line in audio["timeline"]:
        ch = chars[line["speaker"]]
        set_expression(ch["face"], line.get("emotion", "neutral"), float(line["start"]))
        in_pickup = any(cid == line["speaker"] and s0 <= float(line["start"]) <= s1 for cid, s0, s1 in pickup_intervals)
        if not in_pickup:
            talk_gesture(ch["arm"], float(line["start"]), float(line["start"]) + float(line["duration"]))
    if open_time is not None:
        set_expression(milo["face"], "happy", open_time + 0.3)
        set_expression(mia["face"], "happy", open_time + 0.3)

    bpy.context.view_layer.update()
    if args.test:
        for fr in (60, 210, 360, 540, 660, 750, 840):
            scene.frame_set(fr)
            scene.render.filepath = str(frames_dir / f"test_{fr:04d}.jpg")
            bpy.ops.render.render(write_still=True)
            print("test frame", fr)
        return 0
    scene.render.filepath = str(frames_dir / "frame_")
    bpy.ops.render.render(animation=True)
    print(json.dumps({"frames": end_frame, "fps": FPS, "frames_dir": str(frames_dir)}))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
