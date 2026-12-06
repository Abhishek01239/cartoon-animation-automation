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
import character_animation
import look_dev
from character_animation import (F, key_bone, key_obj, bake_face, move_along)
from physics_motion import (Motion, PERSONAL_SPACE, separate_target, detour_path, frame_of,
                            lerp_angle, wrap_angle, smoothstep, lerp, clamp_to_walk_area,
                            choreograph, REST_YAW, CHEST_POS, FADE_S)
from camera_plan import camera_track
from face_motion import face_plans

import cast as series_cast
import library
import vehicle_motion
LIB = library.load()

def cast_spec(cid: str) -> dict:
    """Builder spec for a recurring cast member (config/cast.json is the source of truth)."""
    c = series_cast.CHARACTERS[cid]; look = c["look"]
    style = look.get("hair_style", "short")
    girl = style in ("ponytail", "puffs", "long", "bun")
    spec = {"name": c["name"], "height": float(look["height"]),
            "skin": tuple(look["skin"]), "hair": tuple(look["hair"]), "top": tuple(look["top"]),
            "bottom": tuple(look["bottom"]), "shoes": tuple(look["shoes"]), "iris": tuple(look.get("eyes", (0.3, 0.17, 0.08))),
            "girl": girl}
    if style == "ponytail": spec["ponytail"] = True
    if style == "bald_sides": spec["bald"] = True
    if style == "long": spec["long_hair"] = True; spec["wavy"] = True
    if style == "curly": spec["curly"] = True
    for acc in look.get("accessories", []):
        spec[acc] = True
    return spec

CHARACTERS = {cid: cast_spec(cid) for cid in series_cast.CHARACTERS}
START_POSITIONS = dict(series_cast.START_POSITIONS)
KEY_POS = (0.5, 0.2)

FPS = 30

def mat(name, rgb, rough=0.5, metal=0.0, emit=None, emit_strength=0.0):
    m = bpy.data.materials.new(name); m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    if name.endswith("_skin"):
        try:
            bsdf.inputs["Subsurface Weight"].default_value = 0.25
            bsdf.inputs["Subsurface Radius"].default_value = (1.0, 0.45, 0.3)
        except Exception:
            pass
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

def capsule(name, loc, r_bottom, r_top, height, material, depth_scale=1.0):
    """Soft rounded body part (a subdivided tapered cylinder), e.g. a shirt or shorts."""
    bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=1.0, depth=height, location=loc)
    o = bpy.context.active_object; o.name = name
    for v in o.data.vertices:
        r = r_top if v.co.z > 0 else r_bottom
        v.co.x *= r * depth_scale; v.co.y *= r
    sub = o.modifiers.new("soft", "SUBSURF"); sub.levels = 2; sub.render_levels = 2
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
    ("foot.L", (0, 0.14, 0.10), (0.17, 0.14, 0.03), "shin.L"),
    ("foot.R", (0, -0.14, 0.10), (0.17, -0.14, 0.03), "shin.R"),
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
    iris_mat = mat(cid + "_iris", spec.get("iris", (0.30, 0.17, 0.08)), 0.2)

    arm_data = bpy.data.armatures.new(cid + "_rig")
    arm = bpy.data.objects.new(cid + "_rig", arm_data)
    bpy.context.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, head, tail, parent in BONES:
        b = arm_data.edit_bones.new(name)
        b.head = head; b.tail = tail
        if parent:
            b.parent = arm_data.edit_bones[parent]
            b.use_connect = name.startswith(("forearm", "shin"))
    bpy.ops.object.mode_set(mode="OBJECT")

    parts = {}
    parts["torso"] = capsule(cid + "_torso", (0, 0, 1.07), 0.20, 0.27, 0.40, top, depth_scale=0.78)
    bone_parent(parts["torso"], arm, "spine")
    parts["hips"] = capsule(cid + "_hips", (0, 0, 0.80), 0.25, 0.22, 0.22, bottom, depth_scale=0.8)
    bone_parent(parts["hips"], arm, "hips")
    if spec.get("skirt"):
        skirt = cone(cid + "_skirt", (0, 0, 0.66), 0.34, 0.17, 0.38, bottom)
        bone_parent(skirt, arm, "hips")
    # catalog outfit details
    accent = mat(cid + "_accent", (0.98, 0.98, 0.98), 0.4)
    collar = torus(cid + "_collar", (0.02, 0, 1.30), 0.13, 0.035, top, rot=(0, 0, 0))
    bone_parent(collar, arm, "spine")
    if spec.get("hoodie"):
        pocket = box(cid + "_pocket", (0.165, 0, 0.93), (0.02, 0.12, 0.075), top, bevel=0.01)
        bone_parent(pocket, arm, "spine")
        for side, sy in (("L", 0.05), ("R", -0.05)):
            string = cyl(cid + "_string" + side, (0.175, sy, 1.17), 0.01, 0.14, accent)
            bone_parent(string, arm, "spine")
    if spec.get("flower"):
        center = sphere(cid + "_flower_c", (0.245, 0, 1.12), (0.02, 0.035, 0.035), mat(cid + "_flc", (1.0, 0.85, 0.2), 0.4))
        bone_parent(center, arm, "spine")
        petal_mat = mat(cid + "_petal", (1.0, 0.95, 0.98), 0.4)
        for i in range(5):
            ang = i * 1.256
            petal = sphere(cid + f"_petal{i}", (0.245, 0.055 * math.cos(ang), 1.12 + 0.055 * math.sin(ang)), (0.015, 0.03, 0.03), petal_mat)
            bone_parent(petal, arm, "spine")
    if spec.get("vest") or spec.get("cardigan") or spec.get("coat"):
        for i, bz in enumerate((1.18, 1.04, 0.90)):
            btn = sphere(cid + f"_btn{i}", (0.24, 0, bz), (0.02, 0.025, 0.025), accent if not spec.get("coat") else mat(cid + "_btnm", (0.6, 0.6, 0.7), 0.3))
            bone_parent(btn, arm, "spine")
    if spec.get("vest"):
        shirt = box(cid + "_shirt", (0.20, 0, 1.08), (0.04, 0.10, 0.22), accent, bevel=0.01)
        bone_parent(shirt, arm, "spine")
    if spec.get("collar"):
        high = cone(cid + "_highcollar", (-0.03, 0, 1.34), 0.20, 0.13, 0.22, top)
        bone_parent(high, arm, "spine")
    neck = cyl(cid + "_neck", (0, 0, 1.34), 0.07, 0.14, skin)
    bone_parent(neck, arm, "spine")
    head_mesh = sphere(cid + "_head", (0.02, 0, 1.54), (0.27, 0.26, 0.29), skin)
    bone_parent(head_mesh, arm, "head")
    if spec.get("bald"):
        hair_top = sphere(cid + "_hair", (-0.10, 0, 1.56), (0.20, 0.26, 0.14), hair)   # fringe round the back only
    else:
        hair_top = sphere(cid + "_hair", (-0.04, 0, 1.68), (0.27, 0.27, 0.19), hair)
    bone_parent(hair_top, arm, "head")
    if spec.get("curly"):
        for i, (hx, hy, hz) in enumerate([(0.10, -0.14, 1.78), (0.14, -0.05, 1.84), (0.14, 0.06, 1.84), (0.10, 0.15, 1.78), (0.02, -0.18, 1.72), (0.02, 0.19, 1.72)]):
            curl = sphere(cid + f"_curl{i}", (hx, hy, hz), (0.085, 0.085, 0.085), hair)
            bone_parent(curl, arm, "head")
    if spec.get("bun"):
        bun_top = sphere(cid + "_buntop", (-0.05, 0, 1.86), (0.13, 0.13, 0.11), hair)
        bone_parent(bun_top, arm, "head")
    if spec.get("mustache") or spec.get("bald"):
        for side, sy in (("L", 0.24), ("R", -0.24)):
            puff = sphere(cid + "_sidehair" + side, (-0.02, sy, 1.66), (0.10, 0.08, 0.12), hair)
            bone_parent(puff, arm, "head")
    if spec.get("wavy"):
        for side, sy in (("L", 0.25), ("R", -0.25)):
            for j, wz in enumerate((1.55, 1.35, 1.15)):
                wave_s = sphere(cid + f"_wave{side}{j}", (-0.06 + 0.03 * (j % 2), sy, wz), (0.10, 0.09, 0.13), hair)
                bone_parent(wave_s, arm, "head")
    if spec.get("headband"):
        band = torus(cid + "_headband", (0.0, 0, 1.66), 0.25, 0.022, mat(cid + "_band", (1.0, 0.35, 0.55), 0.4), rot=(0, math.radians(90), 0))
        bone_parent(band, arm, "head")
    if spec["girl"]:
        back = sphere(cid + "_hairback", (-0.19, 0, 1.40), (0.15, 0.23, 0.32), hair)
        bone_parent(back, arm, "head")
        if spec.get("ponytail"):
            tie = sphere(cid + "_tie", (-0.25, 0, 1.70), (0.05, 0.06, 0.06), mat(cid + "_tiem", (0.95, 0.85, 0.2), 0.4))
            bone_parent(tie, arm, "head")
            tail = sphere(cid + "_ponytail", (-0.33, 0, 1.52), (0.09, 0.10, 0.22), hair)
            tail.rotation_euler = (0, -0.35, 0)
            bone_parent(tail, arm, "head")
        else:
            for side, sy in (("L", 0.28), ("R", -0.28)):
                bun = sphere(cid + "_bun" + side, (-0.02, sy, 1.72), (0.13, 0.13, 0.13), hair)
                bone_parent(bun, arm, "head")
    elif not spec.get("bald"):
        for i, (hx, hy, hz) in enumerate([(0.10, -0.10, 1.80), (0.12, 0.02, 1.84), (0.08, 0.13, 1.79)]):
            tuft = sphere(cid + f"_tuft{i}", (hx, hy, hz - 0.03), (0.12, 0.09, 0.07), hair)
            tuft.rotation_euler = (0, -0.5, 0.3 * (i - 1))
            bone_parent(tuft, arm, "head")

    face = {}
    for side, sy in (("L", 0.10), ("R", -0.10)):
        eye = sphere(cid + "_eye" + side, (0.235, sy, 1.58), (0.055, 0.08, 0.095), white)
        obj_parent(eye, head_mesh); face[f"eye{side}"] = eye; face[f"eye{side}_scale"] = tuple(eye.scale)
        iris = sphere(cid + "_iris" + side, (0.268, sy, 1.575), (0.02, 0.046, 0.058), iris_mat)
        obj_parent(iris, eye)          # children of the eye: they close with it when blinking
        pupil = sphere(cid + "_pupil" + side, (0.282, sy, 1.575), (0.012, 0.024, 0.032), black)
        obj_parent(pupil, eye)
        hl = sphere(cid + "_hl" + side, (0.29, sy - 0.016, 1.60), (0.006, 0.012, 0.012), white)
        obj_parent(hl, eye)
        if spec["girl"]:
            lash = box(cid + "_lash" + side, (0.26, sy + (0.06 if side == "L" else -0.06), 1.665), (0.015, 0.05, 0.012), black, bevel=0)
            obj_parent(lash, head_mesh)
        cheek = sphere(cid + "_cheek" + side, (0.22, sy * 1.7, 1.46), (0.02, 0.05, 0.03), pink)
        obj_parent(cheek, head_mesh)
        brow = box(cid + "_brow" + side, (0.25, sy, 1.70), (0.02, 0.085, 0.016), hair, bevel=0.005)
        obj_parent(brow, head_mesh); face[f"brow{side}"] = brow; face[f"brow{side}_base"] = tuple(brow.location)
    if spec.get("freckles"):
        fmat = mat(cid + "_freckle", tuple(c * 0.7 for c in spec["skin"]), 0.6)
        for i, (fy, fz) in enumerate([(0.14, 1.49), (0.17, 1.47), (0.12, 1.465), (-0.14, 1.49), (-0.17, 1.47), (-0.12, 1.465)]):
            fr = sphere(cid + f"_freckle{i}", (0.235, fy, fz), (0.004, 0.009, 0.009), fmat)
            obj_parent(fr, head_mesh)
    nose = sphere(cid + "_nose", (0.27, 0, 1.50), (0.035, 0.03, 0.035), skin)
    obj_parent(nose, head_mesh)
    for side, sy in (("L", 0.26), ("R", -0.26)):
        ear = sphere(cid + "_ear" + side, (0.0, sy, 1.52), (0.05, 0.03, 0.07), skin)
        obj_parent(ear, head_mesh)
    if spec.get("glasses"):
        for side, sy in (("L", 0.10), ("R", -0.10)):
            lens = torus(cid + "_lens" + side, (0.27, sy, 1.58), 0.085, 0.012, black, rot=(0, math.radians(90), 0))
            obj_parent(lens, head_mesh)
        bridge = box(cid + "_bridge", (0.27, 0, 1.60), (0.012, 0.05, 0.012), black, bevel=0)
        obj_parent(bridge, head_mesh)
    if spec.get("mustache"):
        mo = sphere(cid + "_mustache", (0.26, 0, 1.46), (0.03, 0.09, 0.025), hair)
        obj_parent(mo, head_mesh)
    if spec.get("long_hair"):
        lh = sphere(cid + "_longhair", (-0.20, 0, 1.25), (0.14, 0.24, 0.45), hair)
        bone_parent(lh, arm, "head")
    if spec.get("coat"):
        coat = cone(cid + "_coat", (0, 0, 0.85), 0.34, 0.24, 0.75, top)
        bone_parent(coat, arm, "hips")
    mouth = sphere(cid + "_mouth", (0.245, 0, 1.42), (0.025, 0.07, 0.03), mat(cid + "_mouthm", (0.32, 0.06, 0.07), 0.4))
    obj_parent(mouth, head_mesh); face["mouth"] = mouth; face["mouth_scale"] = tuple(mouth.scale)

    hands = {}
    for side, sy in (("L", 1), ("R", -1)):
        ua = sphere(cid + "_uarm" + side, (0, sy * 0.34, 1.11), (0.072, 0.072, 0.17), top)
        bone_parent(ua, arm, f"upper_arm.{side}")
        fa = sphere(cid + "_farm" + side, (0, sy * 0.39, 0.85), (0.058, 0.058, 0.16), skin)
        bone_parent(fa, arm, f"forearm.{side}")
        hand = sphere(cid + "_hand" + side, (0.01, sy * 0.40, 0.68), (0.06, 0.045, 0.075), skin)
        thumb = sphere(cid + "_thumb" + side, (0.055, sy * 0.385, 0.70), (0.022, 0.022, 0.04), skin)
        obj_parent(thumb, hand)
        bone_parent(hand, arm, f"forearm.{side}"); hands[side] = hand
        th = sphere(cid + "_thigh" + side, (0, sy * 0.135, 0.62), (0.09, 0.09, 0.22), bottom)
        bone_parent(th, arm, f"thigh.{side}")
        shin_mat = skin if spec.get("skirt") else bottom
        sh = sphere(cid + "_shin" + side, (0, sy * 0.14, 0.27), (0.072, 0.072, 0.2), shin_mat)
        bone_parent(sh, arm, f"shin.{side}")
        shoe = sphere(cid + "_shoe" + side, (0.07, sy * 0.14, 0.055), (0.17, 0.085, 0.065), shoes)
        bone_parent(shoe, arm, f"foot.{side}")
        sole = box(cid + "_sole" + side, (0.07, sy * 0.14, 0.012), (0.165, 0.08, 0.012), white, bevel=0.01)
        bone_parent(sole, arm, f"foot.{side}")
        # Joint caps keep elbows and knees closed when they bend (no gaps between limb parts).
        knee = sphere(cid + "_knee" + side, (0, sy * 0.14, 0.44), (0.068, 0.068, 0.068), shin_mat if spec.get("skirt") else bottom)
        bone_parent(knee, arm, f"shin.{side}")
        elbow = sphere(cid + "_elbow" + side, (0, sy * 0.38, 0.98), (0.058, 0.058, 0.058), top)
        bone_parent(elbow, arm, f"forearm.{side}")
        shoulder = sphere(cid + "_shoulder" + side, (0, sy * 0.30, 1.22), (0.08, 0.08, 0.08), top)
        bone_parent(shoulder, arm, f"upper_arm.{side}")

    if spec.get("cane"):
        cane = cyl(cid + "_cane", (0.10, -0.44, 0.35), 0.018, 0.70, mat(cid + "_cane_m", (0.35, 0.20, 0.10), 0.5))
        bone_parent(cane, arm, "forearm.R")
        handle = torus(cid + "_cane_h", (0.10, -0.44, 0.72), 0.05, 0.014, mat(cid + "_cane_m2", (0.35, 0.20, 0.10), 0.5), rot=(0, math.radians(90), 0))
        bone_parent(handle, arm, "forearm.R")
    scale = spec["height"] / 1.85
    arm.scale = (scale, scale, scale)
    # Children get a proportionally bigger head (cartoon kid proportions, not shrunken adults).
    head_boost = 1.0 + max(0.0, 1.75 - spec["height"]) * 0.75
    if head_boost > 1.01:
        arm.pose.bones["head"].scale = (head_boost, head_boost, head_boost)
    targets = rig_legs_ik(cid, arm)
    return {"arm": arm, "face": face, "hands": hands, "head_mesh": head_mesh, "scale": scale, "targets": targets}

def load_model_character(cid: str, spec: dict, path: str):
    """Append a character made by tools/import_character.py (rig + body + hand anchors)."""
    blend = Path(__file__).resolve().parent.parent / path
    with bpy.data.libraries.load(str(blend), link=False) as (src, dst):
        dst.objects = [n for n in src.objects if n.startswith(cid + "_")]
    for o in dst.objects:
        if o is not None:
            bpy.context.collection.objects.link(o)
    arm = bpy.data.objects[cid + "_rig"]; body = bpy.data.objects[cid + "_body"]
    rig_height = float(arm.get("rig_height", series_cast.RIG_HEIGHTS.get(cid, 1.85)))
    scale = spec["height"] / rig_height
    arm.scale = (scale, scale, scale)
    targets = rig_legs_ik(cid, arm)
    if arm.get("face_kind") == "parts":
        face = _parts_face(arm)
    elif arm.get("face_kind") == "shapekeys":
        face = {"kind": "shapekeys", "keys": {}}
        for ch, lst in json.loads(arm.get("face_keys", "{}")).items():
            blocks = []
            for on, kn in lst:
                o = bpy.data.objects.get(on)
                if o is not None and o.data.shape_keys and kn in o.data.shape_keys.key_blocks:
                    blocks.append(o.data.shape_keys.key_blocks[kn])
            if blocks:
                face["keys"][ch] = blocks
    elif arm.get("face_kind") == "none":
        face = {"kind": "none"}
    else:
        # painted faces: every material of this character with face controls (body skin, and
        # the eyelid shells tools/painted_face.py adds to single-mesh models)
        trees = []
        for o in dst.objects:
            if o is not None and o.type == "MESH":
                for m in o.data.materials:
                    if m and m.use_nodes and "blink" in m.node_tree.nodes and m.node_tree.nodes not in trees:
                        trees.append(m.node_tree.nodes)
        face = {"kind": "shader", "nodes": trees or [body.data.materials[0].node_tree.nodes]}
    hands = {s: bpy.data.objects.get(f"{cid}_hand.{s}") for s in ("L", "R")}
    return {"arm": arm, "face": face, "hands": hands, "head_mesh": body, "scale": scale, "targets": targets}


def _parts_face(arm):
    """Faces built from separate eye / jaw objects parented to the head bone."""
    from mathutils import Vector
    def rest_rot(o):
        bone = arm.data.bones[o.parent_bone] if o.parent_type == "BONE" else None
        r = o.matrix_basis.to_3x3()
        return (bone.matrix_local.to_3x3() @ r) if bone else r
    eyes, jaws = [], []
    for n in arm.get("face_eyes", []):
        o = bpy.data.objects.get(n)
        if o is None:
            continue
        up = rest_rot(o).normalized().inverted() @ Vector((0, 0, 1))      # rig "up" in the eye's own axes
        axis = max(range(3), key=lambda k: abs(up[k]))
        eyes.append((o, tuple(o.scale), axis))
    drop = float(arm.get("jaw_drop", 0.01))
    for n in arm.get("face_jaw", []):
        o = bpy.data.objects.get(n)
        if o is None:
            continue
        bone = arm.data.bones[o.parent_bone] if o.parent_type == "BONE" else None
        down = Vector((0, 0, -drop))
        if bone:
            down = bone.matrix_local.to_3x3().inverted() @ down
        jaws.append((o, tuple(o.location), tuple(down)))
    return {"kind": "parts", "eyes": eyes, "jaws": jaws}


def make_character(cid: str, spec: dict):
    model = series_cast.MODELS.get(cid)
    if model and (Path(__file__).resolve().parent.parent / model).exists():
        return load_model_character(cid, spec, model)
    if model:   # models are private (private_assets/ checkout); without it the built-in look is used
        print(f"[engine] WARNING: {cid}: model {model} not available (private assets not checked out); "
              f"using the built-in look", flush=True)
    return build_character(cid, spec)


def rig_legs_ik(cid: str, arm):
    """Two-bone IK legs: world-space foot targets drive the legs, so planted feet stay put.

    The foot bone copies the target's rotation so the sole stays flat on the ground,
    and a pole in front of each knee makes knees always bend forward.
    """
    targets = {}
    for side, sy in (("L", 0.14), ("R", -0.14)):
        tgt = empty(f"{cid}_foot_tgt.{side}", (0, sy, 0.10))
        tgt.rotation_mode = "XYZ"
        pole = empty(f"{cid}_knee_pole.{side}", (1.2, sy, 0.45))
        pole.parent = arm
        pole.location = (1.2, sy, 0.45)
        shin = arm.pose.bones[f"shin.{side}"]
        ik = shin.constraints.new("IK")
        ik.target = tgt; ik.pole_target = pole; ik.pole_angle = math.radians(-90)
        ik.chain_count = 2; ik.use_tail = True; ik.use_stretch = False
        foot = arm.pose.bones[f"foot.{side}"]
        # Child holding the foot bone's rest orientation: the parent target then only
        # carries yaw (facing) and pitch (toe-off / heel strike).
        orient = empty(f"{cid}_foot_orient.{side}")
        orient.parent = tgt
        orient.rotation_mode = "QUATERNION"
        orient.rotation_quaternion = foot.bone.matrix_local.to_quaternion()
        cr = foot.constraints.new("COPY_ROTATION")
        cr.target = orient; cr.target_space = "WORLD"; cr.owner_space = "WORLD"
        targets[side] = tgt
    return targets

def _nature_detail_v2():
    """Extra ground life for v2 plans: grass tufts, stones, leaf clusters, distant trees."""
    if not character_animation.MOTION_V2:
        return
    tuft = mat("tuft", (0.16, 0.55, 0.20), 0.85)
    stone = mat("stone", (0.62, 0.64, 0.68), 0.8)
    leaf = mat("leaf_light", (0.28, 0.68, 0.28), 0.8)
    patch = mat("grass_patch", (0.24, 0.66, 0.27), 0.9)
    for i in range(40):
        x = -8 + (i * 0.43) % 16; y = -2.2 + (i * 0.61) % 5.5
        cone(f"Tuft{i}", (x, y, 0.09), 0.09, 0.01, 0.18, tuft, verts=6)
    for i in range(10):
        x = -7 + (i * 1.37) % 14; y = -1.8 + (i * 0.71) % 4.5
        sphere(f"Stone{i}", (x, y, 0.05), (0.16, 0.12, 0.07), stone)
    for i in range(8):
        x = -7.5 + i * 2.1; y = 6.8 + (i % 3) * 0.7
        cyl(f"FarTrunk{i}", (x, y, 0.8), 0.13, 1.6, mat("trunk", (0.36, 0.20, 0.10), 0.75))
        sphere(f"FarTree{i}", (x, y, 2.2), (1.0, 0.9, 1.1), leaf)
        sphere(f"FarTreeTop{i}", (x + 0.4, y, 2.9), (0.6, 0.55, 0.65), tuft)
    for i in range(6):
        x = -6 + (i * 2.3) % 12; y = -1.5 + (i * 0.9) % 4.0
        cyl(f"Patch{i}", (x, y, 0.012), 0.7, 0.02, patch, verts=12)

def build_park_scenery():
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
    clouds = build_clouds(white)
    _nature_detail_v2()
    return clouds

def build_clouds(white):
    clouds = []
    for i, (cx, cy, cz) in enumerate([(-4, 7, 6.5), (2, 8, 7.2), (6, 6.5, 6.0)]):
        c = empty(f"Cloud{i}", (cx, cy, cz))
        for j, off in enumerate([(0, 0, 0), (0.7, 0, -0.1), (-0.7, 0, -0.05)]):
            s = sphere(f"Cloud{i}_{j}", (cx + off[0], cy + off[1], cz + off[2]), (0.8, 0.5, 0.35), white)
            obj_parent(s, c)
        clouds.append(c)
    return clouds

def build_schoolyard_scenery():
    green = mat("grass", (0.20, 0.62, 0.25), 0.8)
    dgreen = mat("tree_green", (0.09, 0.44, 0.17), 0.75)
    brown = mat("trunk", (0.36, 0.20, 0.10), 0.75)
    sand = mat("path", (0.92, 0.82, 0.60), 0.85)
    cream = mat("school", (0.98, 0.85, 0.60), 0.65)
    red = mat("roof", (0.85, 0.25, 0.20), 0.6)
    white = mat("cloud", (0.98, 0.98, 1.0), 0.9)
    bpy.ops.mesh.primitive_plane_add(size=44, location=(0, 4, 0))
    ground = bpy.context.active_object; ground.name = "Ground"; finish(ground, green, smooth=False)
    box("Path", (0, 0.45, 0.015), (9.0, 0.85, 0.015), sand, bevel=0)
    box("School", (0, 7.0, 1.6), (3.2, 1.0, 1.6), cream)
    cone("SchoolRoof", (0, 7.0, 3.7), 3.4, 0.1, 1.0, red, rot=(0, 0, math.radians(45)), verts=4)
    cyl("Clock", (0, 5.95, 2.6), 0.35, 0.08, white, rot=(math.radians(90), 0, 0))
    box("SchoolDoor", (0, 5.95, 0.6), (0.45, 0.05, 0.6), brown, bevel=0)
    for i, wx in enumerate((-2.0, -1.0, 1.0, 2.0)):
        box(f"SchoolWin{i}", (wx, 5.95, 1.6), (0.32, 0.05, 0.4), mat(f"win{i}", (0.55, 0.80, 1.0), 0.3), bevel=0)
    cyl("FlagPole", (0, 7.0, 4.6), 0.03, 1.4, white)
    box("Flag", (0.28, 7.0, 5.05), (0.28, 0.02, 0.16), red, bevel=0)
    for i, (tx, ty, sc) in enumerate([(-4.5, 3.0, 1.0), (4.5, 3.2, 1.1), (-6.5, 1.0, 0.9), (6.5, 1.2, 1.0)]):
        cyl(f"Trunk{i}", (tx, ty, 0.7 * sc), 0.14 * sc, 1.4 * sc, brown)
        sphere(f"Tree{i}", (tx, ty, 1.9 * sc), (0.9 * sc, 0.9 * sc, 1.0 * sc), dgreen)
    for i in range(9):
        box(f"Fence{i}", (-6.4 + i * 1.6, 4.4, 0.35), (0.07, 0.05, 0.35), white, bevel=0)
    box("BenchSeat", (-3.4, 2.0, 0.45), (0.8, 0.25, 0.06), brown)
    box("BenchBack", (-3.4, 2.22, 0.75), (0.8, 0.05, 0.25), brown)
    # catalog extras: basketball hoop, bushes, flowers, sign board
    cyl("HoopPole", (5.2, 2.6, 1.1), 0.05, 2.2, mat("hoopm", (0.3, 0.3, 0.35), 0.5))
    box("Backboard", (5.2, 2.45, 2.15), (0.45, 0.04, 0.32), white, bevel=0)
    torus("Hoop", (5.2, 2.30, 1.95), 0.16, 0.02, red)
    box("SchoolSign", (0, 5.92, 2.15), (0.9, 0.04, 0.22), red, bevel=0)
    for i, (bx, by) in enumerate([(-2.6, 3.4), (2.8, 3.6), (-5.6, 2.4), (5.8, 2.2)]):
        sphere(f"SBush{i}", (bx, by, 0.32), (0.5, 0.45, 0.36), dgreen)
    fm = [mat("sf_pink", (1.0, 0.4, 0.6), 0.5), mat("sf_yellow", (1.0, 0.85, 0.2), 0.5)]
    for i in range(14):
        sphere(f"SFlower{i}", (-6 + (i * 0.93) % 12, 3.9 - (i % 3) * 0.3, 0.08), (0.06, 0.06, 0.06), fm[i % 2])
    return build_clouds(white)

def build_beach_scenery():
    sand = mat("sand", (0.95, 0.85, 0.60), 0.9)
    water = mat("water", (0.15, 0.55, 0.90), 0.25)
    brown = mat("trunk", (0.36, 0.20, 0.10), 0.75)
    dgreen = mat("palm", (0.10, 0.55, 0.25), 0.75)
    white = mat("cloud", (0.98, 0.98, 1.0), 0.9)
    bpy.ops.mesh.primitive_plane_add(size=44, location=(0, 4, 0))
    ground = bpy.context.active_object; ground.name = "Ground"; finish(ground, sand, smooth=False)
    box("Sea", (0, 9.5, 0.06), (16, 4.5, 0.06), water, bevel=0)
    box("Foam", (0, 5.2, 0.03), (16, 0.25, 0.03), white, bevel=0)
    for i, (tx, ty) in enumerate([(-4.5, 2.5), (4.8, 2.8), (-6.8, 0.5), (6.8, 0.8)]):
        cyl(f"PalmTrunk{i}", (tx, ty, 1.4), 0.11, 2.8, brown, rot=(0, 0.18, 0))
        for j in range(5):
            cone(f"PalmLeaf{i}_{j}", (tx + 0.5 * math.cos(j * 1.26), ty + 0.5 * math.sin(j * 1.26), 2.95),
                 0.28, 0.02, 1.1, dgreen, rot=(math.radians(70), 0, j * 1.26))
    sphere("BeachBallDecor", (-2.6, -1.2, 0.22), (0.22, 0.22, 0.22), mat("bball", (0.95, 0.30, 0.30), 0.4))
    # catalog extras: umbrella, towel, bucket, starfish, shells
    cyl("UmbrellaPole", (2.8, 1.4, 0.8), 0.03, 1.6, white, rot=(0, 0.15, 0))
    cone("Umbrella", (2.95, 1.4, 1.75), 1.1, 0.05, 0.45, mat("umb", (0.95, 0.35, 0.35), 0.5))
    box("Towel", (2.8, 0.4, 0.02), (0.7, 0.45, 0.02), mat("towel", (0.25, 0.65, 0.95), 0.7), bevel=0)
    cyl("Bucket", (-1.8, 0.6, 0.14), 0.16, 0.28, mat("bucket", (0.95, 0.75, 0.15), 0.5))
    sphere("Starfish", (-0.8, -0.6, 0.05), (0.16, 0.16, 0.04), mat("starfish", (0.98, 0.55, 0.20), 0.6))
    for i in range(6):
        sphere(f"Shell{i}", (-3 + i * 1.1, -1.4 + (i % 2) * 0.5, 0.04), (0.07, 0.06, 0.03), mat(f"shell{i}", (1.0, 0.85, 0.75), 0.5))
    return build_clouds(white)

def build_kitchen_scenery():
    floor = mat("floor", (0.75, 0.60, 0.40), 0.8)
    wall = mat("wall", (0.95, 0.88, 0.75), 0.85)
    wood = mat("wood", (0.55, 0.35, 0.18), 0.65)
    white = mat("appliance", (0.95, 0.95, 0.97), 0.4)
    bpy.ops.mesh.primitive_plane_add(size=30, location=(0, 2, 0))
    ground = bpy.context.active_object; ground.name = "Ground"; finish(ground, floor, smooth=False)
    box("BackWall", (0, 4.2, 2.2), (9, 0.15, 2.2), wall, bevel=0)
    box("Counter", (-1.5, 3.4, 0.5), (3.2, 0.55, 0.5), wood)
    box("Fridge", (3.4, 3.5, 0.95), (0.55, 0.5, 0.95), white)
    box("Window", (0.8, 4.05, 2.2), (0.9, 0.06, 0.7), mat("win", (0.60, 0.85, 1.0), 0.3), bevel=0)
    box("Table", (2.6, 1.6, 0.42), (0.85, 0.5, 0.05), wood)
    for i, (cx, cy) in enumerate([(1.9, 1.1), (3.3, 1.1), (1.9, 2.1), (3.3, 2.1)]):
        box(f"Chair{i}", (cx, cy, 0.25), (0.2, 0.2, 0.25), mat(f"chair{i}", (0.20, 0.45, 0.85), 0.6))
    # catalog extras: upper cabinets, stove, sink, fridge handle, fruit bowl, kettle
    for i, cx in enumerate((-2.6, -1.5, -0.4)):
        box(f"Cabinet{i}", (cx, 3.9, 2.6), (0.5, 0.3, 0.55), wood)
    box("Stove", (-2.2, 3.35, 0.55), (0.55, 0.5, 0.08), mat("stove", (0.15, 0.15, 0.18), 0.4), bevel=0)
    box("Sink", (-0.6, 3.35, 0.98), (0.5, 0.4, 0.05), mat("sink", (0.7, 0.75, 0.8), 0.3), bevel=0)
    box("FridgeHandle", (2.95, 3.0, 1.1), (0.03, 0.03, 0.35), mat("handle", (0.5, 0.5, 0.55), 0.3), bevel=0)
    cyl("FruitBowl", (2.6, 1.6, 0.52), 0.22, 0.08, mat("bowl", (0.9, 0.4, 0.2), 0.4))
    for i, (fx, fy, fc) in enumerate([(2.5, 1.5, (0.9, 0.2, 0.2)), (2.7, 1.65, (1.0, 0.6, 0.1)), (2.6, 1.75, (0.95, 0.85, 0.2))]):
        sphere(f"Fruit{i}", (fx, fy, 0.62), (0.07, 0.07, 0.07), mat(f"fruit{i}", fc, 0.4))
    cyl("Kettle", (-2.2, 3.3, 0.72), 0.11, 0.22, mat("kettle", (0.75, 0.78, 0.82), 0.3))
    return []

def build_living_room_scenery():
    floor = mat("floor", (0.70, 0.55, 0.38), 0.8)
    wall = mat("wall", (0.90, 0.85, 0.95), 0.85)
    blue = mat("sofa", (0.20, 0.45, 0.90), 0.6)
    wood = mat("wood", (0.55, 0.35, 0.18), 0.65)
    bpy.ops.mesh.primitive_plane_add(size=30, location=(0, 2, 0))
    ground = bpy.context.active_object; ground.name = "Ground"; finish(ground, floor, smooth=False)
    box("BackWall", (0, 4.2, 2.2), (9, 0.15, 2.2), wall, bevel=0)
    box("SofaBase", (0, 3.2, 0.4), (1.5, 0.45, 0.3), blue)
    box("SofaBack", (0, 3.55, 0.85), (1.5, 0.15, 0.5), blue)
    box("TVStand", (3.2, 3.6, 0.3), (0.9, 0.3, 0.3), wood)
    box("TV", (3.2, 3.6, 1.05), (0.85, 0.06, 0.5), mat("tv", (0.05, 0.05, 0.08), 0.3), bevel=0)
    box("Bookshelf", (-3.4, 3.8, 1.0), (0.6, 0.25, 1.0), wood)
    cyl("LampPost", (-2.2, 3.4, 0.8), 0.04, 1.6, mat("lampm", (0.4, 0.4, 0.45), 0.5))
    sphere("LampShade", (-2.2, 3.4, 1.7), (0.22, 0.22, 0.18), mat("shade", (1.0, 0.9, 0.6), 0.4, emit=(1.0, 0.85, 0.5), emit_strength=0.8))
    # catalog extras: rug, cushions, coffee table, books, plant, TV screen glow
    box("Rug", (0.6, 1.6, 0.02), (1.6, 1.1, 0.02), mat("rug", (0.85, 0.35, 0.35), 0.8), bevel=0)
    for i, cx in enumerate((-0.7, 0.7)):
        box(f"Cushion{i}", (cx, 3.35, 0.62), (0.28, 0.12, 0.28), mat(f"cush{i}", (1.0, 0.75, 0.25), 0.6))
    box("CoffeeTable", (0.6, 2.2, 0.25), (0.7, 0.4, 0.05), wood)
    box("TVScreen", (3.2, 3.55, 1.05), (0.75, 0.02, 0.42), mat("screen", (0.35, 0.65, 1.0), 0.2, emit=(0.3, 0.6, 1.0), emit_strength=0.7), bevel=0)
    book_cols = [(0.9, 0.3, 0.3), (0.3, 0.6, 0.9), (0.95, 0.8, 0.25), (0.4, 0.8, 0.4)]
    for i in range(8):
        box(f"Book{i}", (-3.65 + i * 0.13, 3.62, 1.25), (0.05, 0.06, 0.22), mat(f"book{i}", book_cols[i % 4], 0.5), bevel=0)
    cyl("PlantPot", (4.6, 3.4, 0.18), 0.16, 0.36, mat("pot", (0.85, 0.45, 0.25), 0.6))
    sphere("Plant", (4.6, 3.4, 0.65), (0.3, 0.3, 0.35), mat("plant", (0.15, 0.6, 0.25), 0.6))
    return []

def build_forest_scenery():
    green = mat("grass", (0.16, 0.50, 0.22), 0.85)
    pine = mat("pine", (0.08, 0.38, 0.16), 0.8)
    brown = mat("trunk", (0.36, 0.20, 0.10), 0.75)
    sand = mat("path", (0.85, 0.72, 0.50), 0.85)
    white = mat("cloud", (0.98, 0.98, 1.0), 0.9)
    bpy.ops.mesh.primitive_plane_add(size=44, location=(0, 4, 0))
    ground = bpy.context.active_object; ground.name = "Ground"; finish(ground, green, smooth=False)
    box("Path", (0, 0.45, 0.015), (9.0, 0.85, 0.015), sand, bevel=0)
    box("Cabin", (-4.5, 5.5, 1.0), (1.5, 0.9, 1.0), brown)
    cone("CabinRoof", (-4.5, 5.5, 2.4), 1.9, 0.1, 1.0, mat("roof", (0.45, 0.20, 0.12), 0.65), rot=(0, 0, math.radians(45)), verts=4)
    for i, (tx, ty, sc) in enumerate([(3.5, 3.5, 1.2), (5.5, 2.0, 1.0), (-2.0, 4.0, 1.1), (0.5, 5.0, 1.3), (-6.5, 1.5, 0.9), (6.8, 0.8, 1.1)]):
        cyl(f"PineTrunk{i}", (tx, ty, 0.5 * sc), 0.10 * sc, 1.0 * sc, brown)
        cone(f"Pine{i}", (tx, ty, 1.8 * sc), 0.85 * sc, 0.05, 2.2 * sc, pine)
    # catalog extras: cabin window/chimney, mushrooms, rocks, bushes, round trees
    box("CabinWindow", (-4.5, 4.58, 1.15), (0.3, 0.04, 0.3), mat("cwin", (1.0, 0.85, 0.5), 0.3, emit=(1.0, 0.8, 0.4), emit_strength=0.8), bevel=0)
    box("Chimney", (-3.8, 5.5, 2.6), (0.18, 0.18, 0.4), mat("chim", (0.45, 0.4, 0.4), 0.7))
    for i, (mx, my) in enumerate([(-2.5, 1.8), (2.2, 2.6), (4.8, 1.2), (-5.5, 0.6)]):
        cyl(f"MushStem{i}", (mx, my, 0.08), 0.05, 0.16, white)
        cone(f"MushCap{i}", (mx, my, 0.22), 0.14, 0.02, 0.12, mat(f"mcap{i}", (0.9, 0.25, 0.25), 0.5))
    for i, (rx, ry, rs) in enumerate([(1.5, 3.2, 0.3), (-3.2, 2.8, 0.4), (6.0, 3.0, 0.35)]):
        sphere(f"Rock{i}", (rx, ry, rs * 0.5), (rs, rs * 0.8, rs * 0.6), mat(f"rock{i}", (0.55, 0.55, 0.6), 0.8))
    for i, (tx, ty) in enumerate([(-1.5, 5.2), (4.2, 4.6)]):
        cyl(f"RoundTrunk{i}", (tx, ty, 0.6), 0.11, 1.2, brown)
        sphere(f"RoundTree{i}", (tx, ty, 1.7), (0.75, 0.75, 0.8), mat(f"rtree{i}", (0.15, 0.55, 0.22), 0.7))
    return build_clouds(white)

ENVIRONMENT_BUILDERS = {
    "sunny_park": build_park_scenery,
    "schoolyard": build_schoolyard_scenery,
    "beach": build_beach_scenery,
    "kitchen": build_kitchen_scenery,
    "living_room": build_living_room_scenery,
    "forest": build_forest_scenery,
}

# ---------------------------------------------------------------------------
# The channel's own models (config/library.json; files in the private assets repo)
# ---------------------------------------------------------------------------
def _append(path: str, prefix: str):
    blend = Path(__file__).resolve().parent.parent / path
    with bpy.data.libraries.load(str(blend), link=False) as (src, dst):
        dst.objects = [n for n in src.objects if n.startswith(prefix)]
    out = []
    for o in dst.objects:
        if o is not None:
            bpy.context.collection.objects.link(o); out.append(o)
    return out


def load_library_background(bid: str):
    """The whole set from a background model (already placed on the stage by tools/auto_asset.py)."""
    entry = LIB["backgrounds"][bid]
    objs = _append(entry["file"], f"lib_bg_{bid}_")
    print(f"[engine] background {bid}: {len(objs)} objects")
    return []                                   # no procedural clouds


def background_outdoor(env_name: str) -> bool:
    entry = LIB["backgrounds"].get(env_name)
    if entry is not None:
        return bool(entry.get("outdoor", not entry.get("interior", False)))
    return env_name not in ("kitchen", "living_room")


def place_segments(story, shots) -> list:
    """[(start seconds, environment)] in story order, one entry per change of place."""
    out = []
    for shot in shots:
        e = shot.get("environment")
        if e is None:
            continue
        if not out or out[-1][1] != e:
            out.append((0.0 if not out else float(shot["start"]), e))
    if not out:
        out = [(0.0, (story.get("scenes") or [{}])[0].get("environment", "sunny_park"))]
    return out


def show_only(place_objs, keep):
    """Hide every place but `keep` (None: show all) for ray casts while dressing a set."""
    for e, objs in place_objs.items():
        for o in objs:
            if o.name in bpy.data.objects:
                o.hide_viewport = keep is not None and e != keep
    bpy.context.view_layer.update()


def key_places(scene, segments, place_objs):
    """Show each place only during its scenes, give it its light (outdoors: sun and sky; rooms:
    window light and a little more exposure) and fade through black at every change."""
    for e, objs in place_objs.items():
        for t, cur in segments:
            for o in objs:
                if o.name not in bpy.data.objects:
                    continue
                o.hide_render = o.hide_viewport = cur != e
                o.keyframe_insert("hide_render", frame=F(t)); o.keyframe_insert("hide_viewport", frame=F(t))
    look_dev.key_place_lighting(scene, [(t, background_outdoor(e)) for t, e in segments], F, FADE_S)


def load_library_prop(pid: str, name: str):
    """One copy of a prop at its real height (library height_m), standing at the origin."""
    entry = LIB["props"][pid]
    objs = [o for o in _append(entry["file"], f"lib_prop_{pid}") if o.name.split(".")[0] == f"lib_prop_{pid}"]
    if not objs:
        raise RuntimeError(f"prop {pid}: nothing to load from {entry['file']}")
    o = objs[0]
    o.name = name
    sc = library.prop_scale(entry)
    o.scale = (sc, sc, sc)
    return o, entry


def _floor_ok(x, y, half_x, half_y, height):
    """Floor at z~0 under the footprint and nothing standing there up to `height`."""
    dg = bpy.context.evaluated_depsgraph_get(); sc = bpy.context.scene
    for dx, dy in ((0, 0), (half_x, half_y), (-half_x, half_y), (half_x, -half_y), (-half_x, -half_y)):
        hit, loc, *_ = sc.ray_cast(dg, Vector((x + dx, y + dy, 6.0)), Vector((0, 0, -1)), distance=7.0)
        if not hit or abs(loc.z) > 0.12:
            return False
        up, *_ = sc.ray_cast(dg, Vector((x + dx, y + dy, 0.06)), Vector((0, 0, 1)), distance=max(0.3, height))
        if up:
            return False
    return True


VEHICLES = {}      # prop id -> {"root", "body", "wheels", "park_x", "radius", "path_clear"}


def _path_clear(y, half_y, height):
    """Nothing standing in the vehicle's driving row from off-screen left to off-screen right."""
    dg = bpy.context.evaluated_depsgraph_get(); sc = bpy.context.scene
    x0, x1 = vehicle_motion.OFF_LEFT - 3, vehicle_motion.OFF_RIGHT + 3
    for dy in (-0.8 * half_y, 0.0, 0.8 * half_y):
        for z in (0.25 * height, 0.7 * height):
            hit, *_ = sc.ray_cast(dg, Vector((x0, y + dy, z)), Vector((1, 0, 0)), distance=x1 - x0)
            if hit:
                return False
    return True


def _make_vehicle(pid, o, entry, k):
    """Root empty (position, heading, real size) carrying the body and the wheels side by side, so
    the body can rock on its springs while the wheels stay on the road."""
    root = empty(f"lib_vehicle_{pid}")
    root.scale = (k, k, k)
    wheels = [c for c in o.children if "_wheel_" in c.name]
    o.scale = (1, 1, 1); o.parent = root
    for w in wheels:
        loc = w.location.copy()
        w.parent = root; w.matrix_parent_inverse.identity(); w.location = loc
    radius = float(entry.get("wheel_radius") or 0.3)
    return root, wheels, radius


def place_set_props(prop_ids, skip=None):
    """Dress the set with library props behind the walking lane (characters walk at y < 1.5).
    Vehicles go first, turned to drive along +x, in a row of their own that they can drive along."""
    xs = [-5.8, -2.9, 0.2, 3.0, -7.6, 5.2, -1.4, 1.6]
    placed = []
    taken = []
    bpy.context.view_layer.update()
    ids = [p for p in prop_ids if p in LIB["props"] and p != skip]
    ids = sorted(ids, key=lambda p: not library.is_vehicle(LIB["props"][p]))[:4]
    for n, pid in enumerate(ids):
        try:
            o, entry = load_library_prop(pid, f"lib_set_{pid}_{n}")
        except Exception as exc:
            print(f"[engine] prop {pid} skipped: {exc}"); continue
        size = entry.get("built_size") or [0.5, 0.5, entry.get("built_height", 0.5)]
        k = library.prop_scale(entry)
        vehicle = library.is_vehicle(entry) and pid not in VEHICLES
        hx, hy, h = size[0] * k / 2, size[1] * k / 2, size[2] * k
        node = o
        if vehicle:
            node, wheels, radius = _make_vehicle(pid, o, entry, k)
            hx, hy = hy, hx                                          # turned 90 degrees: length along x
            node.rotation_euler = (0, 0, math.pi / 2)                # front (-y) now faces +x
        node.location = (0, 0, -100); bpy.context.view_layer.update()   # out of its own way
        spot, clear = None, False
        for x in ([-1.5, 0.6, -3.6, 2.4, -5.4] if vehicle else xs):
            for y in [2.15 + hy + 0.25 * i for i in range(12)]:
                if any(abs(x - tx) < hx + thx + 0.3 and abs(y - ty) < hy + thy + 0.3 for tx, ty, thx, thy in taken):
                    continue
                if _floor_ok(x, y, hx, hy, h):
                    if vehicle and not _path_clear(y, hy, h):
                        spot = spot or (x, y)         # parked here if no row is clear to drive along
                        continue
                    spot, clear = (x, y), True; break
            if clear or (spot and not vehicle):
                break
        if spot is None:
            print(f"[engine] no free floor for prop {pid}: left out")
            for c in [node, *node.children_recursive]:
                bpy.data.objects.remove(c, do_unlink=True)
            continue
        node.location = (spot[0], spot[1], 0.0)
        if vehicle:
            taken.append((0.0, spot[1], 60.0, hy))           # the whole row is its road
            VEHICLES[pid] = {"root": node, "body": o, "wheels": wheels, "park_x": spot[0],
                             "radius": radius, "path_clear": clear}
            print(f"[engine] vehicle {pid}: parked at x {spot[0]:.1f}, y {spot[1]:.2f}; "
                  f"{len(wheels)} wheels; road {'clear' if clear else 'blocked: it stays parked'}")
        else:
            node.rotation_euler = (0, 0, 0.35 * ((n % 3) - 1))
            taken.append((spot[0], spot[1], hx, hy))
        placed.append(node)
        bpy.context.view_layer.update()
    return placed


def animate_vehicles(shots, frames):
    """Drive each vehicle through its shot moves: eased position, wheels rolled by the distance
    travelled, body squat / nose dip from the acceleration and a little road bounce."""
    for pid, v in VEHICLES.items():
        moves = [(float(s["start"]), float(s["end"]), s["vehicle"]["move"]) for s in shots
                 if (s.get("vehicle") or {}).get("id") == pid]
        if not moves:
            continue
        if not v["path_clear"]:
            print(f"[engine] vehicle {pid}: road blocked by the set, it stays parked"); continue
        segs = vehicle_motion.plan_segments(moves, v["park_x"])
        if not segs:
            continue
        root, body, wheels = v["root"], v["body"], v["wheels"]
        k = root.scale[0]; r_world = max(0.05, v["radius"] * k)
        parts = [root, body, *wheels]
        for f in frames:
            st = vehicle_motion.state_at((f - 1) / FPS, segs, v["park_x"])
            root.location.x = st["x"]; root.keyframe_insert("location", index=0, frame=f)
            for w in wheels:
                w.rotation_euler.x = st["distance"] / r_world          # rolls exactly as far as it drives
                w.keyframe_insert("rotation_euler", index=0, frame=f)
            moving = min(1.0, abs(st["speed"]) / 3.0)
            body.rotation_euler.x = vehicle_motion.body_pitch((f - 1) / FPS, segs, v["park_x"])  # springs
            body.location.z = 0.012 * moving * math.sin(f * 0.9) / k  # small road bounce
            body.keyframe_insert("rotation_euler", index=0, frame=f)
            body.keyframe_insert("location", index=2, frame=f)
            for o in parts:
                o.hide_render = not st["visible"]
                o.keyframe_insert("hide_render", frame=f)
        print(f"[engine] vehicle {pid}: {', '.join(m for *_t, m in [(a, b, mv) for a, b, _x0, _x1, mv in segs])}")


def build_prop(prop_name, gold):
    """Ground prop at KEY_POS plus a small hand version; returns (group, hand_group)."""
    group = empty("PropGround", (KEY_POS[0], KEY_POS[1], 0.1))
    hand = empty("PropHand", (0, 0, 0))
    if prop_name in LIB["props"]:
        o, _entry = load_library_prop(prop_name, f"lib_pick_{prop_name}")
        o.location = (KEY_POS[0], KEY_POS[1], 0.0)
        bpy.context.view_layer.update()
        obj_parent(o, group)
        return group, hand
    if prop_name == "gift":
        red = mat("gift", (0.92, 0.15, 0.35), 0.45)
        b = box("GiftBox", (KEY_POS[0], KEY_POS[1], 0.16), (0.16, 0.16, 0.14), red); obj_parent(b, group)
        r1 = box("GiftRibbon1", (KEY_POS[0], KEY_POS[1], 0.30), (0.17, 0.04, 0.02), gold, bevel=0); obj_parent(r1, group)
        r2 = box("GiftRibbon2", (KEY_POS[0], KEY_POS[1], 0.30), (0.04, 0.17, 0.02), gold, bevel=0); obj_parent(r2, group)
        for i, by in enumerate((0.08, -0.08)):
            bow = sphere(f"GiftBow{i}", (KEY_POS[0], KEY_POS[1] + by, 0.36), (0.07, 0.05, 0.04), gold); obj_parent(bow, group)
        hb = box("GiftBoxH", (0.05, -0.40, 0.60), (0.11, 0.11, 0.10), red); obj_parent(hb, hand)
    elif prop_name == "ball":
        bm = mat("ball", (0.95, 0.95, 0.95), 0.35)
        b = sphere("Ball", (KEY_POS[0], KEY_POS[1], 0.17), (0.17, 0.17, 0.17), bm); obj_parent(b, group)
        patch = mat("ballpatch", (0.08, 0.08, 0.10), 0.4)
        for i, (px, py, pz) in enumerate([(0.12, 0.08, 0.24), (-0.10, -0.10, 0.22), (0.02, 0.15, 0.12)]):
            pt = sphere(f"BallPatch{i}", (KEY_POS[0] + px, KEY_POS[1] + py, pz), (0.05, 0.05, 0.03), patch); obj_parent(pt, group)
        hb = sphere("BallH", (0.05, -0.40, 0.62), (0.11, 0.11, 0.11), bm); obj_parent(hb, hand)
    elif prop_name == "trophy":
        base = cyl("TrophyBase", (KEY_POS[0], KEY_POS[1], 0.05), 0.10, 0.08, gold); obj_parent(base, group)
        cup = cone("TrophyCup", (KEY_POS[0], KEY_POS[1], 0.24), 0.05, 0.13, 0.22, gold); obj_parent(cup, group)
        for i, hy in enumerate((0.16, -0.16)):
            hd = torus(f"TrophyHandle{i}", (KEY_POS[0], KEY_POS[1] + hy, 0.26), 0.07, 0.015, gold, rot=(math.radians(90), 0, 0)); obj_parent(hd, group)
        hc = cone("TrophyCupH", (0.05, -0.40, 0.66), 0.03, 0.08, 0.15, gold); obj_parent(hc, hand)
    else:  # golden_key
        ring = torus("KeyRing", (KEY_POS[0], KEY_POS[1], 0.07), 0.09, 0.022, gold); obj_parent(ring, group)
        shaft = cyl("KeyShaft", (KEY_POS[0] + 0.18, KEY_POS[1], 0.07), 0.022, 0.24, gold, rot=(0, math.radians(90), 0)); obj_parent(shaft, group)
        tooth = box("KeyTooth", (KEY_POS[0] + 0.26, KEY_POS[1] + 0.04, 0.07), (0.03, 0.05, 0.02), gold, bevel=0); obj_parent(tooth, group)
        tooth2 = box("KeyTooth2", (KEY_POS[0] + 0.20, KEY_POS[1] + 0.04, 0.07), (0.03, 0.04, 0.02), gold, bevel=0); obj_parent(tooth2, group)
        hr = torus("KeyRingH", (0.1, -0.40, 0.62), 0.09, 0.022, gold); obj_parent(hr, hand)
        hs = cyl("KeyShaftH", (0.28, -0.40, 0.62), 0.022, 0.24, gold, rot=(0, math.radians(90), 0)); obj_parent(hs, hand)
    return group, hand

def build_props(prop_name, with_chest):
    gold = mat("gold", (1.0, 0.75, 0.15), 0.25, metal=0.4, emit=(1.0, 0.65, 0.1), emit_strength=0.5)
    darkwood = mat("chest", (0.42, 0.24, 0.10), 0.65)
    key, prop_hand = build_prop(prop_name, gold)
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
    if not with_chest:
        for o in [chest, *chest.children_recursive, lid_pivot, *lid_pivot.children_recursive]:
            o.hide_render = True; o.hide_viewport = True
    return {"key": key, "prop_hand": prop_hand, "sparkle": sparkle, "lid_pivot": lid_pivot, "coins": coins,
            "stars": stars, "butterflies": butterflies, "gold": gold}


def build_dog():
    """Catalog dog: quadruped with swinging legs, wagging tail and bobbing head."""
    fur = mat("dog_fur", (0.85, 0.60, 0.32), 0.6)
    cream = mat("dog_cream", (0.98, 0.92, 0.82), 0.6)
    dark = mat("dog_dark", (0.08, 0.06, 0.05), 0.4)
    red = mat("dog_collar", (0.85, 0.12, 0.15), 0.4)
    root = empty("Dog", (0, 0, 0))
    body = sphere("DogBody", (0, 0, 0.42), (0.34, 0.20, 0.20), fur); obj_parent(body, root)
    chest = sphere("DogChest", (0.22, 0, 0.40), (0.18, 0.18, 0.19), cream); obj_parent(chest, root)
    head_pivot = empty("DogHeadPivot", (0.34, 0, 0.55)); obj_parent(head_pivot, root)
    head = sphere("DogHead", (0.40, 0, 0.60), (0.16, 0.15, 0.15), fur); obj_parent(head, head_pivot)
    snout = sphere("DogSnout", (0.54, 0, 0.54), (0.10, 0.09, 0.08), cream); obj_parent(snout, head_pivot)
    nose = sphere("DogNose", (0.63, 0, 0.58), (0.035, 0.035, 0.03), dark); obj_parent(nose, head_pivot)
    for side, sy in (("L", 0.08), ("R", -0.08)):
        eye = sphere("DogEye" + side, (0.50, sy, 0.66), (0.025, 0.03, 0.035), dark); obj_parent(eye, head_pivot)
        ear = cone("DogEar" + side, (0.34, sy * 1.6, 0.66), 0.07, 0.01, 0.20, fur, rot=(0, 0.5, 0)); obj_parent(ear, head_pivot)
    collar = torus("DogCollar", (0.30, 0, 0.52), 0.14, 0.025, red, rot=(0, math.radians(90), 0)); obj_parent(collar, root)
    tag = sphere("DogTag", (0.42, 0, 0.40), (0.03, 0.03, 0.03), mat("dog_tag", (1.0, 0.8, 0.2), 0.3, metal=0.4)); obj_parent(tag, root)
    tongue = box("DogTongue", (0.60, 0, 0.44), (0.07, 0.035, 0.05), mat("dog_tongue", (1.0, 0.5, 0.6), 0.5)); obj_parent(tongue, head_pivot)
    blaze = sphere("DogBlaze", (0.50, 0, 0.68), (0.06, 0.05, 0.09), cream); obj_parent(blaze, head_pivot)
    for side, sy in (("L", 0.15), ("R", -0.15)):
        flop = sphere("DogFlop" + side, (0.32, sy, 0.58), (0.07, 0.04, 0.13), fur); obj_parent(flop, head_pivot)
    tail_pivot = empty("DogTailPivot", (-0.32, 0, 0.52)); obj_parent(tail_pivot, root)
    tail = cyl("DogTail", (-0.44, 0, 0.62), 0.035, 0.28, fur, rot=(0, math.radians(-50), 0)); obj_parent(tail, tail_pivot)
    legs = []
    for i, (lx, ly) in enumerate([(0.22, 0.12), (0.22, -0.12), (-0.22, 0.12), (-0.22, -0.12)]):
        pivot = empty(f"DogLegPivot{i}", (lx, ly, 0.34)); obj_parent(pivot, root)
        leg = cyl(f"DogLeg{i}", (lx, ly, 0.17), 0.045, 0.34, fur); obj_parent(leg, pivot)
        paw = sphere(f"DogPaw{i}", (lx + 0.03, ly, 0.03), (0.06, 0.05, 0.03), cream); obj_parent(paw, pivot)
        legs.append(pivot)
    return {"root": root, "legs": legs, "tail": tail_pivot, "head": head_pivot}

def dog_walk(dog, waypoints, start_s, end_s):
    distance = move_along(dog["root"], waypoints, start_s, end_s, bob=False)
    steps = max(2, int((end_s - start_s) * 10))
    for i in range(steps + 1):
        t = start_s + (end_s - start_s) * i / steps
        phase = 2 * math.pi * (distance * i / steps) / 0.8
        for j, leg in enumerate(dog["legs"]):
            swing = 0.5 * math.sin(phase + (0 if j in (0, 3) else math.pi))
            key_obj(leg, t, rot=(0, swing, 0))
        key_obj(dog["tail"], t, rot=(0, 0, 0.4 * math.sin(2 * math.pi * t / 0.5)))
        key_obj(dog["head"], t, rot=(0, 0.06 * math.sin(phase), 0))
    return distance

def dog_idle(dog, start_s, end_s):
    steps = max(2, int((end_s - start_s) * 8))
    for i in range(steps + 1):
        t = start_s + (end_s - start_s) * i / steps
        key_obj(dog["tail"], t, rot=(0, 0, 0.45 * math.sin(2 * math.pi * t / 0.45)))
        key_obj(dog["head"], t, rot=(0, 0.04 * math.sin(2 * math.pi * t / 1.6), 0.05 * math.sin(2 * math.pi * t / 2.2)))
        for leg in dog["legs"]:
            key_obj(leg, t, rot=(0, 0, 0))

def set_visibility(obj, visible: bool, seconds: float):
    for o in [obj, *obj.children_recursive]:
        o.hide_render = not visible; o.hide_viewport = not visible
        o.keyframe_insert("hide_render", frame=F(seconds))
        o.keyframe_insert("hide_viewport", frame=F(seconds))

# ---------------------------------------------------------------------------
# Physics-based choreography, baking and camera
# ---------------------------------------------------------------------------
def _key_pose_bone(arm, name, frame, rot=None, loc=None):
    pb = arm.pose.bones[name]
    if rot is not None:
        pb.rotation_mode = "XYZ"; pb.rotation_euler = rot
        pb.keyframe_insert("rotation_euler", frame=frame)
    if loc is not None:
        pb.location = loc; pb.keyframe_insert("location", frame=frame)

def bake_motion(ch, motion, frames):
    """Key root, IK foot targets, hips and upper body for the frames being rendered."""
    arm = ch["arm"]; sc = ch["scale"]; tg = ch["targets"]
    for f in frames:
        t = (f - 1) / FPS
        s = motion.sample(t)
        x, y, yaw = s["root"]
        arm.location = (x, y, 0.0); arm.rotation_euler = (0, 0, yaw)
        arm.keyframe_insert("location", frame=f); arm.keyframe_insert("rotation_euler", frame=f)
        for side in ("L", "R"):
            fx, fy, fz, fyaw, pitch = s["feet"][side]
            o = tg[side]; o.location = (fx, fy, fz); o.rotation_euler = (0, pitch, fyaw)
            o.keyframe_insert("location", frame=f); o.keyframe_insert("rotation_euler", frame=f)
        # hips bone: local Y is up, local Z points to the character's right
        _key_pose_bone(arm, "hips", f, loc=(0.0, -s["hip_drop"] / sc, -s["hip_shift"] / sc))
        bend, twist = s["spine"]
        _key_pose_bone(arm, "spine", f, rot=(0.0, twist, bend))
        pitch, turn = s["head"]
        _key_pose_bone(arm, "head", f, rot=(0.0, turn, -pitch))
        for bone in ("upper_arm.L", "upper_arm.R", "forearm.L", "forearm.R"):
            _key_pose_bone(arm, bone, f, rot=tuple(s[bone]))

def bake_camera(cam, target, cam_data, shots, motions, frames, width, height):
    """Key the planned camera (camera_plan: spring-damped, checked before render) on the given frames.

    Keys are LINEAR inside a shot, so motion blur sees the real camera move, and
    CONSTANT on the last frame before a cut, so a cut never smears across shots."""
    track = camera_track(shots, motions, width, height)
    keys = sorted(track)
    def entry(f):
        if f in track:
            return track[f]
        return track[keys[-1]] if f > keys[-1] else track[keys[0]]
    cut_before = set()
    for f in frames:
        pos, tgt, lens, fstop, si = entry(f)
        cam.location = pos; cam.keyframe_insert("location", frame=f)
        target.location = tgt; target.keyframe_insert("location", frame=f)
        cam_data.lens = lens; cam_data.keyframe_insert("lens", frame=f)
        cam_data.dof.aperture_fstop = fstop; cam_data.dof.keyframe_insert("aperture_fstop", frame=f)
        if entry(f + 1)[4] != si:
            cut_before.add(f)
    for o in (cam, target, cam_data):
        ad = getattr(o, "animation_data", None)
        action = getattr(ad, "action", None) if ad else None
        if action is None:
            continue
        for fc in _action_fcurves(action):
            for kp in fc.keyframe_points:
                kp.interpolation = "CONSTANT" if int(round(kp.co[0])) in cut_before else "LINEAR"

def set_constant_interpolation(idblock, path_prefix=""):
    """Constant keys: camera cuts and constraint switches happen exactly on the frame."""
    ad = getattr(idblock, "animation_data", None)
    action = getattr(ad, "action", None) if ad else None
    if action is None:
        return
    for fc in _action_fcurves(action):
        if path_prefix and not fc.data_path.startswith(path_prefix):
            continue
        for kp in fc.keyframe_points:
            kp.interpolation = "CONSTANT"

def _action_fcurves(action):
    try:
        fcurves = getattr(action, "fcurves", None)
        if fcurves is not None and not callable(fcurves):
            yield from fcurves
            return
        for layer in getattr(action, "layers", []) or []:
            for strip in getattr(layer, "strips", []) or []:
                for bag in getattr(strip, "channelbags", []) or []:
                    yield from bag.fcurves
    except Exception:
        return

def animate_dog(dog, shots, start, duration):
    """Dog follows its walk actions with eased turns (no instant spins)."""
    pos = tuple(start); yaw = REST_YAW
    key_obj(dog["root"], 0, loc=(pos[0], pos[1], 0), rot=(0, 0, yaw))
    for shot in shots:
        s0 = float(shot["start"]); s1 = float(shot["end"])
        for action in shot.get("actions", []):
            if action["character"] != "dog":
                continue
            if action["action"] == "walk":
                to = clamp_to_walk_area(tuple(action.get("to") or pos))
                facing = math.atan2(to[1] - pos[1], to[0] - pos[0])
                key_obj(dog["root"], s0, rot=(0, 0, yaw)); key_obj(dog["root"], s0 + 0.4, rot=(0, 0, facing))
                key_obj(dog["root"], s0 + 0.4, loc=(pos[0], pos[1], 0))
                dog_walk(dog, [pos, to], s0 + 0.4, s1)
                pos, yaw = to, facing
                key_obj(dog["root"], s1, rot=(0, 0, yaw))
            else:
                key_obj(dog["root"], s0, rot=(0, 0, yaw)); key_obj(dog["root"], s0 + 0.5, rot=(0, 0, REST_YAW))
                yaw = REST_YAW
                dog_idle(dog, s0, s1)
    key_obj(dog["root"], duration, loc=(pos[0], pos[1], 0))

def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--plan", required=True)
    p.add_argument("--audio", required=True)
    p.add_argument("--frames-dir", required=True)
    p.add_argument("--width", type=int, default=1920)
    p.add_argument("--height", type=int, default=1080)
    p.add_argument("--test", action="store_true")
    p.add_argument("--frame-start", type=int, default=0)
    p.add_argument("--frame-end", type=int, default=0)
    p.add_argument("--debug-camera", default="", help="x,y,z,tx,ty,tz,lens: fixed camera for look-dev checks")
    p.add_argument("--setup-only", default="", help="build and animate everything, save this .blend, render nothing")
    args = p.parse_args(argv)
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    audio = json.loads(Path(args.audio).read_text(encoding="utf-8"))
    story = plan["story"]; shots = plan["shots"]
    duration = float(story["duration_seconds"]); end_frame = F(duration)

    bpy.ops.object.select_all(action="SELECT"); bpy.ops.object.delete()
    scene = bpy.context.scene
    scene.frame_start = args.frame_start or 1; scene.frame_end = args.frame_end or end_frame; scene.render.fps = FPS
    try:
        scene.render.engine = "BLENDER_EEVEE_NEXT"
    except Exception:
        scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = args.width; scene.render.resolution_y = args.height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "JPEG"; scene.render.image_settings.quality = 92
    frames_dir = Path(args.frames_dir); frames_dir.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(frames_dir / "frame_"); scene.render.use_file_extension = True
    story_char_ids = [c["id"] for c in story.get("characters", [])]
    character_animation.MOTION_V2 = int(plan.get("motion_version", 1)) >= 2
    def _spec_for(entry):
        return dict(CHARACTERS[entry["id"]])
    chars = {c["id"]: make_character(c["id"], _spec_for(c)) for c in story.get("characters", []) if c["id"] != "dog"}
    dog = build_dog() if "dog" in story_char_ids else None
    # Every place the story visits is built once, on the same stage; only the current one is
    # shown (scene changes cut to it while the picture is faded out).
    segments = place_segments(story, shots)
    places = list(dict.fromkeys(e for _t, e in segments))
    env_name = places[0]
    place_objs = {}
    clouds = []
    for e in places:
        before = set(bpy.data.objects)
        if e in LIB["backgrounds"]:
            clouds += load_library_background(e)
        else:
            clouds += ENVIRONMENT_BUILDERS.get(e, build_park_scenery)()
        place_objs[e] = [o for o in bpy.data.objects if o not in before]
    prop_name = "golden_key"; with_chest = False; picker = next(iter(chars), None)
    for shot in shots:
        for action in shot.get("actions", []):
            if action.get("action") == "pick_up":
                prop_name = action.get("object") or "golden_key"; picker = action["character"]
            if action.get("action") == "unlock":
                with_chest = True
    env = build_props(prop_name, with_chest)
    env["clouds"] = clouds
    env["set_props"] = []
    for e in places:                         # each place dressed with its own scenes' props
        wanted = [p for sc_ in story["scenes"] if sc_.get("environment", env_name) == e for p in sc_.get("props", [])]
        if not wanted:
            continue
        show_only(place_objs, e)             # props are placed by casting rays at this place's floor
        before = set(bpy.data.objects)
        env["set_props"] += place_set_props(list(dict.fromkeys(wanted)), skip=prop_name)
        place_objs[e] += [o for o in bpy.data.objects if o not in before]
    show_only(place_objs, None)

    # Look: one shadow-casting sun + sky fill, organic set dressing, filmic grade.
    outdoor = background_outdoor(env_name)
    any_outdoor = any(background_outdoor(e) for e in places)
    all_outdoor = all(background_outdoor(e) for e in places)
    look_dev.configure_render(scene, outdoor)
    look_dev.build_world(scene, outdoor)
    look_dev.build_lights(scene, all_outdoor)       # rooms add a window light
    try:
        look_dev.build_compositor(scene)
    except Exception as exc:
        print(f"[look] compositor grade skipped: {exc}")
        scene.render.use_compositing = False
    before = set(bpy.data.objects)
    look_dev.stylize_scene(any_outdoor)
    first_out = next((e for e in places if background_outdoor(e)), None)
    if first_out is not None:                        # grass, flowers and hills belong outdoors
        place_objs[first_out] += [o for o in bpy.data.objects if o not in before]
    look_dev.stylize_characters(chars)
    if len(places) > 1:
        key_places(scene, segments, place_objs)
        print("[engine] places: " + ", ".join(f"{e} from {t:.1f}s" for t, e in segments))

    cam_data = bpy.data.cameras.new("Cam"); cam_data.lens = 28
    cam_data.sensor_width = 36; cam_data.clip_start = 0.05; cam_data.clip_end = 200
    cam = bpy.data.objects.new("Cam", cam_data); bpy.context.collection.objects.link(cam); scene.camera = cam
    target = empty("CamTarget", (0, 0, 1.1))
    con = cam.constraints.new("TRACK_TO"); con.target = target; con.track_axis = "TRACK_NEGATIVE_Z"; con.up_axis = "UP_Y"
    cam_data.dof.use_dof = True; cam_data.dof.focus_object = target

    # --- choreography: physics-based (planted feet, eased turns, no overlaps) ---
    frame_lo = max(1, scene.frame_start - 2); frame_hi = min(end_frame + 2, scene.frame_end + 2)
    positions = {cid: START_POSITIONS.get(cid, (-6.0 - 0.4 * i, 0.3 * ((i % 3) - 1))) for i, cid in enumerate(story_char_ids)}
    chor = choreograph(story, shots, audio, {cid: ch["scale"] for cid, ch in chars.items()}, positions, with_chest)
    motions = chor["motions"]; grab_time = chor["grab_time"]; open_time = chor["open_time"]
    sparkle_from = chor["sparkle_from"]; picker = chor["picker"] or picker
    if dog is not None:
        animate_dog(dog, shots, positions["dog"], duration)

    bake_frames = set(range(frame_lo, frame_hi + 1))
    if grab_time is not None:
        gf = frame_of(grab_time)
        bake_frames |= {gf - 1, gf, gf + 1}
    bake_frames = sorted(f for f in bake_frames if 1 <= f <= end_frame + 2)
    for cid, ch in chars.items():
        bake_motion(ch, motions[cid], bake_frames)
    animate_vehicles(shots, bake_frames)
    bake_camera(cam, target, cam_data, shots, motions, bake_frames, args.width, args.height)
    if args.debug_camera:
        v = [float(x) for x in args.debug_camera.split(",")]
        for o in (cam, target, cam_data):
            if o.animation_data: o.animation_data_clear()
        cam.location = v[0:3]; target.location = v[3:6]; cam_data.lens = v[6] if len(v) > 6 else 35

    # The picked-up prop is ONE object for the whole film: it rests on the ground, the
    # hand closes on it at the grab frame (Child Of, no jump), and it is carried after.
    prop = env["key"]
    set_visibility(env["prop_hand"], False, 0)
    if grab_time is not None and picker in chars:
        gf = frame_of(grab_time)
        hand = chars[picker]["hands"]["R"]
        scene.frame_set(gf)
        hpos = hand.matrix_world.translation.copy()
        shift = (hpos.x - prop.location.x, hpos.y - prop.location.y)
        prop.location = (hpos.x, hpos.y, prop.location.z)          # rest exactly under the reaching hand
        env["sparkle"].location = (env["sparkle"].location.x + shift[0], env["sparkle"].location.y + shift[1], env["sparkle"].location.z)
        bpy.context.view_layer.update()
        scene.frame_set(gf)
        child = prop.constraints.new("CHILD_OF"); child.target = hand
        child.inverse_matrix = hand.matrix_world.inverted()
        child.influence = 0.0; child.keyframe_insert("influence", frame=gf - 1)
        child.influence = 1.0; child.keyframe_insert("influence", frame=gf)
        rest = tuple(prop.location)
        palm = (hpos.x, hpos.y, max(rest[2], hpos.z - 0.06))
        key_obj(prop, grab_time, loc=rest)
        key_obj(prop, grab_time + 0.3, loc=palm)                  # settles into the palm as the hand lifts
        set_constant_interpolation(prop, "constraints")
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
    if open_time is not None and with_chest:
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
    # Faces: continuous expression/blink/lip-sync channels (face_motion), keyed on every
    # rendered frame, so expressions glide, blinks are quick and chunks join seamlessly.
    extra = [(cid, open_time + 0.3, "happy") for cid in chars] if open_time is not None else []
    plans = face_plans(list(chars), audio, duration, extra)
    for cid, ch in chars.items():
        bake_face(ch["face"], plans[cid], bake_frames)

    # Animation polish: clamped Bezier handles prevent overshoot and stray movement.
    def _all_fcurves(action):
        try:
            fcurves = getattr(action, "fcurves", None)
            if fcurves is not None and not callable(fcurves):
                yield from fcurves
                return
            for layer in getattr(action, "layers", []) or []:
                for strip in getattr(layer, "strips", []) or []:
                    channelbag = getattr(strip, "channelbag", None)
                    if callable(channelbag):
                        try:
                            channelbag = channelbag()
                        except Exception:
                            continue
                    fcurves = getattr(channelbag, "fcurves", None)
                    if fcurves is not None and not callable(fcurves):
                        yield from fcurves
        except Exception:
            return
    try:
        for action in bpy.data.actions:
            for fc in _all_fcurves(action):
                for kp in fc.keyframe_points:
                    if kp.interpolation == "CONSTANT":
                        continue   # camera cuts / constraint switches stay exact
                    kp.interpolation = "BEZIER"
                    kp.handle_left_type = "AUTO_CLAMPED"
                    kp.handle_right_type = "AUTO_CLAMPED"
    except Exception:
        pass  # polish only; never block rendering
    bpy.context.view_layer.update()
    if args.setup_only:
        bpy.ops.wm.save_as_mainfile(filepath=str(Path(args.setup_only).resolve()))
        print(f"[engine] set up only: saved {args.setup_only}")
        return 0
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
