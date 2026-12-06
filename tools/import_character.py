#!/usr/bin/env python3
"""Turn a sculpted character model (.glb/.fbx/.obj) into a render-ready cast member.

    blender --background --factory-startup --python tools/import_character.py -- private_assets/Characters/<id>/<id>.json

Steps (all driven by the JSON config next to the model):
  1. import, move to our rig frame (feet on the floor, facing +X, leg length matching the
     physics rig) and decimate to a sane triangle count;
  2. colour it: every face gets a material from simple region rules (hair, skin, clothes...),
     with soft gradients and fabric texture;
  3. paint an animatable face in the skin shader: eyes with iris, pupil and highlights,
     eyelids that blink, eyes that look around, brows, a mouth that opens to talk, blush;
  4. add the standard skeleton (same bone names as the procedural characters) with smooth
     procedural weights, so the physics walk, IK feet and head moves drive it;
  5. save a .blend that blender_engine.py appends for every video.
"""
from __future__ import annotations
import json, math, sys
from pathlib import Path

import bpy
import bmesh

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def smoothstep(e0, e1, x):
    t = max(0.0, min(1.0, (x - e0) / (e1 - e0)))
    return t * t * (3 - 2 * t)


class Frame:
    """Source-model coordinates -> rig frame (metres of the 1.85 m reference rig, +X forward)."""

    def __init__(self, t):
        self.cx, self.cy, self.fz, self.s = t["center_x"], t["center_y"], t["floor_z"], t["scale"]

    def p(self, x, y, z):
        return (-(y - self.cy) * self.s, (x - self.cx) * self.s, (z - self.fz) * self.s)

    def face_yz(self, x, z):          # a front-projected face point: rig (Y, Z)
        return ((x - self.cx) * self.s, (z - self.fz) * self.s)


def import_blend_parts(path: Path, cfg):
    """Append every visible mesh of a .blend, with its modifiers applied (mirror, solidify,
    subdivision capped at cfg['max_subsurf']) and transforms baked in."""
    skip = [k.lower() for k in cfg.get("skip_objects", ["backup"])]
    with bpy.data.libraries.load(str(path), link=False) as (src, dst):
        dst.objects = [n for n in src.objects]
    meshes = []
    for o in dst.objects:
        if o is None or o.type != "MESH" or o.hide_render or any(k in o.name.lower() for k in skip):
            continue
        bpy.context.collection.objects.link(o)
        for m in o.modifiers:
            if m.type == "SUBSURF":
                m.levels = m.render_levels = min(m.render_levels, cfg.get("max_subsurf", 1))
        meshes.append(o)
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.convert(target="MESH")
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return meshes


def import_model(path: Path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ext = path.suffix.lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=str(path))
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=str(path))
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=str(path))
    else:
        raise SystemExit(f"unsupported model format: {ext}")
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    for o in bpy.data.objects:
        if o.type not in ("MESH",):
            bpy.data.objects.remove(o, do_unlink=True)
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    if len(meshes) > 1:
        bpy.ops.object.join()
    body = bpy.context.view_layer.objects.active
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return body


# ---------------------------------------------------------------------------
# materials
# ---------------------------------------------------------------------------
def _region_color(nt, coord, spec):
    """Colour socket for one region: flat colour, hair gradient, or fabric weave."""
    if spec.get("gradient"):            # e.g. hair: darker roots, lighter tips, a little streak noise
        lo, hi = spec["gradient"]
        sep = nt.nodes.new("ShaderNodeSeparateXYZ"); nt.links.new(coord.outputs["Object"], sep.inputs[0])
        noise = nt.nodes.new("ShaderNodeTexNoise"); noise.inputs["Scale"].default_value = 18.0
        nt.links.new(coord.outputs["Object"], noise.inputs["Vector"])
        mr = nt.nodes.new("ShaderNodeMapRange"); mr.inputs["From Min"].default_value = 1.65; mr.inputs["From Max"].default_value = 2.1
        nt.links.new(sep.outputs["Z"], mr.inputs["Value"])
        mix_f = nt.nodes.new("ShaderNodeMath"); mix_f.operation = "MULTIPLY_ADD"
        nt.links.new(noise.outputs["Fac"], mix_f.inputs[0]); mix_f.inputs[1].default_value = 0.5
        nt.links.new(mr.outputs["Result"], mix_f.inputs[2])
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.25; ramp.color_ramp.elements[0].color = (*lo, 1)
        ramp.color_ramp.elements[1].position = 1.0; ramp.color_ramp.elements[1].color = (*hi, 1)
        nt.links.new(mix_f.outputs[0], ramp.inputs["Fac"])
        return ramp.outputs["Color"]
    rgb = nt.nodes.new("ShaderNodeRGB"); rgb.outputs[0].default_value = (*spec["color"], 1)
    if not spec.get("fabric"):
        return rgb.outputs[0]
    noise = nt.nodes.new("ShaderNodeTexNoise"); noise.inputs["Scale"].default_value = 140.0
    noise.inputs["Detail"].default_value = 4.0
    nt.links.new(coord.outputs["Object"], noise.inputs["Vector"])
    mix = nt.nodes.new("ShaderNodeMixRGB"); mix.blend_type = "MULTIPLY"; mix.inputs["Fac"].default_value = 0.18
    nt.links.new(rgb.outputs[0], mix.inputs["Color1"])
    nt.links.new(noise.outputs["Fac"], mix.inputs["Color2"])
    return mix.outputs["Color"]


def build_body_material(cid, cfg, frame):
    """One material for the whole body. Region weights (smoothed per vertex, stored in colour
    attributes) are sharpened in the shader, so colour borders are clean curves, not sawteeth."""
    regions = list(cfg["materials"])
    m = bpy.data.materials.new(cid + "_body"); m.use_nodes = True
    nt = m.node_tree; bsdf = nt.nodes["Principled BSDF"]
    coord = nt.nodes.new("ShaderNodeTexCoord")
    weights = {}
    for i, name in enumerate(regions):
        attr = nt.nodes.new("ShaderNodeAttribute"); attr.attribute_name = f"reg{i // 4}"
        if i % 4 == 3:
            sock = attr.outputs["Alpha"]
        else:
            sep = nt.nodes.new("ShaderNodeSeparateColor"); nt.links.new(attr.outputs["Color"], sep.inputs[0])
            sock = sep.outputs[("Red", "Green", "Blue")[i % 4]]
        weights[name] = Expr(nt, sock).smooth(0.35, 0.65)
    col = None; rough = None; sheen = None
    for name in regions:
        spec = cfg["materials"][name]
        c = _region_color(nt, coord, spec)
        if name == "skin":
            c, ctrl = build_face(nt, c, cfg["face"], frame)
        if col is None:
            col = c; rough = Expr(nt, weights[name].sock) * 0 + spec.get("rough", 0.5)
            sheen = Expr(nt, weights[name].sock) * 0 + (0.15 if spec.get("fabric") else 0.0)
        else:
            col = _mix(nt, col, weights[name], c)
            rough = rough + (spec.get("rough", 0.5) - rough) * weights[name]
            sheen = sheen + ((0.15 if spec.get("fabric") else 0.0) - sheen) * weights[name]
    nt.links.new(col, bsdf.inputs["Base Color"])
    nt.links.new(rough.sock, bsdf.inputs["Roughness"])
    for key in ("Sheen Weight", "Sheen"):
        if key in bsdf.inputs:
            nt.links.new(sheen.sock, bsdf.inputs[key]); break
    if "skin" in weights:
        sss = weights["skin"] * cfg["materials"]["skin"].get("subsurface", 0.0)
        for key in ("Subsurface Weight", "Subsurface"):
            if key in bsdf.inputs:
                nt.links.new((sss * (1.0 if key == "Subsurface Weight" else 0.1)).sock, bsdf.inputs[key]); break
        bsdf.inputs["Subsurface Radius"].default_value = (1.0, 0.45, 0.3)
    return m


class Expr:
    """Tiny expression builder for shader math nodes: lets the face be written as formulas."""

    def __init__(self, nt, sock):
        self.nt, self.sock = nt, sock

    def _op(self, op, other=None, swap=False):
        n = self.nt.nodes.new("ShaderNodeMath"); n.operation = op
        a, b = (other, self) if swap else (self, other)
        for i, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, Expr):
                self.nt.links.new(v.sock, n.inputs[i])
            else:
                n.inputs[i].default_value = float(v)
        return Expr(self.nt, n.outputs[0])

    def __add__(self, o): return self._op("ADD", o)
    def __radd__(self, o): return self._op("ADD", o, True)
    def __sub__(self, o): return self._op("SUBTRACT", o)
    def __rsub__(self, o): return self._op("SUBTRACT", o, True)
    def __mul__(self, o): return self._op("MULTIPLY", o)
    def __rmul__(self, o): return self._op("MULTIPLY", o, True)
    def __truediv__(self, o): return self._op("DIVIDE", o)
    def sq(self): return self._op("MULTIPLY", self)
    def abs(self): return self._op("ABSOLUTE")
    def min(self, o): return self._op("MINIMUM", o)
    def max(self, o): return self._op("MAXIMUM", o)

    def smooth(self, e0, e1):
        """0 below e0, 1 above e1 (smoothstep)."""
        n = self.nt.nodes.new("ShaderNodeMapRange"); n.interpolation_type = "SMOOTHSTEP"
        self.nt.links.new(self.sock, n.inputs["Value"])
        for k, v in (("From Min", e0), ("From Max", e1)):
            if isinstance(v, Expr):
                self.nt.links.new(v.sock, n.inputs[k])
            else:
                n.inputs[k].default_value = float(v)
        return Expr(self.nt, n.outputs["Result"])


def _mix(nt, color_sock, fac: Expr, rgb):
    n = nt.nodes.new("ShaderNodeMixRGB"); n.blend_type = "MIX"
    nt.links.new(fac.sock, n.inputs["Fac"])
    nt.links.new(color_sock, n.inputs["Color1"])
    if isinstance(rgb, tuple) and len(rgb) == 3:
        n.inputs["Color2"].default_value = (*rgb, 1)
    else:
        nt.links.new(rgb, n.inputs["Color2"])
    return n.outputs["Color"]


def build_face(nt, base_col, face, frame: Frame):
    """Paint eyes, brows, mouth and blush into the skin material (front projection).

    Animatable inputs (Value nodes, keyed per frame by the renderer):
    blink 0..1, look_y/look_z -1..1, eye_size ~1, mouth_open 0..1, mouth_wide ~1, brow (m)."""
    s = frame.s
    ctrl = {}
    for name, default in (("blink", 0.0), ("look_y", 0.0), ("look_z", 0.0), ("eye_size", 1.0),
                          ("mouth_open", 0.0), ("mouth_wide", 1.0), ("brow", 0.0)):
        v = nt.nodes.new("ShaderNodeValue"); v.name = v.label = name; v.outputs[0].default_value = default
        ctrl[name] = Expr(nt, v.outputs[0])
    coord = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ"); nt.links.new(coord.outputs["Object"], sep.inputs[0])
    X, Y, Z = (Expr(nt, sep.outputs[k]) for k in ("X", "Y", "Z"))
    front_x = -(face["front_min_y"] - frame.cy) * s
    front = X.smooth(front_x - 0.02, front_x + 0.02)            # only the front of the head
    col = base_col

    # cheeks: soft pink gradient
    for cx, cz in face["cheeks"]:
        cy_, cz_ = frame.face_yz(cx, cz)
        d = ((Y - cy_).sq() + (Z - cz_).sq()) / (0.022 * s) ** 2
        col = _mix(nt, col, (1 - d.smooth(0.0, 1.0)) * front * 0.45, (0.95, 0.30, 0.30))

    rx, rz = face["eye_radius"][0] * s, face["eye_radius"][1] * s
    ri = face["iris_radius"] * s
    for ex, ez in face["eyes"]:
        cy_, cz_ = frame.face_yz(ex, ez)
        erx = ctrl["eye_size"] * rx; erz = ctrl["eye_size"] * rz
        d = (Y - cy_).sq() / erx.sq() + (Z - cz_).sq() / erz.sq()
        inside = (1 - d.smooth(0.9, 1.0)) * front
        lid = cz_ + erz * (1 - 2 * ctrl["blink"])                # eyelid edge moves down when blinking
        open_ = 1 - (Z - lid).smooth(-0.0006 * s, 0.0006 * s)
        visible = inside * open_
        # brow: a thick soft arc above the eye
        by = cz_ + rz + 0.0055 * s + ctrl["brow"] * s
        bd = (Y - cy_).sq() / (rx * 1.25) ** 2 + ((Z - by) + (Y - cy_).sq() * (2.2 / s)).sq() / (0.0042 * s) ** 2
        col = _mix(nt, col, (1 - bd.smooth(0.7, 1.0)) * front, tuple(face["brow_color"]))
        col = _mix(nt, col, visible, (0.97, 0.97, 0.97))       # eye white
        iy = cy_ + ctrl["look_y"] * rx * 0.35
        iz = cz_ - 0.12 * rz + ctrl["look_z"] * rz * 0.25
        di = ((Y - iy).sq() + (Z - iz).sq()) / (ri * ri)
        iris_c = nt.nodes.new("ShaderNodeMixRGB"); iris_c.blend_type = "MIX"   # iris gradient: lighter at the bottom
        iris_c.inputs["Color1"].default_value = (*face["iris_color"], 1)
        iris_c.inputs["Color2"].default_value = (*(min(1.0, c * 3.2 + 0.03) for c in face["iris_color"]), 1)
        nt.links.new(((iz - Z) / ri).smooth(-0.2, 1.0).sock, iris_c.inputs["Fac"])
        col = _mix(nt, col, (1 - di.smooth(0.85, 1.0)) * visible, iris_c.outputs["Color"])
        col = _mix(nt, col, (1 - di.smooth(0.18, 0.26)) * visible, (0.005, 0.004, 0.004))   # pupil
        for hy, hz, hr in ((0.35, 0.40, 0.30), (-0.30, -0.35, 0.14)):                      # catch-lights
            dh = ((Y - (iy + hy * ri)).sq() + (Z - (iz + hz * ri)).sq()) / (hr * ri) ** 2
            col = _mix(nt, col, (1 - dh.smooth(0.6, 1.0)) * visible, (1.0, 1.0, 1.0))
        # dark upper lash line that follows the lid
        upper = (Z - (cz_ - 0.15 * erz)).smooth(0.0, 0.0005 * s)
        ring = d.smooth(0.82, 0.95) * (1 - d.smooth(1.02, 1.18)) * upper * open_
        lidline = (1 - ((Z - lid).abs()).smooth(0.0006 * s, 0.0016 * s)) * (1 - d.smooth(0.95, 1.1))
        col = _mix(nt, col, (ring.max(lidline)) * front, (0.02, 0.012, 0.01))

    # mouth: a smile line that opens into a mouth with a tongue
    my, mz = frame.face_yz(*face["mouth"])
    hw = face["mouth_half_width"] * s * ctrl["mouth_wide"]
    u = (Y - my) / hw                                            # -1..1 across the mouth
    curve = mz + u.sq() * (0.0035 * s)                          # corners turned up
    depth = 0.0012 * s + ctrl["mouth_open"] * (0.010 * s)
    lower = curve - depth * (1 - u.sq()).max(0.0)
    across = 1 - u.abs().smooth(0.85, 1.0)
    in_mouth = (1 - (Z - curve).smooth(0.0, 0.0007 * s)) * (Z - lower).smooth(-0.0007 * s, 0.0) * across * front
    col = _mix(nt, col, in_mouth, (0.30, 0.04, 0.05))
    tongue = in_mouth * (1 - (Z - (lower + 0.35 * depth)).smooth(0.0, 0.0008 * s)) * ctrl["mouth_open"].min(1.0)
    col = _mix(nt, col, tongue, (0.85, 0.30, 0.32))
    return col, ctrl


def _rule_matches(rule, x, y, z, nx, ny, nz):
    for key, val in rule.items():
        if key == "material":
            continue
        if key.endswith("_min") or key.endswith("_max"):
            axis, bound = key.rsplit("_", 1)
            if axis == "abs_x":
                v = abs(x - rule.get("abs_x_from", 0.0))
            else:
                v = {"x": x, "y": y, "z": z, "n_x": nx, "n_y": ny, "n_z": nz}.get(axis)
            if v is None:
                continue
            if (bound == "min" and v < val) or (bound == "max" and v > val):
                return False
        elif key == "radial":
            cx, cy = val["center"]
            if math.hypot(x - cx, y - cy) > val["max"]:
                return False
    return True


def assign_regions(body, cfg, smooth_iterations=3):
    """Per-vertex region weights (one-hot from the rules, then neighbour-averaged)."""
    regions = list(cfg["materials"])
    me = body.data
    n = len(me.vertices)
    w = [[0.0] * len(regions) for _ in range(n)]
    for v in me.vertices:
        x, y, z = v.co; nx, ny, nz = v.normal
        for rule in cfg["regions"]:
            if _rule_matches(rule, x, y, z, nx, ny, nz):
                w[v.index][regions.index(rule["material"])] = 1.0
                break
    nbr = [[] for _ in range(n)]
    for e in me.edges:
        a, b = e.vertices
        nbr[a].append(b); nbr[b].append(a)
    for _ in range(smooth_iterations):
        w = [[(w[i][k] * 2 + sum(w[j][k] for j in nbr[i])) / (2 + len(nbr[i])) for k in range(len(regions))]
             for i in range(n)]
    for g in range((len(regions) + 3) // 4):
        attr = me.color_attributes.new(f"reg{g}", "FLOAT_COLOR", "POINT")
        for i in range(n):
            vals = (w[i][g * 4:(g + 1) * 4] + [0.0, 0.0, 0.0, 0.0])[:4]
            attr.data[i].color = vals


# ---------------------------------------------------------------------------
# skeleton + weights
# ---------------------------------------------------------------------------
def build_rig(cid, cfg, frame: Frame):
    j = {k: frame.p(*v) for k, v in cfg["joints"].items()}
    arms_deform = bool(cfg.get("arms_deform", False))
    arm_data = bpy.data.armatures.new(cid + "_rig")
    arm = bpy.data.objects.new(cid + "_rig", arm_data)
    bpy.context.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    def bone(name, head, tail, parent=None, connect=False, deform=True):
        b = arm_data.edit_bones.new(name); b.head = head; b.tail = tail
        if parent:
            b.parent = arm_data.edit_bones[parent]; b.use_connect = connect
        b.use_deform = deform
        return b
    bone("hips", j["hips"], j["chest"][:2] + (j["hips"][2] + 0.18,))
    bone("spine", arm_data.edit_bones["hips"].tail, j["neck"], "hips", True)
    bone("head", j["neck"], j["head_top"], "spine", True)
    for s in ("L", "R"):
        # arms deform only on T-pose models; sculpted crossed arms stay part of the chest
        bone(f"upper_arm.{s}", j[f"shoulder.{s}"], j[f"elbow.{s}"], "spine", deform=arms_deform)
        bone(f"forearm.{s}", j[f"elbow.{s}"], j[f"hand.{s}"], f"upper_arm.{s}", True, deform=arms_deform)
        bone(f"thigh.{s}", j[f"thigh.{s}"], j[f"knee.{s}"], "hips")
        bone(f"shin.{s}", j[f"knee.{s}"], j[f"ankle.{s}"], f"thigh.{s}", True)
        a = j[f"ankle.{s}"]
        bone(f"foot.{s}", a, (a[0] + 0.17, a[1], max(0.03, a[2] - 0.07)), f"shin.{s}", True)
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm


def skin_weights(body, arm, cfg, frame: Frame, arm_weights=None):
    """Smooth procedural weights from the joint layout (robust on sculpted/AI meshes,
    where automatic bone-heat weights often fail)."""
    J = cfg["joints"]
    s = frame.s
    def rz(name): return frame.p(*J[name])[2]
    hip_z, knee_l, knee_r = rz("hips"), rz("knee.L"), rz("knee.R")
    ankle_l, ankle_r = rz("ankle.L"), rz("ankle.R")
    neck_z = rz("neck"); waist_z = hip_z + 0.10 * s
    split_y = 0.5 * (frame.p(*J["thigh.L"])[1] + frame.p(*J["thigh.R"])[1])
    crotch = hip_z - 0.035 * s
    names = ["hips", "spine", "head", "thigh.L", "shin.L", "foot.L", "thigh.R", "shin.R", "foot.R"]
    if arm_weights:
        names += ["upper_arm.L", "forearm.L", "upper_arm.R", "forearm.R"]
    groups = {n: body.vertex_groups.new(name=n) for n in names}
    for v in body.data.vertices:
        x, y, z = v.co
        w = {}
        aw = arm_weights[v.index] if arm_weights else None
        if aw and aw[0] > 0:
            a, side, t = aw
            e = smoothstep(-0.04, 0.04, t)                 # t < 0 upper arm, t > 0 forearm (elbow at 0)
            w[f"upper_arm.{side}"] = a * (1 - e)
            w[f"forearm.{side}"] = a * e
            if a >= 0.999:
                for name, val in w.items():
                    groups[name].add([v.index], val, "REPLACE")
                continue
        side = "L" if y > split_y else "R"
        knee = knee_l if side == "L" else knee_r
        ankle = ankle_l if side == "L" else ankle_r
        leg = 1 - smoothstep(crotch - 0.02 * s, crotch + 0.05 * s, z)       # 1 on the legs, 0 on the body
        if abs(y - split_y) < 0.02 * s and z > crotch:                         # crotch seam stays with the hips
            leg *= 0.5
        if leg > 0:
            k = smoothstep(knee - 0.03 * s, knee + 0.03 * s, z)               # thigh above the knee
            a = smoothstep(ankle - 0.012 * s, ankle + 0.012 * s, z)           # shin above the ankle
            w[f"thigh.{side}"] = leg * k
            w[f"shin.{side}"] = leg * (1 - k) * a
            w[f"foot.{side}"] = leg * (1 - a)
        body_w = 1 - leg
        if body_w > 0:
            sp = smoothstep(waist_z - 0.03 * s, waist_z + 0.05 * s, z)
            hd = smoothstep(neck_z - 0.005 * s, neck_z + 0.03 * s, z)
            # hood, collar and backpack around the neck follow the chest, not the head
            if x < -0.06 * s or abs(y) > 0.10 * s:
                hd *= smoothstep(neck_z + 0.02 * s, neck_z + 0.05 * s, z)
            w["hips"] = body_w * (1 - sp)
            w["spine"] = body_w * sp * (1 - hd)
            w["head"] = body_w * sp * hd
        if aw and aw[0] > 0:                               # blend zone at the shoulder
            for k in list(w):
                if not k.startswith(("upper_arm", "forearm")):
                    w[k] *= (1 - aw[0])
        tot = sum(w.values()) or 1.0
        for name, val in w.items():
            if val > 1e-4:
                groups[name].add([v.index], val / tot, "REPLACE")
    body.parent = arm
    mod = body.modifiers.new("Armature", "ARMATURE"); mod.object = arm


def lower_tpose_arms(body, cfg):
    """Rotate T-pose arms down into a relaxed rest pose (smoothly blended at the shoulder).

    Returns per-vertex (arm weight, side, signed distance from the elbow along the arm,
    normalised by arm length) for skinning. Coordinates: source model, arms along +-X."""
    tp = cfg["tpose"]
    sx, sz = tp["shoulder_x"], tp["shoulder_z"]
    b0, b1 = tp["blend"]
    ang = math.radians(tp.get("down_deg", 72))
    elbow_d, arm_len = tp["elbow_dist"], tp["arm_length"]
    prof = tp.get("profile")
    if prof:            # the original thin-arm band, for the shoulder zone inside the armpit
        band0 = tuple(tp.get("band0") or (tp["arm_z_min"], tp["arm_z_max"]))
    out = []
    for v in body.data.vertices:
        x, y, z = v.co
        if not (tp["arm_z_min"] <= z <= tp["arm_z_max"]) or abs(x) < b0:
            out.append(None); continue
        if prof and abs(x) > prof[0][0]:
            lo, hi = _band_at(prof, abs(x))
            if not (lo <= z <= hi):
                out.append(None); continue
        elif prof and not (band0[0] <= z <= band0[1]):     # shoulder zone: the thin-arm band only
            out.append(None); continue
        side = "L" if x > 0 else "R"          # source +X becomes rig +Y = character's left
        sg = 1 if x > 0 else -1
        a = smoothstep(b0, b1, abs(x))
        lx, lz = abs(x) - sx, z - sz            # relative to the shoulder pivot
        th = -ang * a                            # rotate down (towards -Z)
        nx = lx * math.cos(th) - lz * math.sin(th)
        nz = lx * math.sin(th) + lz * math.cos(th)
        v.co = (sg * (sx + nx), y, sz + nz)
        out.append((a, side, (lx - elbow_d) / arm_len))
    return out


def _band_at(prof, x):
    """Arm cross-section (z low, z high) at distance x from the centre (linear between samples)."""
    if x <= prof[0][0]:
        return prof[0][1], prof[0][2]
    for a, b in zip(prof, prof[1:]):
        if x <= b[0]:
            t = (x - a[0]) / max(b[0] - a[0], 1e-9)
            return a[1] + t * (b[1] - a[1]), a[2] + t * (b[2] - a[2])
    return prof[-1][1], prof[-1][2]


def _arm_surfaces(body, ad):
    """Per side, the vertices of the arm below the armpit: the connected surface (pieces split along
    texture seams joined back by position) that grows from the slices where the arm is clearly
    apart from the body. A thigh the hand rests on is a different surface, so it is never taken."""
    import bmesh as _bm
    vs = body.data.vertices
    span = max(1e-6, max(abs(v.co.z) for v in vs) + max(abs(v.co.x) for v in vs))
    q = 1e-4 * span
    key = [(round(v.co.x / q), round(v.co.y / q), round(v.co.z / q)) for v in vs]
    parent = {}
    def find(a):
        while parent.setdefault(a, a) != a:
            parent[a] = parent[parent[a]]; a = parent[a]
        return a
    out = {}
    for side, sg in (("L", 1), ("R", -1)):
        a = ad[side]
        clear = [(z0, z1, e) for z0, z1, e, *hit in a["edges"] if hit and hit[0]]
        pit = max(z0 for z0, _z1, _e in clear)          # below the top slice where the arm is still apart
        parent.clear()
        for e in body.data.edges:
            i, j = e.vertices
            if vs[i].co.z < pit and vs[j].co.z < pit and vs[i].co.x * sg > 0 and vs[j].co.x * sg > 0:
                ra, rb = find(key[i]), find(key[j])
                if ra != rb:
                    parent[ra] = rb
        seeds = set()
        for idx, v in enumerate(vs):
            if v.co.x * sg > 0 and any(z0 <= v.co.z < z1 and abs(v.co.x) > e for z0, z1, e in clear):
                seeds.add(find(key[idx]))
        members = set()
        for idx, v in enumerate(vs):
            if v.co.z < pit and v.co.x * sg > 0 and find(key[idx]) in seeds:
                members.add(idx)
        # a surface fused with the body (one sculpt) would reach the middle: keep the outer part only
        fused = sum(1 for idx in members if abs(vs[idx].co.x) < 0.5 * abs(a["shoulder"][0])) > 0.15 * max(1, len(members))
        out[side] = (members, fused, pit)
        print(f"[import_character] arm {side}: {len(members)} vertices below the armpit"
              f"{' (fused with the body: split by position)' if fused else ''}; {len(seeds)} seed surfaces")
    return out


def arms_down_weights(body, cfg):
    """Arms that already hang at the sides (measured by tools/auto_character.py): no reposing, just
    which vertices are arm, blended into the chest at the shoulder. Same output as lower_tpose_arms."""
    ad = cfg["arms_down"]
    surf = _arm_surfaces(body, ad)
    out = []
    for idx, v in enumerate(body.data.vertices):
        x, y, z = v.co
        side = "L" if x > 0 else "R"
        a = ad[side]
        sx, sz = abs(a["shoulder"][0]), a["shoulder"][1]
        ez, hz = a["elbow"][1], a["hand"][1]
        r, pit = a["radius"], a["armpit_z"]
        members, fused, cut = surf[side]
        w = 0.0
        if cut <= z < pit:                               # the thin band above the cut: by position
            edge = next((e for z0, z1, e, *_h in a["edges"] if z0 <= z < z1), None)
            w = smoothstep(edge - 0.15 * r, edge + 0.15 * r, abs(x)) if edge is not None else 0.0
        elif z < pit:
            if idx in members:
                w = 1.0
                if fused:                                # one fused sculpt: also split by position
                    edge = next((e for z0, z1, e, *_h in a["edges"] if z0 <= z < z1), None)
                    w = smoothstep(edge - 0.15 * r, edge + 0.15 * r, abs(x)) if edge is not None else 0.0
        elif z <= sz + r:                                # shoulder cap: blend into the chest
            w = (1 - smoothstep(pit, sz + r, z)) * smoothstep(sx - 1.4 * r, sx - 0.4 * r, abs(x))
        if w <= 0:
            out.append(None); continue
        out.append((w, side, (ez - z) / max(1e-6, sz - hz)))
    return out


def smooth_fused_arms(body, cfg, arm_w, iterations=12):
    """Where a sculpt fused the hanging arm to the body (inner arm against the side, hand against the
    hip), faces join arm and body with a hard weight jump and would stretch into strings when the arm
    lifts. Smooth the arm weight over the mesh (texture-seam splits joined by position): the clear
    arm core stays 1, the torso core stays 0, the skin between stretches gradually like a real armpit."""
    ad = cfg["arms_down"]
    vs = body.data.vertices
    span = max(1e-6, max(abs(v.co.z) for v in vs) + max(abs(v.co.x) for v in vs))
    q = 1e-4 * span
    key = [(round(v.co.x / q), round(v.co.y / q), round(v.co.z / q)) for v in vs]
    nbr = {}
    for e in body.data.edges:
        a, b = key[e.vertices[0]], key[e.vertices[1]]
        if a != b:
            nbr.setdefault(a, set()).add(b); nbr.setdefault(b, set()).add(a)
    w = {}
    side_of = {}
    for i, v in enumerate(vs):
        e = arm_w[i]
        w[key[i]] = max(w.get(key[i], 0.0), e[0] if e else 0.0)
        side_of[key[i]] = "L" if v.co.x > 0 else "R"
    fixed = {}
    zof = {key[i]: vs[i].co for i in range(len(vs))}
    for k, co in zof.items():
        a = ad[side_of[k]]
        if co.z > a["shoulder"][1] + a["radius"]:
            fixed[k] = 0.0                                   # above the shoulder: never arm
            continue
        edge = next((ee for z0, z1, ee, *_h in a["edges"] if z0 <= co.z < z1), None)
        if edge is None:
            continue
        if abs(co.x) > edge + 0.8 * a["radius"]:
            fixed[k] = 1.0                                   # clearly arm
        elif abs(co.x) < edge - 1.5 * a["radius"]:
            fixed[k] = 0.0                                   # clearly body
    band = [k for k in w if k not in fixed and k in nbr and (w[k] > 0 or any(w.get(n, 0) > 0 for n in nbr[k]))]
    for k, val in fixed.items():
        if k in w:
            w[k] = val
    for _ in range(iterations):
        new = {k: 0.5 * w[k] + 0.5 * sum(w[n] for n in nbr[k]) / len(nbr[k]) for k in band}
        w.update(new)
    changed = 0
    for i, v in enumerate(vs):
        k = key[i]
        if k not in band:
            continue
        a = ad[side_of[k]]
        val = w[k]
        old = arm_w[i]
        if val <= 1e-3:
            if old:
                arm_w[i] = None; changed += 1
            continue
        t = (a["elbow"][1] - v.co.z) / max(1e-6, a["shoulder"][1] - a["hand"][1])
        arm_w[i] = (min(1.0, val), side_of[k], t); changed += 1
    print(f"[import_character] arms: weights smoothed on {len(band)} skin points where arm and body meet ({changed} changed)")
    return arm_w


def tpose_joints(cfg):
    """Shoulder/elbow/hand joints of the lowered arms, in source coordinates."""
    tp = cfg["tpose"]; ang = math.radians(tp.get("down_deg", 72))
    sx, sz, y = tp["shoulder_x"], tp["shoulder_z"], tp.get("arm_y", 0.0)
    j = {}
    for side, sg in (("L", 1), ("R", -1)):
        for name, d in (("shoulder", 0.0), ("elbow", tp["elbow_dist"]), ("hand", tp["wrist_dist"])):
            j[f"{name}.{side}"] = [sg * (sx + d * math.cos(ang)), y, sz - d * math.sin(ang)]
    return j


def build_parts_character(cid, cfg, frame):
    """Multi-part T-pose model (.blend): keep its materials, lower and rig the arms, keep eyes and
    jaw pieces separate so they can blink and talk."""
    meshes = import_blend_parts(ROOT / cfg["source"], cfg)
    for o in meshes:                                  # thin out over-detailed parts (e.g. shoes)
        tris = sum(len(p.vertices) - 2 for p in o.data.polygons)
        cap = cfg.get("max_part_tris", 12000)
        if tris > cap:
            bpy.context.view_layer.objects.active = o
            d = o.modifiers.new("dec", "DECIMATE"); d.ratio = cap / tris
            bpy.ops.object.modifier_apply(modifier="dec")
    for mat_name, like in cfg.get("recolor", {}).items():     # e.g. hide a brand logo
        m, ref = bpy.data.materials.get(mat_name), bpy.data.materials.get(like)
        if m and ref and m.use_nodes and ref.use_nodes:
            src = ref.node_tree.nodes.get("Principled BSDF"); dst = m.node_tree.nodes.get("Principled BSDF")
            if src and dst:
                dst.inputs["Base Color"].default_value = src.inputs["Base Color"].default_value[:]
    face_cfg = cfg.get("face_parts", {})
    separate = set(face_cfg.get("eyes", [])) | set(face_cfg.get("jaw", []))
    keep = [o for o in meshes if o.name in separate]
    join = [o for o in meshes if o.name not in separate]
    bpy.ops.object.select_all(action="DESELECT")
    for o in join:
        o.select_set(True)
    bpy.context.view_layer.objects.active = join[0]
    bpy.ops.object.join()
    body = bpy.context.view_layer.objects.active
    cfg = dict(cfg)
    arm_w = None
    if cfg.get("tpose"):                             # T-pose: lower the arms, they get their own bones
        arm_w = lower_tpose_arms(body, cfg)
        cfg["joints"] = {**cfg["joints"], **tpose_joints(cfg)}
    elif cfg.get("arms_down"):                       # arms already down at the sides: their own bones
        arm_w = arms_down_weights(body, cfg)
        arm_w = smooth_fused_arms(body, cfg, arm_w)
    for o in [body] + keep:                          # into the rig frame
        bm = bmesh.new(); bm.from_mesh(o.data)
        for v in bm.verts:
            v.co = frame.p(*v.co)
        bm.to_mesh(o.data); bm.free()
        for poly in o.data.polygons:
            poly.use_smooth = True
    body.name = cid + "_body"
    arm = build_rig(cid, cfg, frame)
    skin_weights(body, arm, cfg, frame, arm_weights=[w if w else None for w in arm_w] if arm_w else None)
    names = {"eyes": [], "jaw": []}
    for o in keep:
        bpy.ops.object.select_all(action="DESELECT"); o.select_set(True)
        bpy.context.view_layer.objects.active = o
        bpy.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="BOUNDS")
        kind = "eyes" if o.name in face_cfg.get("eyes", []) else "jaw"
        o.name = f"{cid}_{kind}_{o.name}".replace(" ", "_")
        names[kind].append(o.name)
        mw = o.matrix_world.copy()
        o.parent = arm; o.parent_type = "BONE"; o.parent_bone = "head"
        o.matrix_world = mw
    arm["face_kind"] = "parts"
    arm["face_eyes"] = names["eyes"]; arm["face_jaw"] = names["jaw"]
    arm["jaw_drop"] = face_cfg.get("jaw_drop", 0.012) * frame.s
    return body, arm, cfg


# ---------------------------------------------------------------------------
def main():
    cfg_path = Path(sys.argv[sys.argv.index("--") + 1])
    cfg = json.loads(cfg_path.read_text())
    cid = cfg["id"]
    frame = Frame(cfg["transform"])
    if cfg.get("pipeline") == "parts":
        bpy.ops.wm.read_factory_settings(use_empty=True)
        body, arm, cfg = build_parts_character(cid, cfg, frame)
        return _finish(cid, cfg, frame, body, arm)
    body = import_model(ROOT / cfg["source"])
    me = body.data
    # colour regions are decided in source coordinates (where the config was measured)
    tris = sum(len(p.vertices) - 2 for p in me.polygons)
    if tris > cfg.get("decimate_tris", 70000):
        dec = body.modifiers.new("dec", "DECIMATE"); dec.ratio = cfg["decimate_tris"] / tris
        bpy.ops.object.modifier_apply(modifier="dec")
    assign_regions(body, cfg)
    # move into the rig frame
    bm = bmesh.new(); bm.from_mesh(me)
    for v in bm.verts:
        v.co = frame.p(*v.co)
    bm.to_mesh(me); bm.free()
    for p in me.polygons:
        p.use_smooth = True
    try:
        me.use_auto_smooth = True; me.auto_smooth_angle = math.radians(60)
    except AttributeError:
        pass
    body.name = cid + "_body"; me.name = cid + "_body"
    me.materials.clear(); me.materials.append(build_body_material(cid, cfg, frame))
    arm = build_rig(cid, cfg, frame)
    skin_weights(body, arm, cfg, frame)
    arm["face_kind"] = "shader"
    return _finish(cid, cfg, frame, body, arm)


def _finish(cid, cfg, frame, body, arm):
    me = body.data
    # hand anchors (props attach here)
    for s in ("L", "R"):
        e = bpy.data.objects.new(f"{cid}_hand.{s}", None); bpy.context.collection.objects.link(e)
        e.location = frame.p(*cfg["joints"][f"hand.{s}"]); e.parent = arm
        # sculpted crossed arms are fixed to the chest, so their hands ride on the spine bone
        e.parent_type = "BONE"; e.parent_bone = f"forearm.{s}" if cfg.get("arms_deform") else "spine"
        e.matrix_world = __import__("mathutils").Matrix.Translation(frame.p(*cfg["joints"][f"hand.{s}"]))
    height = max(v.co.z for v in me.vertices)
    arm["rig_height"] = height
    out = ROOT / cfg["output"]
    out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out), compress=True)
    print(json.dumps({"saved": str(out), "triangles": sum(len(p.vertices) - 2 for p in me.polygons),
                      "rig_height": round(height, 3)}))


if __name__ == "__main__":
    main()
