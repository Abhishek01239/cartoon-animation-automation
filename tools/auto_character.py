#!/usr/bin/env python3
"""Fully automatic character import: any model file in, a render-ready cast member out.

    blender --background --factory-startup --python tools/auto_character.py -- \
        --source path/to/model.(blend|glb|gltf|fbx|obj) --id tom [--out private_assets/Characters/tom]

No hand-written config is needed. The script works out everything itself:

* RIGGED models (Character Creator, Mixamo, Auto-Rig Pro, Rigify, Unreal-style...):
  the model's own skin weights are mapped onto our 13 animation bones by bone name and
  position; joint positions come from its skeleton; T/A-pose arms are lowered with those
  weights (shape keys included); the face is driven by its own shape keys (ARKit /
  Character Creator / VRM style names: blink, jawOpen, smile, brows, eye look...).
* UNRIGGED models: the body is measured from the mesh (floor, crotch, knees, neck, T-pose
  arms, armpits) and rigged with procedural weights; separate eye / teeth / tongue parts
  become a blinking, talking face.

Every model also gets: junk removed (cameras, lights, widgets, floors), materials rebuilt
as clean Principled shaders from the base-colour / opacity / normal textures, textures
shrunk and packed (the file has to fit in git), over-dense parts decimated, brand logos
flagged and painted over, a check sheet rendered, and a report with every check.

Output: <out>/<id>.blend, <out>/<id>_check.png, <out>/<id>_report.json
"""
from __future__ import annotations
import argparse, json, math, re, sys, tempfile, zlib
from pathlib import Path

import bpy
import bmesh
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import import_character as ic          # noqa: E402  (shared rig / weight / parts helpers)

ROOT = Path(__file__).resolve().parent.parent
LEG = 0.70                      # thigh joint -> ankle length of the physics rig
TARGET_ARM_DOWN = 75.0          # degrees below horizontal for the relaxed rest pose
MAX_TRIS = 150_000
MAX_TEX = 1024
JUNK = ("wgt", "widget", "cs_", "plane", "ground", "floor", "backdrop", "background", "bone_shape",
        "landmark", "proxy", "collider", "bbox", "boundingbox", "shadow_catcher")
LOGO_WORDS = ("logo", "brand", "nike", "adidas", "puma", "swoosh", "tick", "decal", "emblem", "trademark")
OUR_BONES = ["hips", "spine", "head", "thigh.L", "shin.L", "foot.L", "thigh.R", "shin.R", "foot.R",
             "upper_arm.L", "forearm.L", "upper_arm.R", "forearm.R"]
REPORT = {"warnings": [], "checks": {}}


def warn(msg):
    REPORT["warnings"].append(msg)
    print("[auto_character] WARNING:", msg)


def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


# ---------------------------------------------------------------------------
# 1. load
# ---------------------------------------------------------------------------
def load_source(path: Path):
    ext = path.suffix.lower()
    if ext == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if ext in (".glb", ".gltf"):
            bpy.ops.import_scene.gltf(filepath=str(path))
        elif ext == ".fbx":
            bpy.ops.import_scene.fbx(filepath=str(path), automatic_bone_orientation=True)
        elif ext == ".obj":
            bpy.ops.wm.obj_import(filepath=str(path))
        elif ext in (".dae",):
            bpy.ops.wm.collada_import(filepath=str(path))
        else:
            raise SystemExit(f"unsupported model format: {ext}")
    sc = bpy.context.scene
    for o in list(sc.objects):              # stop any animation from moving things around
        if o.animation_data:
            o.animation_data.action = None
            for d in list(o.animation_data.drivers):
                o.animation_data.drivers.remove(d)
    sc.frame_set(sc.frame_start)


def is_junk(o):
    n = o.name.lower()
    # junk helpers, plus Character Creator's invisible eye shadow / tear layers
    return any(k in n for k in JUNK) or "occlusion" in n or "tearline" in n


def visible_meshes():
    out = []
    for o in bpy.context.scene.objects:
        if o.type != "MESH" or o.hide_render or is_junk(o) or len(o.data.polygons) == 0:
            continue
        try:
            if not o.visible_get() and not any(m.type == "ARMATURE" for m in o.modifiers):
                continue
        except RuntimeError:
            pass
        out.append(o)
    return out


def armature_of(o):
    for m in o.modifiers:
        if m.type == "ARMATURE" and m.object is not None:
            return m.object
    if o.parent and o.parent.type == "ARMATURE" and o.parent_type in ("ARMATURE", "OBJECT"):
        return o.parent if o.vertex_groups else None
    return None


def bake_to_world(o):
    """Mesh data in world space (shape keys too), object transform reset, no parent."""
    if o.data.users > 1:
        o.data = o.data.copy()
    mw = o.matrix_world.copy()
    o.parent = None
    o.data.transform(mw, shape_keys=True)
    o.matrix_world = Matrix.Identity(4)
    if o.data.shape_keys and o.data.shape_keys.animation_data:
        o.data.shape_keys.animation_data_clear()
    o.animation_data_clear()


def coords(o, key=None):
    data = key.data if key is not None else o.data.vertices
    return [tuple(d.co) for d in data]


# ---------------------------------------------------------------------------
# 2. orientation: make the character face -Y (glTF / Blender front), Z up, centred
# ---------------------------------------------------------------------------
def all_points(meshes, step=1):
    pts = []
    for o in meshes:
        vs = o.data.vertices
        pts.extend(tuple(vs[i].co) for i in range(0, len(vs), step))
    return pts


def fix_orientation(meshes, face_hint=None):
    """Up axis: the longest side when the model is clearly lying down. Front: towards the eyes
    (face_hint) or, failing that, towards the toes of the feet."""
    pts = all_points(meshes, max(1, sum(len(o.data.vertices) for o in meshes) // 40000))
    ext = [max(p[i] for p in pts) - min(p[i] for p in pts) for i in range(3)]
    rot = Matrix.Identity(4)
    if ext[1] > 1.6 * ext[2] and ext[1] >= ext[0]:         # Y-up file imported without conversion
        rot = Matrix.Rotation(math.radians(90), 4, "X")
    elif ext[0] > 1.6 * ext[2] and ext[0] > 1.8 * ext[1]:
        pass                                               # T-pose: wide, not lying down
    if rot != Matrix.Identity(4):
        for o in meshes:
            o.data.transform(rot, shape_keys=True)
        warn("model was lying down (Y-up file); stood it up")
    pts = all_points(meshes, max(1, sum(len(o.data.vertices) for o in meshes) // 40000))
    zmin = min(p[2] for p in pts); zmax = max(p[2] for p in pts); h = zmax - zmin
    painted = None
    if face_hint is None:                                  # painted eyes say where the front is
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import painted_face
            painted = painted_face.facing_from_face(meshes, zmax, h)
        except Exception as e:
            warn(f"could not look for a painted face to find the front ({e})")
    if face_hint is not None:
        fx, fy = face_hint
    elif painted is not None:
        fx, fy = painted
        REPORT["checks"]["front_from"] = "painted eyes"
    else:                                                  # feet stick out to the front
        feet = [p for p in pts if p[2] < zmin + 0.06 * h]
        cx = sum(p[0] for p in pts) / len(pts); cy = sum(p[1] for p in pts) / len(pts)
        fx = sum(p[0] for p in feet) / max(1, len(feet)) - cx
        fy = sum(p[1] for p in feet) / max(1, len(feet)) - cy
    ang = math.atan2(fy, fx)                               # direction the character faces
    turn = (-math.pi / 2) - ang                            # rotate so it faces -Y
    snap = round(turn / (math.pi / 2)) * (math.pi / 2)     # models face an axis; avoid tiny skews
    if abs(math.remainder(snap, 2 * math.pi)) > 1e-6:
        r = Matrix.Rotation(snap, 4, "Z")
        for o in meshes:
            o.data.transform(r, shape_keys=True)
        REPORT["checks"]["turned_deg"] = round(math.degrees(snap))
    return h


# ---------------------------------------------------------------------------
# 3. rigged models: map their bones onto ours
# ---------------------------------------------------------------------------
def bone_category(name):
    n = name.lower()
    t = norm(name)
    if any(k in t for k in ("toe", "foot", "ball", "heel", "ankle")):
        return "foot"
    if any(k in t for k in ("upleg", "upperleg", "thigh", "hipjoint")):
        return "thigh"
    if any(k in t for k in ("calf", "shin", "knee", "lowerleg", "leg")):
        return "shin"
    if any(k in t for k in ("finger", "thumb", "index", "middle", "ring", "pinky", "little", "hand",
                            "wrist", "palm", "carpal", "forearm", "lowerarm", "elbow", "ulna", "radius")):
        return "forearm"
    if any(k in t for k in ("upperarm", "arm", "humerus")):
        return "upper_arm"
    if any(k in t for k in ("clavicle", "shoulder", "collar", "scapula")):
        return "spine"
    if any(k in t for k in ("neck", "head", "face", "jaw", "eye", "lid", "brow", "lip", "nose", "cheek",
                            "chin", "tongue", "teeth", "tooth", "forehead", "temple", "ear", "hair",
                            "mouth", "skull", "faceit", "facial")):
        return "head"
    if any(k in t for k in ("spine", "chest", "waist", "torso", "breast", "belly", "abdomen", "rib",
                            "back", "body")):
        return "spine"
    if any(k in t for k in ("pelvis", "hip", "root", "cog", "hips")):
        return "hips"
    return None


def map_rig(arm_obj, meshes):
    """Bone -> (our category, side) for every deform bone used by the meshes."""
    used = set()
    for o in meshes:
        used |= {g.name for g in o.vertex_groups}
    mw = arm_obj.matrix_world
    bones = {}
    for b in arm_obj.data.bones:
        if b.name not in used:
            continue
        head = mw @ b.head_local; tail = mw @ b.tail_local
        bones[b.name] = {"cat": bone_category(b.name), "head": head, "tail": tail}
    # Advanced Skeleton / Maya style names: Hip_L is the thigh, and with a Scapula or Clavicle
    # bone present, Shoulder_L is the upper arm (not the collar bone)
    all_names = [norm(b.name) for b in arm_obj.data.bones]
    has_collar = any(k in n for n in all_names for k in ("scapula", "clavicle", "collar"))
    sided = re.compile(r"(^|[_.:\s-])(l|r|left|right)([_.:\s-]|\d|$)", re.I)
    for name, b in bones.items():
        t = norm(name)
        short = name.split(":")[-1]
        if "hip" in t and sided.search(short) and not any(k in t for k in ("spine", "root")):
            b["cat"] = "thigh"
        elif has_collar and "shoulder" in t and not any(k in t for k in ("scapula", "clavicle", "collar")):
            b["cat"] = "upper_arm"
    # unnamed / odd bones: inherit the category of the nearest named parent
    for b in arm_obj.data.bones:
        if b.name in bones and bones[b.name]["cat"] is None:
            p = b.parent
            while p is not None and (p.name not in bones or bones[p.name]["cat"] is None):
                p = p.parent if bone_category(p.name) is None else p
                if p is not None and bone_category(p.name) is not None:
                    break
            bones[b.name]["cat"] = (bones[p.name]["cat"] if p is not None and p.name in bones
                                    else bone_category(p.name) if p is not None else None)
    return bones


def side_of(x, eps):
    return "L" if x > eps else "R" if x < -eps else None


def rig_joints(bones, h, zmin):
    """Our joint layout from their skeleton (world space, character facing -Y, +X = its left)."""
    eps = 0.02 * h
    def pick(cat, side, key):
        c = [b for b in bones.values() if b["cat"] == cat and side_of(b["head"].x, eps) == side]
        return min(c, key=key)["head"] if c else None
    j = {}
    for s, sg in (("L", 1), ("R", -1)):
        th = pick("thigh", s, lambda b: -b["head"].z)
        kn = pick("shin", s, lambda b: -b["head"].z)
        an = pick("foot", s, lambda b: -b["head"].z)
        if th is None or kn is None or an is None:
            return None
        j[f"thigh.{s}"], j[f"knee.{s}"], j[f"ankle.{s}"] = th, kn, an
        neck_ref = Vector((0, th.y, zmin + 0.8 * h))
        sh = pick("upper_arm", s, lambda b: (b["head"] - neck_ref).length)
        el = pick("forearm", s, lambda b: (b["head"] - neck_ref).length)
        if sh is None or el is None:
            return None
        j[f"shoulder.{s}"], j[f"elbow.{s}"] = sh, el
        j[f"hand.{s}"] = None
    for name, b in bones.items():
        b["name"] = name
    for s in ("L", "R"):
        hb = [b for b in bones.values() if b["cat"] == "forearm" and side_of(b["head"].x, eps) == s
              and "hand" in norm(b["name"]) and "finger" not in norm(b["name"])]
        if hb:
            j[f"hand.{s}"] = min(hb, key=lambda b: (b["head"] - j[f"shoulder.{s}"]).length)["head"]
        else:                                         # no hand bone: 85% along shoulder -> farthest arm bone
            far = max((b for b in bones.values() if b["cat"] == "forearm" and side_of(b["head"].x, eps) == s),
                      key=lambda b: (b["head"] - j[f"shoulder.{s}"]).length)
            j[f"hand.{s}"] = j[f"elbow.{s}"].lerp(far["head"], 0.8)
    sh_z = max(j["shoulder.L"].z, j["shoulder.R"].z)      # helper bones at the origin are not the neck
    necks = [b for b in bones.values() if b["cat"] == "head" and abs(b["head"].x) < eps
             and b["head"].z > sh_z - 0.08 * h]
    if not necks:
        return None
    j["neck"] = min(necks, key=lambda b: b["head"].z)["head"]
    return j


def mapped_weights(o, bones, h):
    """Per-vertex weights on our bones (list of dicts) from the mesh's own vertex groups."""
    eps = 0.02 * h
    gi = {}
    for g in o.vertex_groups:
        b = bones.get(g.name)
        if b and b["cat"]:
            cat = b["cat"]
            if cat in ("thigh", "shin", "foot", "upper_arm", "forearm"):
                s = side_of(b["head"].x, eps) or side_of(b["tail"].x, eps)
                if s is None:
                    cat = "spine" if cat in ("upper_arm", "forearm") else "hips"
                else:
                    cat = f"{cat}.{s}"
            gi[g.index] = cat
    out = []
    for v in o.data.vertices:
        w = {}
        for ge in v.groups:
            c = gi.get(ge.group)
            if c and ge.weight > 0:
                w[c] = w.get(c, 0.0) + ge.weight
        out.append(w)
    return out


def split_spine(weights, verts, hip_z, h):
    """Their spine chain covers our hips + spine; the lowest part rides with the hips bone."""
    waist = hip_z + 0.10 * h
    for w, co in zip(weights, verts):
        if "spine" in w:
            t = ic.smoothstep(waist - 0.04 * h, waist + 0.04 * h, co[2])
            v = w.pop("spine")
            w["spine"] = w.get("spine", 0) + v * t
            w["hips"] = w.get("hips", 0) + v * (1 - t)


def lower_arms_weighted(meshes, weights, joints, h):
    """Rotate each arm down about its shoulder by the angle that gives a relaxed pose; every
    vertex turns by (its arm weight) x angle, so the shoulder bends smoothly. Shape keys too."""
    out = {}
    for s, sg in (("L", 1), ("R", -1)):
        sh, hand = joints[f"shoulder.{s}"], joints[f"hand.{s}"]
        cur = math.degrees(math.atan2(sh.z - hand.z, abs(hand.x - sh.x)))
        out[s] = max(0.0, TARGET_ARM_DOWN - cur)
    REPORT["checks"]["arm_angle_before_deg"] = round(TARGET_ARM_DOWN - out["L"], 1)
    if max(out.values()) < 8:
        return joints                                       # arms already down
    def rot(co, s, a):
        sh = joints[f"shoulder.{s}"]; sg = 1 if s == "L" else -1
        th = -math.radians(out[s]) * a * sg
        lx, lz = co[0] - sh.x, co[2] - sh.z
        return (sh.x + lx * math.cos(th) - lz * math.sin(th), co[1], sh.z + lx * math.sin(th) + lz * math.cos(th))
    for o in meshes:
        ws = weights[o.name]
        arm_w = []
        for w in ws:
            tot = sum(w.values()) or 1.0
            aL = (w.get("upper_arm.L", 0) + w.get("forearm.L", 0)) / tot
            aR = (w.get("upper_arm.R", 0) + w.get("forearm.R", 0)) / tot
            arm_w.append(("L", aL) if aL >= aR else ("R", aR))
        keys = o.data.shape_keys.key_blocks if o.data.shape_keys else []
        targets = [o.data.vertices] + [k.data for k in keys]
        for data in targets:
            for i, d in enumerate(data):
                s, a = arm_w[i]
                if a > 1e-4:
                    d.co = rot(d.co, s, a)
    j = dict(joints)
    for s in ("L", "R"):
        for n in ("elbow", "hand"):
            p = j[f"{n}.{s}"]
            j[f"{n}.{s}"] = Vector(rot(p, s, 1.0))
    return j


# ---------------------------------------------------------------------------
# 4. unrigged models: measure the body from the mesh
# ---------------------------------------------------------------------------
def _blobs(sl, c):
    """Connected blobs of one horizontal slice seen from above (grid cells of size c, 8-neighbours):
    [(min |x|, max |x|, centre x, n points)]."""
    cells = {}
    for p in sl:
        cells.setdefault((int(p[0] // c), int(p[1] // c)), []).append(p)
    seen, out = set(), []
    for k0 in cells:
        if k0 in seen:
            continue
        stack, grp = [k0], []
        seen.add(k0)
        while stack:
            q = stack.pop(); grp += cells[q]
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nb = (q[0] + dx, q[1] + dy)
                    if nb in cells and nb not in seen:
                        seen.add(nb); stack.append(nb)
        if len(grp) >= 4:
            xs = [p[0] for p in grp]
            out.append((min(abs(x) for x in xs) if min(xs) * max(xs) > 0 else 0.0, max(abs(x) for x in xs),
                        sum(xs) / len(xs), len(grp)))
    return out


def find_hanging_arms(pts, zmin, zmax, h, crotch):
    """Arms hanging down at the sides: on enough slices, the outermost blob on each side (seen from
    above) is separate from everything nearer the middle. A short stretch where the hand touches
    the thigh is bridged. Returns {"L"|"R": joints, armpit, radius, per-slice inner edge} or None.
    Character faces -Y, +X = its left."""
    dz = 0.02 * h
    nz = int((zmax - zmin) / dz) + 1
    slices = [[] for _ in range(nz)]
    for p in pts:
        slices[min(nz - 1, int((p[2] - zmin) / dz))].append(p)
    found = {}
    for side, sg in (("L", 1), ("R", -1)):
        hits = {}
        for k in range(int(0.08 * h / dz), int(0.85 * h / dz)):
            # a torso blob across the middle line belongs to both sides
            blobs = [b for b in _blobs(slices[k], 0.012 * h) if b[2] * sg > 0 or b[0] == 0.0]
            if len(blobs) < 2:
                continue
            arm = max(blobs, key=lambda b: abs(b[2]))
            rest = max(b[1] for b in blobs if b is not arm)
            # beside a real torso / leg (not a crumb of the crotch), clearly apart from it
            if rest >= 0.05 * h and arm[0] > rest + 0.005 * h and arm[1] - arm[0] < 0.15 * h and abs(arm[2]) < 0.35 * h:
                hits[k] = (arm, (arm[0] + rest) / 2)
        if len(hits) < 4:
            return None
        groups, cur = [], []                            # hits with gaps of at most 0.1 h belong together
        for k in sorted(hits):
            if cur and k - cur[-1] > 5:
                groups.append(cur); cur = []
            cur.append(k)
        groups.append(cur)
        # hanging hands end below half the height (ears, horns and hat brims stick out higher up)
        groups = [g for g in groups if len(g) >= 4 and zmin + g[0] * dz < zmin + 0.5 * h
                  and zmin + (g[-1] + 1) * dz > crotch]
        if not groups:
            return None
        run = min(groups, key=lambda g: g[0])
        edges, seen_clear = {}, set()
        for k in range(run[0], run[-1] + 1):            # inner edge of the arm, bridged where it touches
            if k in hits:
                edges[k] = hits[k][1]
                seen_clear.add(k)
            else:
                lo = max(kk for kk in run if kk < k); hi = min(kk for kk in run if kk > k)
                t = (k - lo) / (hi - lo)
                edges[k] = hits[lo][1] * (1 - t) + hits[hi][1] * t
        top = hits[run[-1]][0]
        r = max(0.015 * h, (top[1] - top[0]) / 2)
        sx = abs(top[2])
        armpit = zmin + (run[-1] + 1) * dz
        sz = armpit + r
        hz = zmin + run[0] * dz
        found[side] = {"shoulder": [sg * sx, sz], "elbow": [sg * sx, sz - 0.5 * (sz - hz)],
                       "hand": [sg * sx, hz + 0.1 * (sz - hz)], "armpit_z": armpit, "radius": r,
                       "edges": [[zmin + k * dz, zmin + (k + 1) * dz, e, k in seen_clear] for k, e in sorted(edges.items())],
                       "bottom_z": hz - dz}
    if abs(found["L"]["armpit_z"] - found["R"]["armpit_z"]) > 0.1 * h:
        return None                                     # not a matching pair: not arms
    return found


def _slice_size(pts, zmin, h, n=60):
    """Cross-section size of each horizontal slice (occupied cells of a 2 % grid): thin ears,
    horns and antennae count for little, a head or a chest for a lot."""
    dz = h / n; c = 0.02 * h
    cells = [set() for _ in range(n)]
    for p in pts:
        k = min(n - 1, int((p[2] - zmin) / dz))
        cells[k].add((int(p[0] // c), int(p[1] // c)))
    return [len(s) for s in cells], dz


def measure_body(meshes, h):
    """Joints of an unrigged model from slices of its vertices (character faces -Y, +X = left)."""
    pts = all_points(meshes, max(1, sum(len(o.data.vertices) for o in meshes) // 60000))
    zmin = min(p[2] for p in pts); zmax = max(p[2] for p in pts)
    span = max(abs(p[0]) for p in pts)
    cy = sorted(p[1] for p in pts)[len(pts) // 2]
    tpose = span > 0.32 * h
    # crotch: lowest height where the centre line is filled (legs apart below it)
    centre = sorted(p[2] for p in pts if abs(p[0]) < 0.012 * h and p[2] > zmin + 0.12 * h)
    crotch = centre[0] if centre else zmin + 0.45 * h
    if crotch > zmin + 0.62 * h:
        crotch = zmin + 0.45 * h
        warn("could not find the crotch (long coat or dress?); assumed 45% of height")
    hanging = find_hanging_arms(pts, zmin, zmax, h, crotch)
    if hanging and tpose:
        tpose = False                                   # wide ears / horns / a hat, not arms
        warn("arms hang at the sides: the wide parts at the top are not T-pose arms")
    hip_z = crotch + 0.035 * h
    legs = [p for p in pts if zmin + 0.15 * h < p[2] < crotch - 0.04 * h]
    lx = sorted(abs(p[0]) for p in legs)[len(legs) // 2] if legs else 0.06 * h
    knee_z = zmin + 0.55 * (hip_z - zmin)
    ankle_z = zmin + 0.10 * (hip_z - zmin)
    j = {"hips": (0, cy, hip_z), "chest": (0, cy, hip_z + 0.5 * (zmax - hip_z) * 0.6)}
    for s, sg in (("L", 1), ("R", -1)):
        j[f"thigh.{s}"] = (sg * lx, cy, hip_z); j[f"knee.{s}"] = (sg * lx, cy, knee_z)
        j[f"ankle.{s}"] = (sg * lx, cy, ankle_z)
    tp = None
    if tpose:
        far = [p for p in pts if abs(p[0]) > 0.6 * span]
        arm_zs = sorted(p[2] for p in far)
        a_lo, a_hi = arm_zs[int(0.02 * len(arm_zs))], arm_zs[int(0.98 * len(arm_zs)) - 1]
        thick = a_hi - a_lo
        # armpit: walking in from the hand, the first x where geometry reaches well below the arm
        armpit = None
        bins = 60
        for k in range(bins, 0, -1):
            x0 = span * k / bins
            col = [p[2] for p in pts if x0 - span / bins <= abs(p[0]) < x0]
            if col and min(col) < a_lo - 0.6 * thick:
                armpit = x0
                break
        armpit = armpit or 0.3 * span
        sx = max(0.02 * h, armpit - 0.35 * thick)
        sz = 0.5 * (a_lo + a_hi)
        length = span - sx
        tp = {"shoulder_x": sx, "shoulder_z": sz, "arm_y": cy, "blend": [armpit - max(0.3 * thick, 0.02 * h), armpit + max(0.6 * thick, 0.05 * h)],
              "arm_z_min": a_lo - 0.6 * thick, "arm_z_max": a_hi + 0.6 * thick, "down_deg": 72,
              "elbow_dist": 0.42 * length, "wrist_dist": 0.82 * length, "arm_length": length}
        # baggy sleeves hang well below the thin forearm. Outside the armpit only the arms (and
        # their sleeves) reach out that far, so there everything from above the hips to a little
        # over the shoulder is arm and comes down with it
        lo = max(sz - 0.22 * h, crotch + 0.08 * h, zmin + 0.3 * h)
        hi = a_hi + max(0.6 * thick, 0.03 * h)
        prof = [[armpit + 0.15 * thick, min(lo, a_lo - 0.6 * thick), hi], [span + 1.0, min(lo, a_lo - 0.6 * thick), hi]]
        if prof:
            tp["profile"] = prof
            tp["band0"] = [tp["arm_z_min"], tp["arm_z_max"]]
            tp["arm_z_min"] = min(tp["arm_z_min"], min(q[1] for q in prof))
            tp["arm_z_max"] = max(tp["arm_z_max"], max(q[2] for q in prof))
    # neck: the narrowest slice between the shoulders and the top of the head
    lo_z = (tp["arm_z_max"] if tp else hip_z + 0.55 * (zmax - hip_z))
    best = None
    for k in range(24):
        z0 = lo_z + (zmax - lo_z) * k / 24; z1 = z0 + (zmax - lo_z) / 24
        sl = [abs(p[0]) for p in pts if z0 <= p[2] < z1 and abs(p[0]) < (tp["blend"][0] if tp else span)]
        if len(sl) > 20:
            wdt = sorted(sl)[int(0.95 * len(sl)) - 1]
            if best is None or wdt < best[0]:
                best = (wdt, 0.5 * (z0 + z1))
    neck_z = best[1] if best and best[1] < zmax - 0.08 * h else zmin + 0.8 * h
    # A big cartoon head (alien, mascot, chibi) can start below where the search began: then the
    # "neck" lands inside the head. Find the head (the biggest slice up there) and walk down to
    # where it ends instead.
    size, dz = _slice_size(pts, zmin, h)
    k_of = lambda z: max(0, min(len(size) - 1, int((z - zmin) / dz)))
    k_head = max(range(k_of(lo_z), k_of(zmax - 0.05 * h) + 1), key=lambda k: size[k], default=None)
    above = size[k_of(neck_z) + 1:]
    no_head_above = (zmax - neck_z) < 0.12 * h or not above or max(above) < 1.5 * size[k_of(neck_z)]
    if k_head is not None and (no_head_above or size[k_of(neck_z)] >= 0.6 * size[k_head]):
        # the face juts out in front of the body; long hair hangs behind and must not count
        depth = [0.0] * len(size)
        for q in pts:
            if q[1] < cy:
                kk = k_of(q[2]); depth[kk] = max(depth[kk], cy - q[1])
        top_k = k_of(zmax - 0.05 * h)
        d_head = max(depth[k_head:top_k + 1] or [0.0])
        k = k_head
        while k > k_of(hip_z + 0.05 * h) and size[k] >= 0.5 * size[k_head] and depth[k] >= 0.75 * d_head:
            k -= 1
        lo_k = max(k_of(hip_z + 0.05 * h), k - int(0.06 * h / dz))
        k_neck = min(range(lo_k, k + 1), key=lambda kk: (size[kk], -kk))
        new = zmin + (k_neck + 0.5) * dz
        if new < neck_z - 0.05 * h:
            warn(f"big head: neck moved down from {100 * (neck_z - zmin) / h:.0f}% to {100 * (new - zmin) / h:.0f}% of the height")
            neck_z = new
    j["neck"] = (0, cy, neck_z); j["head_top"] = (0, cy, zmax)
    j["chest"] = (0, cy, 0.5 * (hip_z + neck_z))
    if hanging and not tp:                            # arms down at the sides get their own bones
        neck_z = max(neck_z, max(hanging[s]["shoulder"][1] for s in "LR") + 0.02 * h)
        j["neck"] = (0, cy, neck_z); j["chest"] = (0, cy, 0.5 * (hip_z + neck_z))
        for s in ("L", "R"):
            a = hanging[s]
            for n in ("shoulder", "elbow", "hand"):
                j[f"{n}.{s}"] = (a[n][0], cy, a[n][1])
        return j, None, zmin, {**hanging, "arm_y": cy}
    if not tp:
        for s, sg in (("L", 1), ("R", -1)):          # arms stay part of the chest (crossed / sculpted)
            j[f"shoulder.{s}"] = (sg * 0.12 * h, cy, neck_z - 0.06 * h)
            j[f"elbow.{s}"] = (sg * 0.14 * h, cy, neck_z - 0.2 * h)
            j[f"hand.{s}"] = (sg * 0.12 * h, cy, neck_z - 0.3 * h)
    return j, tp, zmin, None


# ---------------------------------------------------------------------------
# 5. face
# ---------------------------------------------------------------------------
FACE_KEYS = {   # channel -> candidate shape-key names (normalised), best first
    "blink_L": ["eyeblinkleft", "eyeblinkl", "eyeblink_l", "blinkleft", "blinkl", "leyeblink", "eyecloseleft", "eyeclosel"],
    "blink_R": ["eyeblinkright", "eyeblinkr", "blinkright", "blinkr", "reyeblink", "eyecloseright", "eyecloser"],
    "blink": ["eyesblink", "blink", "eyesclosed", "eyeclose", "blinkboth"],
    "wide_L": ["eyewideleft", "eyewidel"], "wide_R": ["eyewideright", "eyewider"],
    "jaw": ["jawopen", "mouthopen", "vopen", "aa", "ah", "a", "open"],
    "smile_L": ["mouthsmileleft", "mouthsmilel", "smileleft", "smilel"],
    "smile_R": ["mouthsmileright", "mouthsmiler", "smileright", "smiler"],
    "smile": ["mouthsmile", "smile", "happy", "joy", "fun"],
    "frown_L": ["mouthfrownleft", "mouthfrownl"], "frown_R": ["mouthfrownright", "mouthfrownr"],
    "frown": ["mouthfrown", "frown", "sad", "sorrow"],
    "pucker": ["mouthpucker", "pucker", "vtighto", "ou", "oh", "o", "u"],
    "funnel": ["mouthfunnel", "funnel"],
    "brow_up": ["browinnerup", "browsup", "browraise", "browup", "browupper"],
    "brow_outer_L": ["browouterupleft", "browouterupl"], "brow_outer_R": ["browouterupright", "browouterupr"],
    "brow_down_L": ["browdownleft", "browdownl"], "brow_down_R": ["browdownright", "browdownr"],
    "brow_down": ["browdown", "browsdown", "angry", "browangry"],
    "look_up_L": ["eyelookupleft"], "look_up_R": ["eyelookupright"],
    "look_down_L": ["eyelookdownleft"], "look_down_R": ["eyelookdownright"],
    "look_in_L": ["eyelookinleft"], "look_in_R": ["eyelookinright"],
    "look_out_L": ["eyelookoutleft"], "look_out_R": ["eyelookoutright"],
}


def face_shape_keys(meshes):
    """channel -> [(object name, shape key name)] across all meshes (one key per mesh per channel)."""
    found = {}
    for o in meshes:
        if not o.data.shape_keys:
            continue
        names = {norm(k.name): k.name for k in o.data.shape_keys.key_blocks[1:]}
        for ch, cands in FACE_KEYS.items():
            for c in cands:
                hit = names.get(c)
                if hit is None and len(c) > 3:      # tolerate prefixes like "faceit_cc_" / "A14_"
                    hit = next((v for k, v in names.items() if k.endswith(c) and len(k) - len(c) <= 4), None)
                if hit:
                    found.setdefault(ch, []).append((o.name, hit))
                    break
    # one-sided keys cover the combined channel and vice versa
    for both, l, r in (("blink", "blink_L", "blink_R"), ("smile", "smile_L", "smile_R"), ("frown", "frown_L", "frown_R")):
        if l in found or r in found:
            found.pop(both, None)
    return found


def find_face_parts(meshes):
    eyes = [o for o in meshes if re.search(r"eye(?!lash|brow|lid)|pupil|iris|cornea|sclera", o.name.lower())
            and "occlusion" not in o.name.lower() and "tear" not in o.name.lower()]
    jaw = [o for o in meshes if re.search(r"tongue|tounge|teeth.*(low|bot)|(low|bot).*teeth|jaw", o.name.lower())]
    return eyes, jaw


# ---------------------------------------------------------------------------
# 6. materials, logos, triangles
# ---------------------------------------------------------------------------
def _upstream_images(node, seen=None):
    seen = seen or set()
    if node in seen:
        return []
    seen.add(node)
    out = [node] if node.type == "TEX_IMAGE" and node.image else []
    for inp in node.inputs:
        for l in inp.links:
            out += _upstream_images(l.from_node, seen)
    return out


NOT_COLOR = ("metal", "rough", "normal", "nrm", "_ao", "ambientocc", "occlusion", "specular", "spec", "bump",
             "displace", "height", "sss", "transmap", "cavity", "micro", "mask", "opacity", "alpha", "gloss",
             "blend", "flow", "id", "emiss")


def _kind_ok(img_name, words, exclude):
    n = img_name.lower()
    return any(w in n for w in words) and not any(x in n for x in exclude)


def _find_image(mat, socket_name, words, exclude=(), fallback=False):
    """The texture feeding a Principled input: follow the links back from the socket (through
    node groups such as Character Creator's), keep images whose NAME says what they are."""
    if not mat.use_nodes:
        return None
    nodes = mat.node_tree.nodes
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    cands = []
    if bsdf and socket_name in bsdf.inputs and bsdf.inputs[socket_name].links:
        cands = _upstream_images(bsdf.inputs[socket_name].links[0].from_node)
    cands += [n for n in nodes if n.type == "TEX_IMAGE" and n.image and n not in cands]
    named = [n.image for n in cands if _kind_ok(n.image.name, words, exclude)]
    if named:
        return named[0]
    if fallback and bsdf and bsdf.inputs[socket_name].links:
        direct = bsdf.inputs[socket_name].links[0].from_node
        if direct.type == "TEX_IMAGE" and direct.image and not any(x in direct.image.name.lower() for x in exclude):
            return direct.image
    return None


def _base_color(mat):
    if mat.use_nodes:
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf:
            return tuple(bsdf.inputs["Base Color"].default_value)
    return tuple(mat.diffuse_color)


def _shrink(img, tmp: Path, alpha=False, data=False):
    """Resize to at most MAX_TEX and pack the pixels into the .blend (as PNG/JPEG)."""
    try:
        w, hgt = img.size
        if w == 0 or not img.has_data:
            warn(f"texture {img.name} has no pixels (missing file)")
            return None
        if max(w, hgt) > MAX_TEX:
            f = MAX_TEX / max(w, hgt)
            img.scale(max(4, int(w * f)), max(4, int(hgt * f)))
        p = tmp / f"{norm(img.name)[:40]}_{zlib.crc32(img.name.encode()) % 99999}.{'png' if alpha else 'jpg'}"
        img.file_format = "PNG" if alpha else "JPEG"
        img.save(filepath=str(p), quality=88)
        if img.packed_file:
            img.unpack(method="REMOVE")
        img.filepath = str(p)
        img.reload()
        img.pack()
        if data:
            img.colorspace_settings.name = "Non-Color"
        return img
    except Exception as e:
        warn(f"texture {img.name}: {e}")
        return None


def transparency(mat, blend, shadow):
    """Transparent material on any Blender: 4.0/4.1 (blend/shadow method) and 4.2+ (render method)."""
    for attr, val in (("blend_method", blend), ("shadow_method", shadow),
                      ("surface_render_method", "BLENDED" if blend == "BLEND" else "DITHERED")):
        if hasattr(mat, attr):
            try:
                setattr(mat, attr, val)
            except (TypeError, ValueError):
                pass
    if hasattr(mat, "use_transparent_shadow"):
        mat.use_transparent_shadow = shadow != "NONE"


def eevee(sc):
    """Eevee on any Blender (named BLENDER_EEVEE_NEXT in 4.2-4.5)."""
    for name in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        try:
            sc.render.engine = name
            return
        except TypeError:
            continue


def rebuild_materials(meshes, tmp: Path):
    """Clean Principled materials from the base colour / opacity / normal maps; textures shrunk."""
    done = {}
    for o in meshes:
        for slot in o.material_slots:
            m = slot.material
            if m is None or m.name in done:
                continue
            n = m.name.lower()
            base = _find_image(m, "Base Color", ("diffuse", "basecolor", "base_color", "albedo", "_col", "color", "_d."),
                               NOT_COLOR, fallback=True)
            alpha = _find_image(m, "Alpha", ("opacity", "alpha"), ("metal", "rough", "normal", "spec"))
            if alpha is None and m.use_nodes:
                # glTF cut-outs (leaves, lace, hair cards): the colour image's own alpha drives Alpha
                b0 = next((x for x in m.node_tree.nodes if x.type == "BSDF_PRINCIPLED"), None)
                lk = b0.inputs["Alpha"].links[0] if b0 and b0.inputs["Alpha"].links else None
                if lk and lk.from_node.type == "TEX_IMAGE" and lk.from_node.image and lk.from_socket.name == "Alpha":
                    alpha = lk.from_node.image
            normal = _find_image(m, "Normal", ("normal", "_nrm", "_n."), ("micro", "detail"))
            ao = _find_image(m, "Base Color", ("_ao", "ambientocc"), ("micro", "mnao"))
            blend = _find_image(m, "Base Color", ("blend_multiply", "blendmultiply"), ())
            col = _base_color(m)
            rough = 0.6
            if m.use_nodes:
                b = next((x for x in m.node_tree.nodes if x.type == "BSDF_PRINCIPLED"), None)
                if b and not b.inputs["Roughness"].links:
                    rough = float(b.inputs["Roughness"].default_value)
            new = bpy.data.materials.new(m.name + "_clean")
            new.use_nodes = True
            nt = new.node_tree
            bsdf = nt.nodes["Principled BSDF"]
            bsdf.inputs["Roughness"].default_value = max(0.35, rough)
            if base is not None and _shrink(base, tmp, alpha=(alpha is base)):
                t = nt.nodes.new("ShaderNodeTexImage"); t.image = base
                out = t.outputs["Color"]
                # ambient occlusion and "blend multiply" maps darken creases (mouth, roots, folds)
                for extra, k in ((ao, 0.6), (blend, 0.6)):
                    if extra is not None and _shrink(extra, tmp):
                        e = nt.nodes.new("ShaderNodeTexImage"); e.image = extra
                        mx = nt.nodes.new("ShaderNodeMixRGB"); mx.blend_type = "MULTIPLY"; mx.inputs["Fac"].default_value = k
                        nt.links.new(out, mx.inputs["Color1"]); nt.links.new(e.outputs["Color"], mx.inputs["Color2"])
                        out = mx.outputs["Color"]
                nt.links.new(out, bsdf.inputs["Base Color"])
                if alpha is base:
                    nt.links.new(t.outputs["Alpha"], bsdf.inputs["Alpha"])
            else:
                bsdf.inputs["Base Color"].default_value = col
            if alpha is not None and alpha is not base and _shrink(alpha, tmp, alpha=True, data=True):
                t = nt.nodes.new("ShaderNodeTexImage"); t.image = alpha
                nt.links.new(t.outputs["Color"], bsdf.inputs["Alpha"])
            if alpha is not None or "hair" in n or "lash" in n:
                transparency(new, "HASHED", "HASHED")
            if normal is not None and _shrink(normal, tmp, data=True):
                t = nt.nodes.new("ShaderNodeTexImage"); t.image = normal
                nm = nt.nodes.new("ShaderNodeNormalMap"); nm.inputs["Strength"].default_value = 0.6
                nt.links.new(t.outputs["Color"], nm.inputs["Color"]); nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
            if ("skin" in n or "body" in n or "head" in n) and "Subsurface Weight" in bsdf.inputs:
                bsdf.inputs["Subsurface Weight"].default_value = 0.08
                if "Subsurface Radius" in bsdf.inputs:
                    bsdf.inputs["Subsurface Radius"].default_value = (0.5, 0.25, 0.15)
            if any(k in n for k in ("cloth", "hoodie", "shirt", "pants", "jean", "fabric", "sweater", "jacket")):
                if "Sheen Weight" in bsdf.inputs:
                    bsdf.inputs["Sheen Weight"].default_value = 0.2
            if any(k in n for k in ("cornea", "tearline", "occlusion")):      # transparent eye layers
                bsdf.inputs["Alpha"].default_value = 0.0 if "occlusion" in n or "tearline" in n else 0.15
                bsdf.inputs["Roughness"].default_value = 0.05
                transparency(new, "BLEND", "NONE")
            if any(w in n for w in LOGO_WORDS):
                warn(f"material '{m.name}' looks like a logo: painted with the surrounding colour")
                for l in list(bsdf.inputs["Base Color"].links):
                    nt.links.remove(l)
                bsdf.inputs["Base Color"].default_value = col
            done[m.name] = new
    for o in meshes:
        for slot in o.material_slots:
            if slot.material and slot.material.name in done:
                slot.material = done[slot.material.name]
    # the original materials (and every map only they used: SSS, micro-normals, masks, HDRIs) go
    keep_imgs = set()
    for m in done.values():
        keep_imgs |= {n.image.name for n in m.node_tree.nodes if n.type == "TEX_IMAGE" and n.image}
    new_names = {m.name for m in done.values()}
    for m in list(bpy.data.materials):
        if m.name not in new_names:
            bpy.data.materials.remove(m)
    for img in list(bpy.data.images):
        if img.name not in keep_imgs:
            bpy.data.images.remove(img)


def remove_logo_objects(meshes):
    keep = []
    for o in meshes:
        if any(w in norm(o.name) for w in LOGO_WORDS):
            warn(f"object '{o.name}' looks like a logo: removed")
            bpy.data.objects.remove(o, do_unlink=True)
        else:
            keep.append(o)
    return keep


def tris_of(o):
    return sum(len(p.vertices) - 2 for p in o.data.polygons)


def limit_triangles(meshes, protected=()):
    """Decimate parts without shape keys when the whole model is too heavy."""
    total = sum(tris_of(o) for o in meshes)
    REPORT["checks"]["triangles_in"] = total
    if total <= MAX_TRIS:
        return
    free = [o for o in meshes if not o.data.shape_keys and o.name not in protected]
    excess = total - MAX_TRIS
    pool = sum(tris_of(o) for o in free)
    for o in free:
        if pool <= 0:
            break
        ratio = max(0.15, 1 - excess / pool)
        bpy.context.view_layer.objects.active = o
        d = o.modifiers.new("dec", "DECIMATE"); d.ratio = ratio
        with bpy.context.temp_override(object=o, active_object=o):
            bpy.ops.object.modifier_apply(modifier="dec")
    if sum(tris_of(o) for o in meshes) > MAX_TRIS:
        warn("still above the triangle budget (shape-keyed parts are never decimated)")


# ---------------------------------------------------------------------------
# 7. check sheet
# ---------------------------------------------------------------------------
def render_check(cid, arm, out_png: Path, face):
    sc = bpy.context.scene
    eevee(sc); sc.render.resolution_x = 520; sc.render.resolution_y = 720
    sc.eevee.taa_render_samples = 24; sc.view_settings.view_transform = "Standard"
    sc.render.film_transparent = False
    w = bpy.data.worlds.new("check"); sc.world = w; w.use_nodes = True
    w.node_tree.nodes["Background"].inputs[0].default_value = (0.6, 0.75, 0.95, 1)
    sun = bpy.data.objects.new("check_sun", bpy.data.lights.new("check_sun", "SUN"))
    sun.data.energy = 3.2; sun.rotation_euler = (0.9, 0.2, 0.7); sc.collection.objects.link(sun)
    cam = bpy.data.objects.new("check_cam", bpy.data.cameras.new("check_cam")); sc.collection.objects.link(cam)
    sc.camera = cam
    hgt = float(arm["rig_height"]) * arm.scale.z
    tgt = Vector((0, 0, 0.5 * hgt))
    pb = arm.pose.bones
    for b in pb:
        b.rotation_mode = "XYZ"
    shots = []
    def shot(name, ang, pose=None, face_vals=None):
        for b in pb:
            b.rotation_euler = (0, 0, 0)
        for (bn, r) in (pose or {}).items():
            pb[bn].rotation_euler = r
        set_face(face, face_vals or {})
        d = hgt * 2.4
        cam.location = tgt + Vector((math.cos(ang) * d, math.sin(ang) * d, 0.1 * hgt))
        cam.rotation_euler = (tgt - cam.location).to_track_quat("-Z", "Y").to_euler()
        cam.data.lens = 50
        p = out_png.parent / f"_{cid}_{name}.png"
        sc.render.filepath = str(p); bpy.ops.render.render(write_still=True)
        shots.append(p)
    shot("front", -0.0)
    shot("side", math.pi / 2 + 0.3)
    shot("wave", 0.35, {"upper_arm.R": (-2.35, 0, -0.25), "forearm.R": (-0.3, 0, -0.1),
                        "upper_arm.L": (0.5, 0, 0.3), "thigh.L": (0.45, 0, 0), "shin.L": (-0.7, 0, 0),
                        "head": (0, 0.25, 0)}, {"blink": 1.0, "jaw": 0.7, "smile": 0.8})
    # close-up of the face: eyes shut + mouth open must be visible
    head = arm.matrix_world @ arm.data.bones["head"].head_local
    tgt = head + Vector((0, 0, 0.12 * hgt)); hgt_c = hgt
    if face.get("center"):                         # painted face: frame the eyes and mouth
        tgt = Vector(face["center"]); hgt_c = face["eye_sep"] * 2.8 / 0.75
    for b in pb:
        b.rotation_euler = (0, 0, 0)
    set_face(face, {"blink": 1.0, "jaw": 0.8, "smile": 0.6})
    d = hgt_c * 0.75
    cam.location = tgt + Vector((d, 0, 0)); cam.rotation_euler = (tgt - cam.location).to_track_quat("-Z", "Y").to_euler()
    p = out_png.parent / f"_{cid}_face.png"; sc.render.filepath = str(p); bpy.ops.render.render(write_still=True)
    shots.append(p)
    set_face(face, {})
    for b in pb:
        b.rotation_euler = (0, 0, 0)
    # stitch with Blender's image API (no ffmpeg dependency)
    imgs = [bpy.data.images.load(str(p)) for p in shots]
    W = sum(i.size[0] for i in imgs); H = max(i.size[1] for i in imgs)
    sheet = bpy.data.images.new("sheet", W, H)
    px = [0.0] * (W * H * 4)
    x0 = 0
    for im in imgs:
        iw, ih = im.size; src = list(im.pixels)
        for y in range(ih):
            px[(y * W + x0) * 4:(y * W + x0 + iw) * 4] = src[y * iw * 4:(y + 1) * iw * 4]
        x0 += iw
    sheet.pixels = px
    sheet.filepath_raw = str(out_png); sheet.file_format = "PNG"; sheet.save()
    for im in imgs:
        bpy.data.images.remove(im)
    bpy.data.images.remove(sheet)
    for p in shots:
        p.unlink(missing_ok=True)
    for o in (sun, cam):
        bpy.data.objects.remove(o, do_unlink=True)


def set_face(face, vals):
    """Pose the face for the check sheet (vals: blink, jaw, smile in 0..1)."""
    if face["kind"] == "shapekeys":
        for ch, lst in face["keys"].items():
            v = 0.0
            if ch.startswith("blink"):
                v = vals.get("blink", 0)
            elif ch == "jaw":
                v = 0.6 * vals.get("jaw", 0)
            elif ch.startswith("smile"):
                v = vals.get("smile", 0)
            for on, kn in lst:
                kb = bpy.data.objects[on].data.shape_keys.key_blocks[kn]
                kb.value = v
    elif face["kind"] == "shader":
        v = {"blink": vals.get("blink", 0), "mouth_open": vals.get("jaw", 0)}
        for nodes in face["nodes"]:
            for k, x in v.items():
                if k in nodes:
                    nodes[k].outputs[0].default_value = x
    elif face["kind"] == "parts":
        for o, base, axis in face["eyes"]:
            s = list(base); s[axis] = base[axis] * (1 - 0.9 * vals.get("blink", 0)); o.scale = s
        for o, base, down in face["jaws"]:
            o.location = tuple(b + d * vals.get("jaw", 0) for b, d in zip(base, down))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def frame_matrix(fr):
    s = fr.s
    return Matrix(((0, -s, 0, s * fr.cy), (s, 0, 0, -s * fr.cx), (0, 0, s, -s * fr.fz), (0, 0, 0, 1)))


def finalize(cid, arm, meshes, joints_src, fr, out_dir: Path, face_info):
    """Hand anchors, rig height, naming, save, check sheet, report."""
    for s in ("L", "R"):
        e = bpy.data.objects.new(f"{cid}_hand.{s}", None); bpy.context.collection.objects.link(e)
        e.parent = arm; e.parent_type = "BONE"; e.parent_bone = f"forearm.{s}"
        e.matrix_world = Matrix.Translation(fr.p(*joints_src[f"hand.{s}"]))
    top = max(max(v.co.z for v in o.data.vertices) for o in meshes)
    arm["rig_height"] = top
    # everything else in the file goes: only our objects are appended by the engine anyway
    ours = {arm.name, f"{cid}_hand.L", f"{cid}_hand.R"} | {o.name for o in meshes}
    for o in list(bpy.data.objects):
        if o.name not in ours:
            bpy.data.objects.remove(o, do_unlink=True)
    for coll in (bpy.data.meshes, bpy.data.armatures, bpy.data.materials, bpy.data.images, bpy.data.actions,
                 bpy.data.node_groups, bpy.data.textures, bpy.data.curves, bpy.data.cameras, bpy.data.lights):
        for d in list(coll):
            if d.users == 0:
                coll.remove(d)
    sc = bpy.context.scene
    for o in [arm] + meshes + [bpy.data.objects[f"{cid}_hand.L"], bpy.data.objects[f"{cid}_hand.R"]]:
        if o.name not in sc.collection.objects:
            for c in list(o.users_collection):
                c.objects.unlink(o)
            sc.collection.objects.link(o)
    out_dir.mkdir(parents=True, exist_ok=True)
    blend = out_dir / f"{cid}.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend), compress=True)
    REPORT["checks"].update({"rig_height": round(top, 3), "triangles": sum(tris_of(o) for o in meshes),
                             "parts": len(meshes), "file_mb": round(blend.stat().st_size / 1e6, 1)})
    render_check(cid, arm, out_dir / f"{cid}_check.png", face_info)
    REPORT["output"] = str(blend.relative_to(ROOT) if blend.is_relative_to(ROOT) else blend)
    REPORT["check_sheet"] = str(out_dir / f"{cid}_check.png")


def validate(arm, meshes, joints_rig):
    c = REPORT["checks"]
    unweighted = 0
    for o in meshes:
        if o.parent_type == "BONE":
            continue
        names = {g.index for g in o.vertex_groups if g.name in OUR_BONES}
        unweighted += sum(1 for v in o.data.vertices if not any(g.group in names and g.weight > 1e-3 for g in v.groups))
    c["unweighted_vertices"] = unweighted
    if unweighted:
        warn(f"{unweighted} vertices are not attached to any bone (they would not move)")
    for s in ("L", "R"):
        if joints_rig[f"hand.{s}"][2] > joints_rig[f"shoulder.{s}"][2] - 0.1:
            warn(f"{s} arm is not hanging down after lowering")
    if c.get("triangles", 0) > MAX_TRIS:
        warn("model is heavier than the triangle budget")
    if REPORT.get("face") == "none":
        warn("no blinking/talking face found (no face shape keys and no separate eye parts)")
    c["ok"] = not any(("not attached" in w or "not hanging" in w) for w in REPORT["warnings"])


def build_rigged(cid, meshes, arm_src, h, out_dir, tmp):
    bones = map_rig(arm_src, meshes)
    for o in meshes:
        bake_to_world(o)
    # the deform armature's world transform also has to be in bone positions: done in map_rig
    zmin = min(min(v.co.z for v in o.data.vertices) for o in meshes)
    joints = rig_joints(bones, h, zmin)
    if joints is None:
        warn("skeleton names not recognised: falling back to measuring the mesh")
        return None
    weights = {o.name: mapped_weights(o, bones, h) for o in meshes}
    hip_z = 0.5 * (joints["thigh.L"].z + joints["thigh.R"].z)
    for o in meshes:
        split_spine(weights[o.name], coords(o), hip_z, h)
    joints = lower_arms_weighted(meshes, weights, joints, h)
    cy = 0.5 * (joints["thigh.L"].y + joints["thigh.R"].y)
    zmax = max(max(v.co.z for v in o.data.vertices) for o in meshes)
    js = {k: tuple(v) for k, v in joints.items()}
    js["hips"] = (0.0, cy, hip_z); js["head_top"] = (0.0, cy, zmax)
    js["chest"] = (0.0, cy, 0.5 * (hip_z + joints["neck"].z))
    leg = 0.5 * ((joints["thigh.L"] - joints["ankle.L"]).length + (joints["thigh.R"] - joints["ankle.R"]).length)
    fr = ic.Frame({"center_x": 0.0, "center_y": cy, "floor_z": zmin, "scale": LEG / leg})
    M = frame_matrix(fr)
    for o in meshes:
        o.data.transform(M, shape_keys=True)
        for m in [m for m in o.modifiers if m.type == "ARMATURE"]:
            o.modifiers.remove(m)
        for m in o.modifiers:
            if m.type == "SUBSURF":
                m.levels = 0; m.render_levels = min(m.render_levels, 1)
    cfg = {"joints": js, "arms_deform": True}
    arm = ic.build_rig(cid, cfg, fr)
    named = [o for o in meshes if "body" in o.name.lower() or "skin" in o.name.lower()]
    body = max(named or meshes, key=lambda o: len(o.data.vertices))
    for o in meshes:
        ws = weights[o.name]
        keep_groups = set()
        for m in o.modifiers:
            vg = getattr(m, "vertex_group", "")
            if vg:
                keep_groups.add(vg)
        for g in list(o.vertex_groups):
            if g.name not in keep_groups:
                o.vertex_groups.remove(g)
        groups = {n: o.vertex_groups.new(name=n) for n in OUR_BONES}
        for i, w in enumerate(ws):
            tot = sum(w.values())
            if tot <= 0:
                z = o.data.vertices[i].co.z
                w = {"head": 1.0} if z > fr.p(*js["neck"])[2] else {"spine": 1.0}; tot = 1.0
            for n, v in w.items():
                if v / tot > 1e-4:
                    groups[n].add([i], v / tot, "REPLACE")
        o.parent = arm
        mod = o.modifiers.new("Armature", "ARMATURE"); mod.object = arm
        if o.modifiers.find("Armature") > 0:
            with bpy.context.temp_override(object=o, active_object=o):
                bpy.ops.object.modifier_move_to_index(modifier="Armature", index=0)
        o.name = f"{cid}_body" if o is body else f"{cid}_{norm(o.name)[:24]}"
        if o.data.shape_keys:
            for kb in o.data.shape_keys.key_blocks:
                kb.value = 0.0
    face = face_shape_keys(meshes)
    prune_shape_keys(meshes, face)
    return arm, meshes, js, fr, face


def prune_shape_keys(meshes, face):
    """Keep only the shape keys the face animation drives (files shrink a lot)."""
    used = {(o, k) for lst in face.values() for o, k in lst}
    for o in meshes:
        sk = o.data.shape_keys
        if not sk:
            continue
        keep = {k for on, k in used if on == o.name}
        if not keep:
            o.shape_key_clear()
            continue
        for kb in list(sk.key_blocks)[1:]:
            if kb.name not in keep:
                o.shape_key_remove(kb)


def build_unrigged(cid, meshes, h, out_dir, tmp, src_path):
    joints, tp, zmin, hanging = measure_body(meshes, h)
    eyes, jaw = find_face_parts(meshes)
    # hand the multi-part pipeline a clean .blend with just these meshes
    for o in meshes:
        bake_to_world(o)
    parts_blend = tmp / "parts.blend"
    bpy.data.libraries.write(str(parts_blend), set(meshes), fake_user=True)
    cy = joints["hips"][1]
    leg = joints["thigh.L"][2] - joints["ankle.L"][2]
    cfg = {"id": cid, "pipeline": "parts", "source": str(parts_blend), "transform":
           {"center_x": 0.0, "center_y": cy, "floor_z": zmin, "scale": LEG / leg},
           "max_subsurf": 1, "max_part_tris": 20000, "skip_objects": ["backup"], "recolor": {},
           "arms_deform": bool(tp or hanging), "joints": {k: list(v) for k, v in joints.items()},
           "face_parts": {"eyes": [o.name for o in eyes], "jaw": [o.name for o in jaw],
                          "jaw_drop": 0.006 * h}}
    if tp:
        cfg["tpose"] = tp
        for s in ("L", "R"):
            for n in ("shoulder", "elbow", "hand"):
                cfg["joints"].pop(f"{n}.{s}", None)
    elif hanging:
        cfg["arms_down"] = hanging
    else:
        warn("arms are not in a T-pose: they stay fixed to the chest (send a T-pose model for waving arms)")
    REPORT["checks"]["measured"] = {"tpose": bool(tp), "arms_down": bool(hanging),
                                    "crotch_z": round(joints["hips"][2] - zmin, 3),
                                    "neck_z": round(joints["neck"][2] - zmin, 3)}
    if tp:
        REPORT["checks"]["measured"]["arms"] = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in tp.items()
                                                if k not in ("profile",)}
        if tp.get("profile"):
            REPORT["checks"]["measured"]["arms"]["profile"] = [[round(c, 3) for c in q] for q in tp["profile"][::5]]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    fr = ic.Frame(cfg["transform"])
    body, arm, cfg = ic.build_parts_character(cid, cfg, fr)
    parts = [o for o in bpy.data.objects if o.type == "MESH"]
    face = {}
    return arm, parts, cfg["joints"], fr, face


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--out", default="")       # default: private_assets/Characters/<id> (never the public repo)
    a = ap.parse_args(argv)
    cid = re.sub(r"[^a-z0-9_]", "_", a.id.lower()).strip("_")
    src = Path(a.source).resolve()
    out_dir = Path(a.out).resolve() if a.out else ROOT / "private_assets" / "Characters" / cid
    tmp = Path(tempfile.mkdtemp(prefix="autochar_"))
    REPORT.update({"id": cid, "source": src.name})
    load_source(src)
    meshes = remove_logo_objects(visible_meshes())
    if not meshes:
        raise SystemExit("no visible meshes in the model")
    rigged = {}
    for o in meshes:
        ao = armature_of(o)
        if ao is not None:
            rigged.setdefault(ao.name, []).append(o)
    arm_src = None
    if rigged:
        name = max(rigged, key=lambda k: sum(len(o.data.vertices) for o in rigged[k]))
        arm_src = bpy.data.objects[name]
        loose = [o for o in meshes if o not in rigged[name]]
        for o in loose:                       # props not skinned to the rig (e.g. a hat) ride on the head/body
            if o.parent and o.parent.type == "ARMATURE" and o.parent_type == "BONE":
                rigged[name].append(o)        # bone-parented: kept, weighted rigidly below
            else:
                bpy.data.objects.remove(o, do_unlink=True)
        meshes = rigged[name]
    for o in meshes:                            # apply the rest pose: their pose must not leak in
        ao = armature_of(o)
        if ao is not None:
            ao.data.pose_position = "REST"
    bpy.context.view_layer.update()
    # orientation: bring world-space copies around (needs baked coords first)
    for o in meshes:
        if o.parent_type == "BONE":
            mw = o.matrix_world.copy(); bn = o.parent_bone; par = o.parent
            o.parent = None; o.matrix_world = mw
            o["_rigid_bone"] = bn
    tmp_world = []
    for o in meshes:
        if not armature_of(o):
            bake_to_world(o)
    eyes, _ = find_face_parts(meshes)
    face_hint = None
    if eyes:
        h_all = all_points(meshes, 50)
        cx = sum(p[0] for p in h_all) / len(h_all); cy = sum(p[1] for p in h_all) / len(h_all)
        mw = eyes[0].matrix_world
        ep = [mw @ v.co for v in eyes[0].data.vertices]
        face_hint = (sum(p.x for p in ep) / len(ep) - cx, sum(p.y for p in ep) / len(ep) - cy)
    if arm_src is not None:
        # orientation for rigged models is fixed after baking (bones and mesh rotate together)
        mw = arm_src.matrix_world
        h = None
    rebuild_materials(meshes, tmp)
    limit_triangles(meshes)
    result = None
    if arm_src is not None:
        pts = []
        for o in meshes:
            mw = o.matrix_world
            vs = o.data.vertices
            pts += [mw @ vs[i].co for i in range(0, len(vs), max(1, len(vs) // 5000))]
        h = max(p.z for p in pts) - min(p.z for p in pts)
        REPORT["pipeline"] = "rigged"
        result = build_rigged(cid, meshes, arm_src, h, out_dir, tmp)
        if result is not None:
            arm, meshes, js, fr, keys = result
            REPORT["face"] = "shapekeys" if any(k.startswith(("blink", "jaw")) for k in keys) else "none"
            REPORT["checks"]["face_channels"] = sorted(keys)
            arm["face_kind"] = "shapekeys" if keys else "none"
            arm["face_keys"] = json.dumps(keys)
            face = {"kind": "shapekeys", "keys": keys}
    if result is None:
        h = fix_orientation(meshes, face_hint)
        REPORT["pipeline"] = "measured"
        arm, meshes, js, fr, _ = build_unrigged(cid, meshes, h, out_dir, tmp, src)
        if arm.get("face_kind") == "parts" and (arm.get("face_eyes") or arm.get("face_jaw")):
            REPORT["face"] = "parts"
            sys.path.insert(0, str(ROOT / "scripts"))
            face = _parts_face_for_check(arm)
        else:
            REPORT["face"] = "none"; arm["face_kind"] = "none"
            face = {"kind": "none"}
    if REPORT["face"] == "none":
        face = painted_face_or_none(cid, arm, meshes) or face
    joints_rig = {k: fr.p(*v) for k, v in js.items()}
    finalize(cid, arm, [o for o in meshes if o.name in bpy.data.objects], js, fr, out_dir, face)
    validate(arm, [o for o in meshes if o.name in bpy.data.objects], joints_rig)
    (out_dir / f"{cid}_report.json").write_text(json.dumps(REPORT, indent=2, default=str))
    print("AUTO_CHARACTER_REPORT " + json.dumps(REPORT, default=str))


def painted_face_or_none(cid, arm, meshes):
    """Single-mesh models with the face painted in the texture: add blinking lids and a talking
    mouth to the material (tools/painted_face.py)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import painted_face
    live = [o for o in meshes if o.name in bpy.data.objects and o.type == "MESH"]
    head_z = (arm.matrix_world @ arm.data.bones["head"].head_local).z
    top = max((o.matrix_world @ v.co).z for o in live for v in o.data.vertices)
    try:
        info = painted_face.find_painted_face(live, head_z, top)
    except Exception as e:                       # never lose the build over the face
        warn(f"painted face: could not read the texture ({e})")
        return None
    if not info:
        return None
    # the face is painted on whichever part is in front at the eyes
    from mathutils.bvhtree import BVHTree
    e0 = info["eyes"][0]; best = None
    for o in live:
        if o.parent_type == "BONE":
            continue
        dg = bpy.context.evaluated_depsgraph_get()
        t = BVHTree.FromObject(o, dg, deform=False)
        hit = t.ray_cast(Vector((info["front_x"] + 1, e0["y"], e0["z"])), Vector((-1, 0, 0)))
        if hit[0] is not None and (best is None or hit[0].x > best[0]):
            best = (hit[0].x, o)
    body = best[1] if best else (bpy.data.objects.get(f"{cid}_body") or max(live, key=lambda o: len(o.data.vertices)))
    mats = painted_face.add_painted_face(body, info)
    if not mats:
        return None
    lids = painted_face.add_lid_shells(body, info)
    if lids is not None:
        meshes.append(lids); mats.append(lids.data.materials[0].name)
    arm["face_kind"] = "shader"; arm["face_material"] = mats[0]; arm["face_materials"] = mats
    arm["face_center"] = [info["front_x"], 0.0, sum(e["z"] for e in info["eyes"]) / 2 - 0.3 * info["eye_sep"]]
    REPORT["face"] = "painted"
    REPORT["checks"]["painted_face"] = {
        "eyes": [[round(e["y"], 3), round(e["z"], 3), round(e["ry"], 3), round(e["rz"], 3)] for e in info["eyes"]],
        "mouth": [round(info["mouth"]["y"], 3), round(info["mouth"]["z"], 3), round(info["mouth"]["hw"], 3)],
        "mouth_found_in_texture": info["mouth"]["found"]}
    if not info["mouth"]["found"]:
        warn("painted face: no clear mouth line in the texture; the talking mouth is placed by proportion")
    return {"kind": "shader", "nodes": [bpy.data.materials[m].node_tree.nodes for m in mats],
            "center": arm["face_center"], "eye_sep": info["eye_sep"]}


def _parts_face_for_check(arm):
    eyes, jaws = [], []
    for n in arm.get("face_eyes", []):
        o = bpy.data.objects.get(n)
        if o:
            eyes.append((o, tuple(o.scale), 2))
    for n in arm.get("face_jaw", []):
        o = bpy.data.objects.get(n)
        if o:
            bone = arm.data.bones[o.parent_bone]
            down = bone.matrix_local.to_3x3().inverted() @ Vector((0, 0, -float(arm.get("jaw_drop", 0.01))))
            jaws.append((o, tuple(o.location), tuple(down)))
    return {"kind": "parts", "eyes": eyes, "jaws": jaws}


if __name__ == "__main__":
    main()
