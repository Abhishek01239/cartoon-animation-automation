"""Blink and talk for models whose face is painted in the texture (one mesh, no face rig).

Most AI-generated characters come as a single mesh with the eyes and mouth painted into the
colour texture: nothing to move. This module
  1. looks at the front of the head straight on (rays from the front, colour read from the
     texture at each hit) and finds the painted eyes (two dark, enclosed, mirrored blobs
     grown out to the eye whites and lashes) and the mouth (the darkest / reddest line on
     the middle of the face under the eyes; a proportional guess if none stands out);
  2. adds eyelids and a mouth to the body's material, in the same Value-node controls the
     painted shader faces use (blink, mouth_open, mouth_wide ...), so the renderer's
     _bake_shader_face drives them with no extra code:
       - blink: a lid in the sampled skin colour sweeps down over each eye, with a dark
         lash line on its edge;
       - mouth_open / mouth_wide: a dark mouth with a tongue opens over the painted mouth;
         at 0 the painted mouth shows as it is.
The body is in the rig frame: facing +X, Z up, object transform = identity.
"""
from __future__ import annotations
import math, os

import numpy as np
try:
    import bpy
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
except ImportError:          # detect() is plain numpy
    bpy = None

GRID = 220


def _to_linear(c):
    c = np.asarray(c, dtype=float)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _base_image(mat):
    if not mat or not mat.use_nodes:
        return None
    for n in mat.node_tree.nodes:
        if n.type == "BSDF_PRINCIPLED":
            for l in n.inputs["Base Color"].links:
                if l.from_node.type == "TEX_IMAGE" and l.from_node.image:
                    return l.from_node.image, l.from_node
    return None


def _flat_color(m):
    if m and m.use_nodes:
        for n in m.node_tree.nodes:
            if n.type == "BSDF_PRINCIPLED":
                return [cc ** (1 / 2.2) for cc in n.inputs["Base Color"].default_value[:3]]
    return [0.8, 0.8, 0.8]


def _see_through(m):
    if m is None:
        return False
    if getattr(m, "blend_method", "OPAQUE") in ("BLEND", "HASHED"):
        return True
    n = m.name.lower()
    return any(k in n for k in ("cornea", "tearline", "tear_line", "occlusion", "glass", "lens"))


def sample_front(objs, z0, z1, rot=None):
    """Colour (sRGB 0..1) and depth of the front of the mesh(es) between heights z0..z1, seen
    from +X (after `rot`, a 3x3 matrix applied to world positions, if given).
    Returns (rgb[GRID,GRID,3] with NaN where nothing is hit, x[GRID,GRID], ys, zs)."""
    objs = objs if isinstance(objs, (list, tuple)) else [objs]
    verts, tris, info = [], [], []          # info per triangle: (mesh, loop_triangle)
    for o in objs:
        me = o.data
        me.calc_loop_triangles()
        mw = o.matrix_world
        base = len(verts)
        for v in me.vertices:
            w = mw @ v.co
            verts.append(rot @ w if rot is not None else w)
        imgs = {}
        for i, m in enumerate(me.materials):
            r = _base_image(m)
            if r and r[0].size[0] > 0:
                img = r[0]
                imgs[i] = np.array(img.pixels[:], dtype=np.float32).reshape(img.size[1], img.size[0], 4)
        uv = me.uv_layers.active.data if me.uv_layers.active else None
        clear = {i for i, m in enumerate(me.materials) if _see_through(m)}
        for t in me.loop_triangles:
            tris.append(tuple(base + k for k in t.vertices))
            info.append((me, t, imgs, uv, base, t.material_index in clear))
    bvh = BVHTree.FromPolygons(verts, tris)
    co = np.array(verts)
    band = co[(co[:, 2] >= z0) & (co[:, 2] <= z1)]
    if len(band) == 0:
        return np.full((GRID, GRID, 3), np.nan), np.full((GRID, GRID), np.nan), np.linspace(0, 1, GRID), np.linspace(z0, z1, GRID)
    y0, y1 = band[:, 1].min(), band[:, 1].max()
    xmax = band[:, 0].max() + 1.0
    ys = np.linspace(y0, y1, GRID); zs = np.linspace(z0, z1, GRID)
    rgb = np.full((GRID, GRID, 3), np.nan); depth = np.full((GRID, GRID), np.nan)
    for iz, z in enumerate(zs):
        for iy, y in enumerate(ys):
            o_ = Vector((xmax, y, z))
            for _ in range(6):                  # look through corneas, tear lines and other glassy layers
                hit, nrm, idx, dist = bvh.ray_cast(o_, Vector((-1, 0, 0)))
                if hit is None or not info[idx][5]:
                    break
                o_ = hit - Vector((1e-4, 0, 0))
            if hit is None:
                continue
            depth[iz, iy] = hit.x
            me, t, imgs, uv, base, _clear = info[idx]
            px = imgs.get(t.material_index)
            if px is None or uv is None:
                rgb[iz, iy] = _flat_color(me.materials[t.material_index] if me.materials else None)
                continue
            a, b, c = (verts[base + k] for k in t.vertices)
            # barycentric weights of the hit point
            v0, v1, v2 = b - a, c - a, hit - a
            d00, d01, d11 = v0.dot(v0), v0.dot(v1), v1.dot(v1)
            d20, d21 = v2.dot(v0), v2.dot(v1)
            den = d00 * d11 - d01 * d01 or 1e-12
            wb = (d11 * d20 - d01 * d21) / den; wc = (d00 * d21 - d01 * d20) / den; wa = 1 - wb - wc
            l0, l1, l2 = t.loops
            u = uv[l0].uv * wa + uv[l1].uv * wb + uv[l2].uv * wc
            h, w_ = px.shape[:2]
            ix = int((u.x % 1.0) * (w_ - 1)); iy_ = int((u.y % 1.0) * (h - 1))
            rgb[iz, iy] = px[iy_, ix, :3]
    return rgb, depth, ys, zs


def facing_from_face(objs, zmax, h):
    """Which way a model looks, from its painted eyes: the horizontal unit direction (x, y) whose
    view of the top of the model shows a face, or None. Used to turn a model to face the camera."""
    from mathutils import Matrix
    found = []
    for k in range(4):
        ang = k * math.pi / 2                       # direction (cos, sin) mapped onto +X
        rot = Matrix.Rotation(-ang, 3, "Z")
        info = None
        for band in (0.42, 0.24):                   # chibi heads are big, others small
            info = detect(*sample_front(objs, zmax - band * h, zmax, rot))
            if info:
                break
        if info:
            found.append((min(info["eyes"][0]["ry"], info["eyes"][1]["ry"]) / info["eye_sep"], ang))
    if len(found) != 1:          # none, or the same "face" from several sides: don't trust it
        return None
    return (math.cos(found[0][1]), math.sin(found[0][1]))


def _components(mask):
    """4-connected components of a boolean grid -> list of index arrays (iz, iy)."""
    lab = np.zeros(mask.shape, int); comps = []
    H, W = mask.shape
    for sz in range(H):
        for sy in range(W):
            if not mask[sz, sy] or lab[sz, sy]:
                continue
            n = len(comps) + 1; stack = [(sz, sy)]; lab[sz, sy] = n; pts = []
            while stack:
                z, y = stack.pop(); pts.append((z, y))
                for dz, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    a, b = z + dz, y + dy
                    if 0 <= a < H and 0 <= b < W and mask[a, b] and not lab[a, b]:
                        lab[a, b] = n; stack.append((a, b))
            comps.append(np.array(pts))
    return comps, lab


def find_painted_face(objs, head_z, top_z):
    """Locate painted eyes and mouth on the front of the head (between head_z and top_z)."""
    grid = sample_front(objs, head_z, top_z)
    if os.environ.get("PAINTED_FACE_DUMP"):          # debugging: keep what was seen
        np.savez(os.environ["PAINTED_FACE_DUMP"], rgb=grid[0], depth=grid[1], ys=grid[2], zs=grid[3])
    return detect(*grid)


def detect(rgb, depth, ys, zs):
    """find_painted_face on an already sampled front view (no bpy: testable)."""
    hit = ~np.isnan(depth)
    if hit.sum() < 200:
        return None
    dy = ys[1] - ys[0]; dz = zs[1] - zs[0]
    # the face: hits within a few cm of the most forward part of the head (no hair at the sides)
    front = np.nanmax(depth)
    head_w = ys[-1] - ys[0]
    near = hit & (depth > front - 0.28 * head_w)
    lum = np.where(hit, rgb @ np.array([0.3, 0.59, 0.11]), np.nan)
    # skin: the most common bright, warm colour in the middle of the face
    zr = (zs - zs[0]) / (zs[-1] - zs[0])               # the lower middle of the head: cheeks and chin
    mid = near & (np.abs(ys[None, :]) < 0.2 * head_w) & ((zr > 0.12) & (zr < 0.5))[:, None]
    cand = rgb[mid]
    cand = cand[(cand.sum(1) > 0.9) & (cand[:, 0] >= cand[:, 2])]
    if len(cand) < 50:
        return None
    q = np.round(cand * 12) / 12
    vals, cnt = np.unique(q, axis=0, return_counts=True)
    skin_q = vals[cnt.argmax()]
    skin = cand[np.linalg.norm(cand - skin_q, axis=1) < 0.12].mean(0)
    skin_l = float(skin @ np.array([0.3, 0.59, 0.11]))
    dist = np.where(hit, np.linalg.norm(rgb - skin, axis=2), np.nan)
    # eyes: dark blobs enclosed by face (not touching the edge of the face or the grid)
    dark = near & (lum < 0.45 * skin_l)
    comps, lab = _components(dark)
    blobs = []
    for pts in comps:
        n = len(pts)
        if n < 12:
            continue
        zc, yc = pts[:, 0].mean(), pts[:, 1].mean()
        h = np.ptp(pts[:, 0]) + 1; w = np.ptp(pts[:, 1]) + 1
        if w * dy > 0.3 * head_w or h * dz > 0.3 * head_w or n < 0.4 * w * h * 0.6:
            continue
        # enclosed: a ring around it is face (near) everywhere
        z0, z1 = max(0, pts[:, 0].min() - 3), min(GRID - 1, pts[:, 0].max() + 3)
        y0, y1 = max(0, pts[:, 1].min() - 3), min(GRID - 1, pts[:, 1].max() + 3)
        if z0 == 0 or y0 == 0 or z1 == GRID - 1 or y1 == GRID - 1 or near[z0:z1 + 1, y0:y1 + 1].mean() < 0.85:
            continue
        # eyes are roundish dark irises with eye white beside them; lash lines are long and thin
        sat_ = np.where(hit, np.nan_to_num(rgb).max(2) - np.nan_to_num(rgb).min(2), 1.0)
        ring = np.zeros_like(near); ring[z0:z1 + 1, max(0, y0 - w // 2):min(GRID, y1 + w // 2) + 1] = True
        whites = (near & ring & (lum > 1.05 * skin_l) & (sat_ < 0.2)).sum() / max(1, n)
        aspect = abs(math.log(max(w * dy, 1e-6) / max(h * dz, 1e-6)))
        blobs.append((n, ys[int(round(yc))], zs[int(round(zc))], pts, aspect, min(1.0, whites)))
    best = None
    for i in range(len(blobs)):
        for j in range(i + 1, len(blobs)):
            a, b = blobs[i], blobs[j]
            if a[1] * b[1] >= 0:
                continue
            sym = abs(a[1] + b[1]) / head_w + abs(a[2] - b[2]) / head_w + abs(a[0] - b[0]) / max(a[0], b[0])
            sep = abs(a[1] - b[1]) / head_w
            if sep < 0.15 or sep > 0.75 or sym > 0.6:
                continue
            score = (sym - 0.002 * (a[0] + b[0]) + 0.25 * (a[4] + b[4]) - 0.4 * (a[5] + b[5]))
            if best is None or score < best[0]:
                best = (score, a, b)
    if best is None:
        return None
    eyes = []
    for _, ey, ez, pts, *_rest in best[1:]:
        # grow out to the eye whites, but only within a box a little larger than the dark blob
        # (growing by "not skin" leaks into brows and hair)
        sat = np.where(hit, np.nan_to_num(rgb).max(2) - np.nan_to_num(rgb).min(2), 1.0)
        white = near & (lum > skin_l) & (sat < 0.18)
        # a thin dark blob is a lash line: the eye (whites) is under it, about 0.6 x as tall as wide
        bh, bw = np.ptp(pts[:, 0]) + 1, np.ptp(pts[:, 1]) + 1
        hy_ = bw * 0.7 + 2                           # the eye white is wider than the iris
        down = max(bh * 0.3 + 2, 0.65 * bw - bh)
        zz, yy = np.mgrid[0:GRID, 0:GRID]
        box = ((zz >= pts[:, 0].min() - down) & (zz <= pts[:, 0].max() + down) &
               (yy >= pts[:, 1].min() - hy_) & (yy <= pts[:, 1].max() + hy_))
        region = np.vstack([np.argwhere(white & box), pts])
        z_lo, z_hi = zs[region[:, 0].min()], zs[region[:, 0].max()]
        y_lo, y_hi = ys[region[:, 1].min()], ys[region[:, 1].max()]
        x = float(np.nanmedian(depth[region[:, 0], region[:, 1]]))
        eyes.append({"y": float((y_lo + y_hi) / 2), "z": float((z_lo + z_hi) / 2),
                     "ry": float((y_hi - y_lo) / 2 + dy), "rz": float((z_hi - z_lo) / 2 + dz), "x": x})
    eyes.sort(key=lambda e: e["y"])
    sep = eyes[1]["y"] - eyes[0]["y"]
    ez = (eyes[0]["z"] + eyes[1]["z"]) / 2
    erz = max(e["rz"] for e in eyes)
    # mouth: under the eyes in the middle of the face, the row band that differs most from skin
    lo_z, hi_z = ez - 1.1 * sep, ez - erz - 0.05 * sep
    rows = [k for k in range(GRID) if lo_z <= zs[k] <= hi_z]
    cols = np.abs(ys) < 0.3 * sep
    mouth = None
    if rows:
        redness = np.where(hit, rgb[..., 0] - 0.5 * (rgb[..., 1] + rgb[..., 2]), np.nan)
        skin_red = skin[0] - 0.5 * (skin[1] + skin[2])
        score = np.where(near, (skin_l - lum) + 0.6 * (redness - skin_red), np.nan)
        below = max(2, int(round(0.08 * sep / dz)))
        def skin_below(k):           # a mouth has chin skin under it (the neck and collar don't)
            kb = k - below
            return kb >= 0 and np.nanmean(dist[kb, cols]) < 0.16
        prof = [np.nanmean(score[k, cols]) if np.any(near[k, cols]) and skin_below(k) else -1 for k in rows]
        k = rows[int(np.nanargmax(prof))]
        if np.nanmax(prof) > 0.04:
            line = near[k] & (score[k] > 0.5 * np.nanmax(prof)) & (np.abs(ys) < 0.6 * sep)
            if line.sum() >= 3:
                yl = ys[line]
                mouth = {"y": float((yl.min() + yl.max()) / 2), "z": float(zs[k]),
                         "hw": float(max(0.18 * sep, (yl.max() - yl.min()) / 2)), "found": True}
    if mouth is None or abs(mouth["y"]) > 0.15 * sep:
        mouth = {"y": 0.0, "z": float(ez - 0.95 * sep), "hw": 0.28 * sep, "found": False}
    mouth["hw"] = min(mouth["hw"], 0.3 * sep)
    ky = int(np.argmin(np.abs(ys - mouth["y"]))); kz = int(np.argmin(np.abs(zs - mouth["z"])))
    mouth["x"] = float(depth[kz, ky]) if hit[kz, ky] else eyes[0]["x"]
    return {"eyes": eyes, "mouth": mouth, "skin": [float(c) for c in _to_linear(skin)],
            "eye_sep": float(sep), "front_x": float(front), "head_w": float(head_w)}


def _store_rest(ob):
    """Rest positions as a mesh attribute: Object texture coordinates follow the armature, so a
    face drawn with them would slide off when the head turns."""
    me = ob.data
    a = me.attributes.get("face_rest") or me.attributes.new("face_rest", "FLOAT_VECTOR", "POINT")
    a.data.foreach_set("vector", [c for v in me.vertices for c in v.co])


def _rest_xyz(nt):
    at = nt.nodes.new("ShaderNodeAttribute"); at.attribute_type = "GEOMETRY"; at.attribute_name = "face_rest"
    sep = nt.nodes.new("ShaderNodeSeparateXYZ"); nt.links.new(at.outputs["Vector"], sep.inputs[0])
    return sep.outputs["X"], sep.outputs["Y"], sep.outputs["Z"]


def add_painted_face(body, info):
    """Eyelids and an opening mouth over the painted face, in the body's own material(s).
    Controls are Value nodes named like the shader face's (blink, mouth_open, mouth_wide...)."""
    names = []
    _store_rest(body)
    # only the materials painted on the face (a model can have dozens: shoes, jacket, teeth...)
    sep0 = info["eye_sep"]; e_ = info["eyes"]; m_ = info["mouth"]
    y0, y1 = min(e["y"] - 1.4 * e["ry"] for e in e_), max(e["y"] + 1.4 * e["ry"] for e in e_)
    z0 = min(m_["z"] - 0.35 * sep0, min(e["z"] - 1.4 * e["rz"] for e in e_))
    z1 = max(e["z"] + 1.4 * e["rz"] for e in e_)
    x0 = info["front_x"] - 0.6 * sep0
    used = set()
    for poly in body.data.polygons:
        c = poly.center
        if y0 < c.y < y1 and z0 < c.z < z1 and c.x > x0 and poly.normal.x > 0.2:
            used.add(poly.material_index)
    for mi, mat in enumerate(body.data.materials):
        if mi not in used:
            continue
        r = _base_image(mat)
        if not r:
            continue
        nt = mat.node_tree; img_node = r[1]
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        src = bsdf.inputs["Base Color"].links[0].from_socket
        ctrl = {}
        for name, default in (("blink", 0.0), ("look_y", 0.0), ("look_z", 0.0), ("eye_size", 1.0),
                              ("mouth_open", 0.0), ("mouth_wide", 1.0), ("brow", 0.0)):
            v = nt.nodes.new("ShaderNodeValue"); v.name = v.label = name
            v.outputs[0].default_value = default; ctrl[name] = v.outputs[0]
        X, Y, Z = _rest_xyz(nt)

        def math_(op, a, b=None, clamp=False):
            n = nt.nodes.new("ShaderNodeMath"); n.operation = op; n.use_clamp = clamp
            for i, s in enumerate((a, b)):
                if s is None:
                    continue
                if isinstance(s, (int, float)):
                    n.inputs[i].default_value = float(s)
                else:
                    nt.links.new(s, n.inputs[i])
            return n.outputs[0]

        def smooth(x, e0, e1):          # 0 below e0, 1 above e1
            n = nt.nodes.new("ShaderNodeMapRange"); n.interpolation_type = "SMOOTHSTEP"
            nt.links.new(x, n.inputs["Value"])
            n.inputs["From Min"].default_value = e0; n.inputs["From Max"].default_value = e1
            return n.outputs["Result"]

        def mix(col, fac, rgb):
            n = nt.nodes.new("ShaderNodeMixRGB"); n.blend_type = "MIX"
            nt.links.new(fac, n.inputs["Fac"]); nt.links.new(col, n.inputs["Color1"])
            n.inputs["Color2"].default_value = (*rgb, 1)
            return n.outputs["Color"]

        col = src
        skin = tuple(info["skin"])
        lid_col = tuple(c * 0.97 for c in skin)
        sep_ = info["eye_sep"]
        lids = []
        for e in info["eyes"]:
            ry, rz = e["ry"] * 1.22, e["rz"] * 1.28        # cover the painted lashes and outline too
            # only the front surface near the eye
            front = smooth(X, e["x"] - 0.12 * sep_, e["x"] - 0.06 * sep_)
            dy_ = math_("DIVIDE", math_("SUBTRACT", Y, e["y"]), ry)
            dz_ = math_("DIVIDE", math_("SUBTRACT", Z, e["z"]), rz)
            dy2 = math_("MULTIPLY", dy_, dy_)
            d = math_("ADD", dy2, math_("MULTIPLY", dz_, dz_))
            inside = math_("SUBTRACT", 1.0, smooth(d, 0.72, 1.0))
            # upper lid edge: from the top of the eye (blink 0) down to a little under the middle
            # (blink 1), curving into a sleepy smile-shaped arc as it closes
            edge = math_("SUBTRACT", e["z"] + rz, math_("MULTIPLY", ctrl["blink"], 1.3 * rz))
            edge = math_("ADD", edge, math_("MULTIPLY", math_("MULTIPLY", dy2, ctrl["blink"]), 0.32 * rz))
            above = smooth(math_("SUBTRACT", Z, edge), -0.01 * rz, 0.01 * rz)
            lower = math_("MULTIPLY", math_("SUBTRACT", 1.0, above), smooth(ctrl["blink"], 0.82, 0.97))
            lid = math_("MULTIPLY", math_("MULTIPLY", inside, math_("ADD", above, lower)), front)
            lid = math_("MULTIPLY", lid, smooth(ctrl["blink"], 0.02, 0.08))
            col = mix(col, lid, lid_col)
            lids.append(lid)
            # lash line along the lid edge, ending short of the eye corners
            near_edge = math_("SUBTRACT", 1.0, smooth(math_("ABSOLUTE", math_("SUBTRACT", Z, edge)), 0.035 * rz, 0.08 * rz))
            span = math_("SUBTRACT", 1.0, smooth(d, 0.45, 0.75))
            lash = math_("MULTIPLY", math_("MULTIPLY", near_edge, span), front)
            lash = math_("MULTIPLY", lash, smooth(ctrl["blink"], 0.05, 0.25))
            col = mix(col, lash, (0.03, 0.015, 0.01))
        m = info["mouth"]
        hh = 0.20 * sep_                                   # full open height
        hw = math_("MULTIPLY", ctrl["mouth_wide"], m["hw"])
        front = smooth(X, m["x"] - 0.12 * sep_, m["x"] - 0.06 * sep_)
        u = math_("DIVIDE", math_("SUBTRACT", Y, m["y"]), hw)
        h = math_("MULTIPLY", ctrl["mouth_open"], hh)
        # the mouth hangs from the painted line: top edge at the line, opens downwards
        cz = math_("SUBTRACT", m["z"] + 0.12 * hh, math_("MULTIPLY", h, 0.5))
        v = math_("DIVIDE", math_("SUBTRACT", Z, cz), math_("ADD", math_("MULTIPLY", h, 0.5), 1e-5))
        d = math_("ADD", math_("MULTIPLY", u, u), math_("MULTIPLY", v, v))
        inside = math_("SUBTRACT", 1.0, smooth(d, 0.9, 1.0))
        on = smooth(ctrl["mouth_open"], 0.03, 0.12)
        mouth = math_("MULTIPLY", math_("MULTIPLY", inside, front), on)
        col = mix(col, mouth, (0.13, 0.015, 0.02))
        # tongue: lower part of the opening
        low = math_("SUBTRACT", 1.0, smooth(v, -0.55, -0.25))
        col = mix(col, math_("MULTIPLY", math_("MULTIPLY", inside, low), math_("MULTIPLY", front, on)), (0.80, 0.28, 0.30))
        # thin dark lip line around the opening
        ring = math_("MULTIPLY", smooth(d, 0.8, 0.92), inside)
        col = mix(col, math_("MULTIPLY", math_("MULTIPLY", ring, front), on), (0.30, 0.07, 0.06))
        nt.links.new(col, bsdf.inputs["Base Color"])
        # the sculpted eyeball under a lid stays glossy; a matte lid hides its rim highlight
        mask = math_("MAXIMUM", lids[0], lids[1]) if len(lids) > 1 else lids[0]
        for sock_name, closed in (("Roughness", 0.9), ("Specular", 0.05), ("Specular IOR Level", 0.05)):
            sock = bsdf.inputs.get(sock_name)
            if sock is None:
                continue
            mr = nt.nodes.new("ShaderNodeMapRange"); mr.clamp = True
            nt.links.new(mask, mr.inputs["Value"])
            if sock.links:
                nt.links.new(sock.links[0].from_socket, mr.inputs["To Min"])
            else:
                mr.inputs["To Min"].default_value = sock.default_value
            mr.inputs["To Max"].default_value = closed
            nt.links.new(mr.outputs["Result"], sock)
        names.append(mat.name)
    return names


def add_lid_shells(body, info):
    """Real eyelids: a thin skin shell copied from the face around each eye, smoothed (so the
    sculpted groove round a painted eyeball disappears under it) and pushed a hair forward.
    It keeps the body's weights and armature modifier, so it moves with the head. Its material
    is transparent above the moving lid edge, so it is only seen while blinking."""
    import bmesh
    sep_ = info["eye_sep"]
    ob = body.copy(); ob.data = body.data.copy()
    ob.name = body.name.replace("_body", "") + "_lids"; ob.data.name = ob.name
    for c in body.users_collection:
        c.objects.link(ob)
    bm = bmesh.new(); bm.from_mesh(ob.data)
    keep = set()
    for f in bm.faces:
        c = f.calc_center_median()
        if f.normal.x < 0.15:
            continue
        for e in info["eyes"]:
            if c.x > e["x"] - 0.15 * sep_ and ((c.y - e["y"]) / (e["ry"] * 1.3)) ** 2 + ((c.z - e["z"]) / (e["rz"] * 1.38)) ** 2 < 1:
                keep.add(f.index)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.index not in keep], context="FACES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    if not bm.faces:
        bm.free(); bpy.data.objects.remove(ob); return None
    orig = {v.index: v.co.copy() for v in bm.verts}
    inner = [v for v in bm.verts if not v.is_boundary]
    for _ in range(40):                       # membrane over the groove; the rim stays put
        new = {}
        for v in inner:
            nb = [e.other_vert(v).co for e in v.link_edges]
            new[v] = sum(nb, Vector()) / len(nb)
        for v, co in new.items():
            v.co = co
    for v in bm.verts:                         # never sink into the face: in front of it, a hair out
        o = orig[v.index]
        v.co.x = max(v.co.x, o.x) + (0.006 * sep_ if not v.is_boundary else 0.0)
    bm.to_mesh(ob.data); bm.free()
    _store_rest(ob)
    ob.data.materials.clear()
    mat = bpy.data.materials.new(ob.name); mat.use_nodes = True
    # alpha BLEND (clip leaves black holes in Eevee's depth passes), no shadows of its own
    mat.blend_method = "BLEND"; mat.shadow_method = "NONE"
    mat.use_backface_culling = True; mat.show_transparent_back = False
    ob.data.materials.append(mat)
    for p in ob.data.polygons:
        p.material_index = 0
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    v = nt.nodes.new("ShaderNodeValue"); v.name = v.label = "blink"; blink = v.outputs[0]
    _, Y, Z = _rest_xyz(nt)

    def m_(op, a, b=None):
        n = nt.nodes.new("ShaderNodeMath"); n.operation = op
        for i, s in enumerate((a, b)):
            if s is None:
                continue
            if isinstance(s, (int, float)):
                n.inputs[i].default_value = float(s)
            else:
                nt.links.new(s, n.inputs[i])
        return n.outputs[0]

    def sm(x, e0, e1):
        n = nt.nodes.new("ShaderNodeMapRange"); n.interpolation_type = "SMOOTHSTEP"
        nt.links.new(x, n.inputs["Value"])
        n.inputs["From Min"].default_value = e0; n.inputs["From Max"].default_value = e1
        return n.outputs["Result"]

    alpha = lash_all = None
    for e in info["eyes"]:
        ry, rz = e["ry"] * 1.22, e["rz"] * 1.28
        dy_ = m_("DIVIDE", m_("SUBTRACT", Y, e["y"]), ry)
        dy2 = m_("MULTIPLY", dy_, dy_)
        dz_ = m_("DIVIDE", m_("SUBTRACT", Z, e["z"]), rz)
        d = m_("ADD", dy2, m_("MULTIPLY", dz_, dz_))
        edge = m_("SUBTRACT", e["z"] + rz * 1.08, m_("MULTIPLY", blink, 1.38 * rz))
        edge = m_("ADD", edge, m_("MULTIPLY", m_("MULTIPLY", dy2, blink), 0.32 * rz))
        above = m_("GREATER_THAN", Z, edge)
        lower = m_("MULTIPLY", m_("SUBTRACT", 1.0, above), m_("GREATER_THAN", blink, 0.9))
        a = m_("MULTIPLY", m_("ADD", above, lower), m_("GREATER_THAN", blink, 0.03))
        a = m_("MULTIPLY", a, m_("LESS_THAN", d, 1.0))
        near_edge = m_("SUBTRACT", 1.0, sm(m_("ABSOLUTE", m_("SUBTRACT", Z, edge)), 0.035 * rz, 0.08 * rz))
        lash = m_("MULTIPLY", m_("MULTIPLY", near_edge, m_("SUBTRACT", 1.0, sm(d, 0.45, 0.75))), sm(blink, 0.05, 0.25))
        alpha = a if alpha is None else m_("MAXIMUM", alpha, a)
        lash_all = lash if lash_all is None else m_("MAXIMUM", lash_all, lash)
    mix = nt.nodes.new("ShaderNodeMixRGB")
    mix.inputs["Color1"].default_value = (*(c * 0.97 for c in info["skin"]), 1)
    mix.inputs["Color2"].default_value = (0.03, 0.015, 0.01, 1)
    nt.links.new(lash_all, mix.inputs["Fac"]); nt.links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(m_("MAXIMUM", alpha, m_("GREATER_THAN", lash_all, 0.5)), bsdf.inputs["Alpha"])
    bsdf.inputs["Roughness"].default_value = 0.75
    if "Specular" in bsdf.inputs:
        bsdf.inputs["Specular"].default_value = 0.2
    return ob
