"""Automatic prop / background import: any model file in, a render-ready library asset out.

Runs inside Blender (the character build, tools/auto_character.py, is separate and unchanged):

    blender --background --factory-startup --python tools/auto_asset.py -- \
        --kind prop --source toy_car.glb --id toy_car --out private_assets/Props/toy_car
    blender ... -- --kind background --source bedroom.fbx --id bedroom --out private_assets/Backgrounds/bedroom

prop:        visible meshes only, clean materials (same rules as characters), logos removed,
             at most 60k triangles, joined into one object "lib_prop_<id>" standing on the floor
             (z = 0) and centred, every animation/armature pose applied. Ground / shadow planes
             that came with the model are dropped. A vehicle (round parts standing on the floor in
             pairs: wheels) keeps each wheel as its own object "lib_prop_<id>_wheel_<fl|fr|rl|rr>"
             with its pivot on the axle, parented to the body, so the renderer can roll it; the
             body faces -Y (its front) like every model.
background:  the whole scene used as the set. Clean materials, at most 300k triangles, lights and
             cameras removed. The floor is found by casting rays, the biggest open floor area
             becomes the stage where characters walk (moved to the engine's stage at x -1.5,
             y 0.25, z 0), furniture standing in the walking lane and every wall between the camera
             and the stage is cut away (a dollhouse cut), and a ground plane fills any hole.

Writes <out>/<id>.blend, <id>_check.png and <id>_report.json, and prints
AUTO_ASSET_REPORT {json} for tools/import_private_models.py.
"""
from __future__ import annotations
import argparse, json, math, re, sys, tempfile
from pathlib import Path

import bpy
import bmesh
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auto_character as ac            # noqa: E402  (loader, materials, logos, triangle budget)

ROOT = Path(__file__).resolve().parent.parent
# The engine's stage (scripts/blender_engine.py): characters walk x -7.5..4, y -1.4..1.8; the
# camera is on the -y side. A background is moved so its open floor lands here.
STAGE_CENTER = Vector((-1.5, 0.25, 0.0))
STAGE_HALF = (5.75, 1.6)               # half size along x / y
CLEAR_HEIGHT = 2.4                     # nothing may stand in the walking lane below this
REPORT = {"warnings": [], "checks": {}}
STAGE_OVERRIDE = None                  # (x, y, turn_deg) of the stage in the model, from --stage


def warn(msg):
    REPORT["warnings"].append(msg)
    print("[auto_asset] WARNING:", msg)


# ---------------------------------------------------------------------------
def scene_meshes(kind):
    """Visible meshes. Props drop helper objects (ground planes, widgets); backgrounds keep all."""
    out = []
    for o in bpy.context.scene.objects:
        if o.type != "MESH" or o.hide_render or len(getattr(o.data, "polygons", [])) == 0:
            continue
        if kind == "prop" and ac.is_junk(o):
            continue
        out.append(o)
    return out


def apply_everything(meshes):
    """Bake modifiers, armature poses and parenting into plain world-space meshes."""
    dg = bpy.context.evaluated_depsgraph_get()
    for o in meshes:
        ev = o.evaluated_get(dg)
        me = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
        mw = o.matrix_world.copy()
        o.modifiers.clear()
        if o.data.shape_keys:
            o.shape_key_clear()
        o.data = me
        o.parent = None
        o.matrix_world = Matrix.Identity(4)
        o.data.transform(mw)
        o.animation_data_clear()
    for o in list(bpy.context.scene.objects):            # rigs, lights, cameras, empties go
        if o.type != "MESH":
            bpy.data.objects.remove(o, do_unlink=True)
    for o in list(bpy.context.scene.objects):
        if o not in meshes:
            bpy.data.objects.remove(o, do_unlink=True)


def bounds(meshes):
    lo = Vector((1e9, 1e9, 1e9)); hi = Vector((-1e9, -1e9, -1e9))
    for o in meshes:
        for v in o.data.vertices:
            p = o.matrix_world @ v.co
            lo = Vector(map(min, lo, p)); hi = Vector(map(max, hi, p))
    return lo, hi


def transform_all(meshes, m):
    for o in meshes:
        o.data.transform(m)
        o.data.update()


def unit_fix(meshes, kind):
    """Models exported in centimetres or at toy scale are brought to metres."""
    lo, hi = bounds(meshes)
    size = max(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z)
    s = 1.0
    if kind == "prop" and size > 60:
        s = 0.01 if size * 0.01 > 0.05 else 1.0 / size
    elif kind == "prop" and size < 0.01:
        s = 0.3 / max(size, 1e-6)
    elif kind == "background" and size > 1500:
        s = 0.01
    elif kind == "background" and size < 3:
        s = 30.0 / max(size, 1e-6)
    if s != 1.0:
        warn(f"model was {size:.3g} units across: scaled by {s:.3g} (unit fix)")
        transform_all(meshes, Matrix.Scale(s, 4))
    return s


# ---------------------------------------------------------------------------
def drop_ground_planes(meshes):
    """Sketchfab-style ground / shadow planes: a flat, almost empty sheet at the bottom that is
    wider than everything else. They would show as a white square under the prop."""
    if len(meshes) < 2:
        return meshes
    keep = []
    for o in meshes:
        others = [m for m in meshes if m is not o]
        lo, hi = bounds([o]); olo, ohi = bounds(others)
        flat = (hi.z - lo.z) < 0.01 * max(ohi.z - olo.z, 1e-6)
        named = any(k in (o.name + " " + " ".join(m.name for m in o.data.materials if m)).lower()
                    for k in ("ground", "shadow", "floor", "plane", "backdrop"))
        wide = (hi.x - lo.x) >= 0.9 * (ohi.x - olo.x) and (hi.y - lo.y) >= 0.9 * (ohi.y - olo.y)
        if flat and lo.z <= olo.z + 0.02 * (ohi.z - olo.z) and len(o.data.polygons) <= 16 and (wide or named):
            continue
        keep.append(o)
    if not keep:
        return meshes
    for o in [m for m in meshes if m not in keep]:
        warn(f"dropped the ground plane '{o.name}' that came with the model")
        bpy.data.objects.remove(o, do_unlink=True)
    return keep


def _islands(bm):
    """Loose parts of a bmesh: (faces, min corner, max corner)."""
    bm.faces.ensure_lookup_table()
    seen, out = set(), []
    for f in bm.faces:
        if f.index in seen:
            continue
        stack, comp = [f], []
        seen.add(f.index)
        while stack:
            g = stack.pop(); comp.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h.index not in seen:
                        seen.add(h.index); stack.append(h)
        pts = [v.co for g in comp for v in g.verts]
        lo = Vector([min(p[i] for p in pts) for i in range(3)])
        hi = Vector([max(p[i] for p in pts) for i in range(3)])
        out.append((comp, lo, hi))
    return out


def find_wheels(obj):
    """Wheels of a vehicle: round loose parts touching the floor, driving along y, away from the
    centre line, plus the rims / hubs inside each. Returns [(name, set(face index), centre, radius)]."""
    bm = bmesh.new(); bm.from_mesh(obj.data)
    isl = _islands(bm)
    lo, hi = bounds([obj]); H = hi.z - lo.z; W = hi.x - lo.x
    seeds = []
    for faces, a, b in isl:
        d = b - a
        if a.z > lo.z + 0.04 * H or not (0.12 * H <= d.z <= 0.6 * H):
            continue
        if abs(d.y - d.z) > 0.2 * d.z or d.x > 0.8 * d.z:          # round seen from the side, not too wide
            continue
        if abs((a.x + b.x) / 2) < 0.2 * W:                           # wheels sit at the sides
            continue
        seeds.append([a.copy(), b.copy()])
    wheels = []                                                       # merge the parts of one wheel
    for a, b in seeds:
        c = (a + b) / 2
        for w in wheels:
            wc = (w[0] + w[1]) / 2
            if (c.x > 0) == (wc.x > 0) and abs(c.y - wc.y) < 0.3 * (b.z - a.z) and abs(c.z - wc.z) < 0.3 * (b.z - a.z):
                w[0] = Vector(map(min, w[0], a)); w[1] = Vector(map(max, w[1], b)); break
        else:
            wheels.append([a, b])
    if len(wheels) < 2 or len(wheels) > 8:
        bm.free(); return []
    out = []
    for a, b in wheels:
        dia = b.z - a.z; tol = 0.06 * dia; side = 1 if a.x + b.x > 0 else -1
        inner = (min(a.x, b.x) - 0.5 * dia) if side > 0 else (max(a.x, b.x) + 0.5 * dia)
        faces = set()
        for fs, ia, ib in isl:                                        # tyre, rim, hub, bolts...
            inside_yz = ia.y >= a.y - tol and ib.y <= b.y + tol and ia.z >= a.z - tol and ib.z <= b.z + tol
            inside_x = (ia.x >= inner and ib.x <= b.x + tol) if side > 0 else (ib.x <= inner and ia.x >= a.x - tol)
            if inside_yz and inside_x:
                faces |= {f.index for f in fs}
        c = Vector(((a.x + b.x) / 2, (a.y + b.y) / 2, (a.z + b.z) / 2))
        out.append([c, dia / 2, faces])
    bm.free()
    ys = sorted(w[0].y for w in out); mid = (ys[0] + ys[-1]) / 2
    named = []
    for n, (c, r, faces) in enumerate(sorted(out, key=lambda w: (w[0].y, w[0].x))):
        if len(out) == 4:      # front is -y; the car's left is +x when it faces -y
            name = ("f" if c.y < mid else "r") + ("l" if c.x > 0 else "r")
        else:
            name = str(n + 1)
        named.append((name, faces, c, r))
    return named


def split_wheels(cid, obj):
    """Cut each wheel out of the body into its own object, pivot on the axle, parented to the body."""
    wheels = find_wheels(obj)
    if not wheels:
        return []
    objs = []
    for name, faces, c, r in wheels:
        w = obj.copy(); w.data = obj.data.copy()
        bpy.context.scene.collection.objects.link(w)
        bm = bmesh.new(); bm.from_mesh(w.data); bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.index not in faces], context="FACES")
        bm.to_mesh(w.data); bm.free()
        w.data.transform(Matrix.Translation(-c))
        w.location = c
        w.name = w.data.name = f"lib_prop_{cid}_wheel_{name}"
        objs.append(w)
    gone = set().union(*(f for _n, f, _c, _r in wheels))
    bm = bmesh.new(); bm.from_mesh(obj.data); bm.faces.ensure_lookup_table()
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.index in gone], context="FACES")
    bm.to_mesh(obj.data); bm.free(); obj.data.update()
    for w in objs:
        w.parent = obj                       # body sits at the origin with identity transform
    radius = sum(r for *_x, r in wheels) / len(wheels)
    REPORT["checks"].update({"vehicle": True, "wheels": [n for n, *_x in wheels], "wheel_radius": round(radius, 3)})
    print(f"[auto_asset] vehicle: {len(objs)} wheels ({', '.join(n for n, *_x in wheels)}), radius {radius:.2f} m")
    return objs


def build_prop(cid, meshes, out_dir, tmp):
    ac.MAX_TRIS = 60_000
    ac.REPORT = REPORT
    meshes = drop_ground_planes(meshes)
    ac.rebuild_materials(meshes, tmp)
    ac.limit_triangles(meshes)
    unit_fix(meshes, "prop")
    lo, hi = bounds(meshes)
    transform_all(meshes, Matrix.Translation(Vector((-(lo.x + hi.x) / 2, -(lo.y + hi.y) / 2, -lo.z))))
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    if len(meshes) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    obj.name = obj.data.name = f"lib_prop_{cid}"
    lo, hi = bounds([obj])
    dims = [round(hi[i] - lo[i], 3) for i in range(3)]
    obj["built_height"] = dims[2]
    REPORT["checks"].update({"dimensions_m": dims, "triangles": ac.tris_of(obj)})
    wheels = split_wheels(cid, obj)
    check_sheet_prop(cid, obj, dims, out_dir / f"{cid}_check.png")
    return [obj] + wheels


# ---------------------------------------------------------------------------
def _ray(origin, direction, dist):
    hit, loc, nrm, _i, _o, _m = bpy.context.scene.ray_cast(bpy.context.evaluated_depsgraph_get(),
                                                          origin, direction, distance=dist)
    return (loc, nrm) if hit else (None, None)


def find_stage(meshes):
    """Floor height, stage centre and angle, and a scale for rooms too small for the stage.

    Grid cells (seen from below, so ceilings never hide the floor): "free" floor, "blocked"
    floor (furniture on it) or "other" (walls, steps, other heights). The stage goes where the
    walking lane is open floor, the floor in front of it (camera side) is open too, and there
    is scenery behind it (so a garden stage faces the tree and fence, a room faces its shelves).
    """
    bpy.context.view_layer.update()
    lo, hi = bounds(meshes)
    span = max(hi.x - lo.x, hi.y - lo.y)
    step = max(0.35, span / 110.0)
    nx = int((hi.x - lo.x) / step) + 1; ny = int((hi.y - lo.y) / step) + 1
    hits = {}
    for i in range(nx):
        for j in range(ny):
            x, y = lo.x + i * step, lo.y + j * step
            loc, nrm = _ray(Vector((x, y, lo.z - 1.0)), Vector((0, 0, 1)), (hi.z - lo.z) + 2.0)
            if loc is None:
                continue
            z, flat = loc.z, abs(nrm.z) > 0.85
            for _ in range(6):            # floor slabs / stacked layers: climb to the walkable top
                # inside a slab the next face up faces up (its top); a table seen from the
                # floor faces down, so tables are never climbed onto
                up, un = _ray(Vector((x, y, z + 0.002)), Vector((0, 0, 1)), 1.0)
                if up is None or un.z <= 0.85:
                    break
                z, flat = up.z, True
            hits[(i, j)] = (z, flat)
    zs = [round(z / 0.05) * 0.05 for z, flat in hits.values() if flat]
    if not zs:
        warn("no floor found: the stage is placed at the bottom of the model")
        return Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z)), 0.0, 1.0
    counts = {}
    for z in zs:
        counts[z] = counts.get(z, 0) + 1
    z0 = max(counts, key=lambda z: (counts[z], -z))       # the most common walkable height
    cell = {}
    covered = set()
    for k, (z, flat) in hits.items():
        if flat and abs(z - z0) <= 0.25:
            up, _ = _ray(Vector((lo.x + k[0] * step, lo.y + k[1] * step, z + 0.05)), Vector((0, 0, 1)), CLEAR_HEIGHT)
            cell[k] = "free" if up is None else "blocked"
            if up is None:
                roof, _ = _ray(Vector((lo.x + k[0] * step, lo.y + k[1] * step, z + CLEAR_HEIGHT)), Vector((0, 0, 1)), 8.0)
                if roof is not None:
                    covered.add(k)
        else:
            cell[k] = "other"
    free_n = sum(1 for v in cell.values() if v == "free")
    # a room: most of its open floor has a ceiling. Floor outside it (a terrace, the margin a
    # model's floor plate sticks out past the walls) is not where the story happens
    indoor = free_n > 0 and len(covered) > 0.3 * free_n
    if indoor:
        for k in cell:
            if cell[k] == "free" and k not in covered:
                cell[k] = "outside"

    def at(gx, gy):
        return cell.get((round((gx - lo.x) / step), round((gy - lo.y) / step)))

    hx, hy = STAGE_HALF
    ds = max(step, 0.5)
    lane = [(u * ds, v * ds) for u in range(-int(hx / ds), int(hx / ds) + 1) for v in range(-int(hy / ds), int(hy / ds) + 1)]
    front = [(u * ds, -hy - v * ds) for u in range(-int(hx / ds), int(hx / ds) + 1) for v in range(1, int(3.0 / ds) + 1)]
    back = [(u * ds, hy + v * ds) for u in range(-int((hx + 2) / ds), int((hx + 2) / ds) + 1) for v in range(1, int(8.0 / ds) + 1)]
    best = None
    cstep = max(1.0, step)
    for ci in range(int((hi.x - lo.x) / cstep) + 1):
        for cj in range(int((hi.y - lo.y) / cstep) + 1):
            cx = lo.x + ci * cstep; cy = lo.y + cj * cstep
            if at(cx, cy) is None:
                continue
            for ang in (0.0, math.pi / 2, math.pi, -math.pi / 2):
                ca, sa = math.cos(ang), math.sin(ang)
                def kinds(pts):
                    return [at(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in pts]
                lk = kinds(lane)
                score = sum(1.0 if k == "free" else 0.3 if k == "outside" else 0.25 if k == "blocked" else 0.0
                            for k in lk)
                score += 0.3 * sum(1 for k in kinds(front) if k == "free")
                score += 0.35 * min(len(lane) * 0.6, sum(1 for k in kinds(back) if k in ("blocked", "other")))
                if best is None or score > best[0]:
                    best = (score, cx, cy, ang)
    _score, cx, cy, ang = best
    ca, sa = math.cos(ang), math.sin(ang)

    def run(dx, dy):                       # floor length from the centre along a local direction
        n = 0
        while n * ds < 30:
            k = at(cx + (dx * n * ds) * ca - (dy * n * ds) * sa, cy + (dx * n * ds) * sa + (dy * n * ds) * ca)
            if k not in ("free", "blocked", "outside"):
                break
            n += 1
        return n * ds
    width = run(1, 0) + run(-1, 0); depth = run(0, 1) + run(0, -1)
    need_w, need_d = 2 * hx + 0.8, 2 * hy + 1.2
    scale = max(1.0, need_w / max(width, 0.5), need_d / max(depth, 0.5))
    if scale > 1.0:
        warn(f"open floor {width:.1f} x {depth:.1f} m is smaller than the stage: scaled x{min(scale, 1.6):.2f}"
             + ("" if scale <= 1.6 else " (still small: walls in the walking lane are cut away)"))
        scale = min(scale, 1.6)
    REPORT["checks"]["open_floor_m"] = [round(width, 1), round(depth, 1)]
    REPORT["checks"]["stage"] = {"centre": [round(cx, 2), round(cy, 2), round(z0, 2)], "turn_deg": round(math.degrees(ang)),
                                 "model": [[round(v, 1) for v in lo], [round(v, 1) for v in hi]], "score": round(_score, 1)}
    return Vector((cx, cy, z0)), ang, scale


def place_background(meshes, center, ang, scale=1.0):
    """Move the chosen stage onto the engine's stage, camera side towards -y."""
    m = (Matrix.Translation(STAGE_CENTER) @ Matrix.Scale(scale, 4) @ Matrix.Rotation(-ang, 4, "Z")
         @ Matrix.Translation(-center))
    transform_all(meshes, m)


CEILING_COLOR = []
CEILING_Z = []                         # height of the room's ceiling (set by dollhouse_cut)                     # colours of the ceiling where it was found


def _flat_color(mat):
    """Base colour of a material (its texture's average when it has one), for a plain fill."""
    if mat is None or not mat.use_nodes:
        return (0.86, 0.85, 0.82)
    b = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if b is None:
        return (0.86, 0.85, 0.82)
    lk = b.inputs["Base Color"].links
    if lk and lk[0].from_node.type == "TEX_IMAGE" and lk[0].from_node.image:
        img = lk[0].from_node.image
        try:
            px = list(img.pixels)
            n = len(px) // 4
            step = max(1, n // 4000)
            cs = [sum(px[i * 4 + k] for i in range(0, n, step)) / len(range(0, n, step)) for k in range(3)]
            return tuple(cs)
        except Exception:
            return (0.86, 0.85, 0.82)
    return tuple(b.inputs["Base Color"].default_value[:3])


def _ceiling_height():
    """Height of the room's ceiling over the stage, or None outdoors.

    A ceiling is a big flat surface overhead; its normal may point either way (many room
    models are built from one-sided planes facing up). Tree crowns and lamps are too small
    to count, so gardens keep their trees."""
    dg = bpy.context.evaluated_depsgraph_get()
    zs = []
    for dx, dy in ((0, 0), (-3, 0), (3, 0), (0, 1), (-3, 1), (3, 1)):
        o = STAGE_CENTER + Vector((dx, dy, 0.3))
        for _ in range(4):                       # look past lamps and shelves to the ceiling
            hit, loc, nrm, _i, obj, _m = bpy.context.scene.ray_cast(dg, o, Vector((0, 0, 1)), distance=8.0)
            if not hit:
                break
            big = obj is not None and min(obj.dimensions.x, obj.dimensions.y) * max(obj.scale) >= 4.0
            if abs(nrm.z) > 0.7 and big and loc.z >= STAGE_CENTER.z + 2.0:   # tables are not ceilings
                zs.append(loc.z)
                mat = None
                if obj.type == "MESH" and obj.material_slots and _i < len(obj.data.polygons):
                    mat = obj.material_slots[obj.data.polygons[_i].material_index].material
                CEILING_COLOR.append(_flat_color(mat))
                break
            o = loc + Vector((0, 0, 0.01))
    if len(zs) < 2:
        return None
    return min(zs)


def dollhouse_cut(meshes):
    """Remove geometry standing in the walking lane and everything between camera and stage."""
    hx, hy = STAGE_HALF
    x0, x1 = STAGE_CENTER.x - hx - 1.0, STAGE_CENTER.x + hx + 1.0
    y0, y1 = STAGE_CENTER.y - hy - 0.2, STAGE_CENTER.y + hy + 0.3
    removed = 0
    # Interiors: a downward-facing surface above the stage is the ceiling; everything at that
    # level goes (exteriors have none, so trees and roofs are never touched).
    bpy.context.view_layer.update()
    ceiling_z = _ceiling_height()
    REPORT["checks"]["interior"] = ceiling_z is not None
    if ceiling_z is not None:
        REPORT["checks"]["ceiling_m"] = round(ceiling_z - STAGE_CENTER.z, 2)
        CEILING_Z.append(ceiling_z)
    def zone(c):
        in_lane = x0 < c.x < x1 and y0 < c.y < y1 and 0.06 <= c.z < CLEAR_HEIGHT
        in_front = c.y < y0 and -16 < c.x < 12 and 0.06 <= c.z < 12            # camera side
        return in_lane or in_front

    for o in list(meshes):
        bm = bmesh.new(); bm.from_mesh(o.data)
        kill = set()
        # connected parts: a piece of furniture standing in the lane (or in front) goes whole
        seen = set()
        for f0 in bm.faces:
            if f0.index in seen:
                continue
            part, todo = [], [f0]
            seen.add(f0.index)
            while todo:
                f = todo.pop(); part.append(f)
                for e in f.edges:
                    for g in e.link_faces:
                        if g.index not in seen:
                            seen.add(g.index); todo.append(g)
            pts = [v.co for f in part for v in f.verts]
            lo_ = Vector(map(min, *pts)) if len(pts) > 1 else pts[0]
            hi_ = Vector(map(max, *pts)) if len(pts) > 1 else pts[0]
            size = max(hi_.x - lo_.x, hi_.y - lo_.y)
            mid = (lo_ + hi_) / 2
            if hi_.z - lo_.z > 0.03 and size < 4.0:       # furniture, trees, toys: whole or nothing
                if ceiling_z is not None and lo_.z >= ceiling_z - 0.4:
                    kill.update(part)                     # upstairs furniture (its floor is cut away)
                elif zone(Vector((mid.x, mid.y, max(mid.z, 0.07)))):
                    kill.update(part)
                continue
            for f in part:                                # big parts (walls): face by face
                c = f.calc_center_median()
                if c.z < 0.06 and f.normal.z < -0.7:
                    kill.add(f)                           # undersides at floor level are never seen
                elif zone(c):
                    kill.add(f)
                elif f.normal.z < -0.7 and c.z > CLEAR_HEIGHT - 0.3:
                    kill.add(f)                           # ceilings hide the stage
                elif ceiling_z is not None and min(v.co.z for v in f.verts) >= ceiling_z - 0.05:
                    kill.add(f)
        if kill:
            removed += len(kill)
            bmesh.ops.delete(bm, geom=list(kill), context="FACES")
            bm.to_mesh(o.data); o.data.update()
        bm.free()
        if len(o.data.polygons) == 0:
            meshes.remove(o); bpy.data.objects.remove(o, do_unlink=True)
    REPORT["checks"]["faces_cut"] = removed
    return meshes


FLOOR_UV = []                          # set by floor_material for texture atlases


def floor_material(meshes):
    """Material of the floor around the stage (for the filler ground plane): the one most of
    the floor is made of, so a rug in the middle of the room is not copied over the world."""
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    votes = {}
    uvs = {}
    for gx in range(-12, 13):
        for gy in range(-6, 13):
            o = STAGE_CENTER + Vector((gx * 0.5, gy * 0.5, 1.0))
            hit, loc, nrm, idx, obj, _m = bpy.context.scene.ray_cast(dg, o, Vector((0, 0, -1)), distance=1.3)
            if not hit or obj is None or obj.type != "MESH" or nrm.z < 0.85 or abs(loc.z - STAGE_CENTER.z) > 0.12:
                continue
            poly = obj.data.polygons[idx] if idx < len(obj.data.polygons) else None
            if poly is not None and obj.material_slots:
                m = obj.material_slots[poly.material_index].material
                if m is not None:
                    votes[m.name] = votes.get(m.name, 0) + 1
                    uv = obj.data.uv_layers.active
                    if uv is not None:
                        uvs.setdefault(m.name, []).append([uv.data[li].uv.copy() for li in poly.loop_indices])
    if votes:
        name = max(votes, key=votes.get)
        FLOOR_UV.clear()
        polys = uvs.get(name, [])
        if polys:
            pts = [u for poly in polys for u in poly]
            span = max(max(u.x for u in pts) - min(u.x for u in pts), max(u.y for u in pts) - min(u.y for u in pts))
            if span < 0.9:
                # a texture atlas (the floor uses a corner of an image holding many things): a plane
                # mapped 0..1 would show the whole sheet, so the filler takes the floor's colour only
                c = polys[0]
                FLOOR_UV.append((sum(u.x for u in c) / len(c), sum(u.y for u in c) / len(c)))
                REPORT["checks"]["fill"] = "floor colour (texture atlas)"
        return bpy.data.materials[name]
    m = bpy.data.materials.new("lib_ground_fill"); m.use_nodes = True
    m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.45, 0.42, 0.36, 1)
    return m


def _covered(center):
    """Something overhead (a ceiling or roof) above the chosen floor spot."""
    bpy.context.view_layer.update()
    loc, nrm = _ray(Vector((center.x, center.y, center.z + 0.3)), Vector((0, 0, 1)), 40.0)
    return loc is not None


def place_backdrop(meshes):
    """Stand the model behind the stage: real size, front (-y) edge just behind the walking
    lane, centred on the stage, bottom on the ground."""
    lo, hi = bounds(meshes)
    back = STAGE_CENTER.y + STAGE_HALF[1] + 0.8
    t = Vector((STAGE_CENTER.x - (lo.x + hi.x) / 2, back - lo.y, -lo.z))
    transform_all(meshes, Matrix.Translation(t))
    REPORT["checks"]["open_floor_m"] = [round(2 * STAGE_HALF[0], 1), round(2 * STAGE_HALF[1], 1)]


def _flat_mat(name, rgb, rough=0.9):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*rgb, 1); b.inputs["Roughness"].default_value = rough
    return m


def backdrop_ground(cid):
    """A lawn under everything and a paved path along the walking lane."""
    bpy.ops.mesh.primitive_plane_add(size=80, location=(STAGE_CENTER.x, STAGE_CENTER.y + 10, -0.012))
    lawn = bpy.context.active_object; lawn.name = lawn.data.name = f"lib_bg_{cid}_groundfill"
    lawn.data.materials.append(_flat_mat(f"{cid}_lawn", (0.20, 0.42, 0.13)))
    bpy.ops.mesh.primitive_plane_add(size=1, location=(STAGE_CENTER.x, STAGE_CENTER.y + 0.1, -0.004))
    path = bpy.context.active_object; path.name = path.data.name = f"lib_bg_{cid}_path"
    path.scale = (60, 2.6, 1)
    bpy.ops.object.transform_apply(scale=True)
    path.data.materials.append(_flat_mat(f"{cid}_path", (0.55, 0.52, 0.48), 0.8))
    return [lawn, path]


def ceiling_fill(cid):
    """A room keeps a roof: the dollhouse cut takes the real ceiling away (with the walls in
    front), so a plain ceiling goes back at its height, reaching out over the camera so no sky
    shows at the top of the picture. It casts no shadow: the sun and the window light still
    reach the room."""
    z = CEILING_Z[0]
    cols = CEILING_COLOR or [(0.86, 0.85, 0.82)]
    col = tuple(sum(c[k] for c in cols) / len(cols) for k in range(3))
    bpy.ops.mesh.primitive_plane_add(size=80, location=(STAGE_CENTER.x, STAGE_CENTER.y, z + 0.005))
    o = bpy.context.active_object; o.name = o.data.name = f"lib_bg_{cid}_ceiling"
    bpy.ops.object.mode_set(mode="EDIT"); bpy.ops.mesh.flip_normals(); bpy.ops.object.mode_set(mode="OBJECT")
    m = _flat_mat(f"{cid}_ceiling", col, 0.95)
    # nothing lights a ceiling from below in the render (no bounce light), so it glows softly
    # with its own colour, as a real ceiling lit by the room does
    b = m.node_tree.nodes["Principled BSDF"]
    for name in ("Emission Color", "Emission"):
        if name in b.inputs:
            b.inputs[name].default_value = (*col, 1)
            break
    if "Emission Strength" in b.inputs:
        lum = 0.2126 * col[0] + 0.7152 * col[1] + 0.0722 * col[2]
        b.inputs["Emission Strength"].default_value = min(0.55, 0.3 / max(lum, 0.05))   # white: no blow-out
    try:
        m.shadow_method = "NONE"
    except Exception:
        pass
    o.data.materials.append(m)
    for attr in ("visible_shadow",):
        try:
            setattr(o, attr, False)
        except Exception:
            pass
    o["ceiling"] = True
    REPORT["checks"]["ceiling_colour"] = [round(c, 2) for c in col]
    return o


def build_background(cid, meshes, out_dir, tmp):
    ac.MAX_TRIS = 300_000
    ac.REPORT = REPORT
    ac.rebuild_materials(meshes, tmp)
    ac.limit_triangles(meshes)
    unit_fix(meshes, "background")
    center, ang, scale = find_stage(meshes)
    if STAGE_OVERRIDE:
        # chosen by hand from a floor plan (rooms whose open floor the search cannot read)
        x, y, deg = STAGE_OVERRIDE
        center, ang, scale = Vector((x, y, center.z)), math.radians(deg), 1.0
        REPORT["checks"]["stage"]["chosen_by_hand"] = [x, y, deg]
    if scale > 1.25 and not _covered(center):
        # outdoors with too little open floor to stand on: buildings, dioramas, a row of
        # houses. Cutting them open would wreck them, so they stand behind the stage instead,
        # fronts to the camera, with a lawn and a pavement in front for the characters
        meshes = [m for m in meshes if m.name in bpy.data.objects]
        place_backdrop(meshes)
        REPORT["checks"]["layout"] = "backdrop"
        REPORT["warnings"] = [w for w in REPORT["warnings"] if "open floor" not in w]
        meshes += backdrop_ground(cid)
    else:
        place_background(meshes, center, ang, scale)
        meshes = dollhouse_cut(meshes)
        mat = floor_material(meshes)
        bpy.ops.mesh.primitive_plane_add(size=80, location=(STAGE_CENTER.x, STAGE_CENTER.y + 10, -0.012))
        ground = bpy.context.active_object; ground.name = ground.data.name = f"lib_bg_{cid}_groundfill"
        if mat is not None:
            ground.data.materials.append(mat)
            if FLOOR_UV and ground.data.uv_layers:
                for d in ground.data.uv_layers.active.data:
                    d.uv = FLOOR_UV[0]
        meshes.append(ground)
        if CEILING_Z:
            meshes.append(ceiling_fill(cid))
    lo, hi = bounds(meshes)
    REPORT["checks"].update({"size_m": [round(hi[i] - lo[i], 1) for i in range(3)],
                             "triangles": sum(ac.tris_of(o) for o in meshes), "objects": len(meshes)})
    for i, o in enumerate(meshes):
        o.name = f"lib_bg_{cid}_{i:03d}"
    check_sheet_background(cid, out_dir / f"{cid}_check.png")
    return meshes


# ---------------------------------------------------------------------------
def _setup_check(res):
    sc = bpy.context.scene
    ac.eevee(sc); sc.render.resolution_x, sc.render.resolution_y = res
    sc.eevee.taa_render_samples = 16; sc.view_settings.view_transform = "Standard"
    w = bpy.data.worlds.new("check"); sc.world = w; w.use_nodes = True
    w.node_tree.nodes["Background"].inputs[0].default_value = (0.6, 0.75, 0.95, 1)
    w.node_tree.nodes["Background"].inputs[1].default_value = 0.8
    sun = bpy.data.objects.new("check_sun", bpy.data.lights.new("check_sun", "SUN"))
    sun.data.energy = 3.0; sun.rotation_euler = (0.8, 0.2, -0.6); sc.collection.objects.link(sun)
    cam = bpy.data.objects.new("check_cam", bpy.data.cameras.new("check_cam")); sc.collection.objects.link(cam)
    sc.camera = cam
    return sc, cam, [sun]


def _shoot(sc, cam, name, loc, target, lens, out_dir, shots):
    cam.location = loc
    cam.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    cam.data.lens = lens
    p = out_dir / f"_{name}.png"
    sc.render.filepath = str(p); bpy.ops.render.render(write_still=True)
    shots.append(p)


def _stitch(shots, out_png):
    imgs = [bpy.data.images.load(str(p)) for p in shots]
    W = sum(i.size[0] for i in imgs); H = max(i.size[1] for i in imgs)
    sheet = bpy.data.images.new("sheet", W, H)
    px = [0.0] * (W * H * 4); x0 = 0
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


def _ref_figure():
    """A 1.2 m grey figure so the check sheet (and the vision model) can judge size."""
    m = bpy.data.materials.new("check_ref"); m.use_nodes = True
    m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.5, 0.5, 0.55, 1)
    bpy.ops.mesh.primitive_cylinder_add(radius=0.16, depth=0.9, location=(0, 0, 0.45))
    body = bpy.context.active_object
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.17, location=(0, 0, 1.05))
    head = bpy.context.active_object
    for o in (body, head):
        o.data.materials.append(m)
    return [body, head]


def check_sheet_prop(cid, obj, dims, out_png):
    sc, cam, extra = _setup_check((480, 480))
    ref = []
    size = max(dims)
    tgt = (0, 0, dims[2] * 0.45)
    shots = []
    for name, ang in (("front", -math.pi / 2), ("side", 0.0), ("three_q", -math.pi / 4)):
        d = size * 2.0
        _shoot(sc, cam, name, (tgt[0] + math.cos(ang) * d, tgt[1] + math.sin(ang) * d, tgt[2] + size * 0.35),
               tgt, 50, out_png.parent, shots)
    _stitch(shots, out_png)
    for o in ref + extra + [cam]:
        bpy.data.objects.remove(o, do_unlink=True)


def check_sheet_background(cid, out_png):
    sc, cam, extra = _setup_check((432, 768))
    ref = _ref_figure()
    for o in ref:
        o.location.x += STAGE_CENTER.x; o.location.y += STAGE_CENTER.y
    shots = []
    c = STAGE_CENTER
    # the engine's wide establishing view, a closer view, and a top view of the stage
    _shoot(sc, cam, "wide", (0, -11, 3.4), (c.x * 0.4, 0.3, 1.0), 28, out_png.parent, shots)
    _shoot(sc, cam, "medium", (c.x + 1.6, -4.4, 1.8), (c.x, c.y, 1.1), 28, out_png.parent, shots)
    roof = [o for o in bpy.context.scene.objects if o.get("ceiling")]
    for o in roof:
        o.hide_render = True                  # the top view looks down into the room
    _shoot(sc, cam, "top", (c.x, c.y - 0.01, 22), (c.x, c.y, 0), 24, out_png.parent, shots)
    for o in roof:
        o.hide_render = False
    _stitch(shots, out_png)
    for o in ref + extra + [cam]:
        bpy.data.objects.remove(o, do_unlink=True)


# ---------------------------------------------------------------------------
def save(cid, kind, objs, out_dir):
    for o in list(bpy.context.scene.objects):
        if o not in objs:
            bpy.data.objects.remove(o, do_unlink=True)
    coll = bpy.data.collections.new(f"lib_{kind}_{cid}")
    bpy.context.scene.collection.children.link(coll)
    for o in objs:
        for c in list(o.users_collection):
            c.objects.unlink(o)
        coll.objects.link(o)
    for img in bpy.data.images:
        if img.source == "FILE" and not img.packed_file:
            try:
                img.pack()
            except RuntimeError:
                pass
    bpy.ops.outliner.orphans_purge(do_recursive=True)
    out = out_dir / f"{cid}.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(out), compress=True)
    REPORT["checks"]["file_mb"] = round(out.stat().st_size / 1e6, 1)
    REPORT["checks"]["ok"] = True


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=["prop", "background"], required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--stage", default="", help="background only: x,y,turn_deg of the stage centre in the model")
    a = ap.parse_args(argv)
    global STAGE_OVERRIDE
    if a.stage:
        STAGE_OVERRIDE = tuple(float(v) for v in a.stage.split(","))
    cid = re.sub(r"[^a-z0-9_]", "_", a.id.lower()).strip("_")
    src = Path(a.source).resolve()
    folder = "Props" if a.kind == "prop" else "Backgrounds"
    out_dir = Path(a.out).resolve() if a.out else ROOT / "private_assets" / folder / cid
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="autoasset_"))
    REPORT.update({"id": cid, "kind": a.kind, "source": src.name})
    ac.REPORT = REPORT
    ac.load_source(src)
    meshes = scene_meshes(a.kind)
    if a.kind == "prop":
        meshes = ac.remove_logo_objects(meshes)
    if not meshes:
        raise SystemExit("no visible meshes in the model")
    apply_everything(meshes)
    objs = build_prop(cid, meshes, out_dir, tmp) if a.kind == "prop" else build_background(cid, meshes, out_dir, tmp)
    save(cid, a.kind, objs, out_dir)
    (out_dir / f"{cid}_report.json").write_text(json.dumps(REPORT, indent=2, default=str))
    print("AUTO_ASSET_REPORT " + json.dumps(REPORT, default=str))


if __name__ == "__main__":
    main()
