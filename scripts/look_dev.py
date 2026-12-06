"""Look development for the 3D cartoon renders (bpy side).

Goal: the soft, warm, grounded look of professional kids' 3D series, not a flat
"default Blender" or AI look. Everything here follows real-world light:

* ONE shadow-casting light (the sun). Fill comes from the sky and a weak bounce,
  so characters never get double shadows.
* Contact shadows and ambient occlusion so feet and props sit on the ground.
* Aerial perspective (distance haze), depth of field and motion blur like a real
  camera, then a gentle film grade (warm highlights, cool shadows, vignette).
* Organic surfaces: lumpy foliage, varied grass and path colour, scattered grass.

All functions are best-effort: a missing feature on another Blender version must
never stop rendering.
"""
from __future__ import annotations
import math, random

import bpy
import bmesh
from mathutils import Matrix

SUN_COLOR = (1.0, 0.93, 0.82)
SKY_ZENITH = (0.08, 0.27, 0.78)
SKY_HORIZON = (0.56, 0.73, 0.93)
HAZE = (0.74, 0.83, 0.93)
# Colour grade (compositor). Override per run with CARTOON_SATURATION / CARTOON_VIBRANCE / CARTOON_CONTRAST.
import os as _os
SATURATION = float(_os.environ.get("CARTOON_SATURATION", "1.15"))     # everything
VIBRANCE = float(_os.environ.get("CARTOON_VIBRANCE", "0.40"))         # extra, for dull colours only
CONTRAST = float(_os.environ.get("CARTOON_CONTRAST", "6"))
HAZE_AMOUNT = 0.32


def _set(obj, attr, value):
    if hasattr(obj, attr):
        try:
            setattr(obj, attr, value)
        except Exception:
            pass


def configure_render(scene, outdoor: bool = True):
    """Eevee quality settings and filmic colour management."""
    ee = getattr(scene, "eevee", None)
    if ee is not None:
        for attr, val in {
            "taa_render_samples": int(__import__("os").environ.get("CARTOON_SAMPLES", "16")), "taa_samples": 16,
            "use_gtao": True, "gtao_distance": 1.0, "gtao_factor": 1.15, "use_gtao_bent_normals": True,
            "use_soft_shadows": True, "shadow_cascade_size": "4096", "shadow_cube_size": "1024",
            "use_shadow_high_bitdepth": True,
            "use_bloom": True, "bloom_threshold": 1.4, "bloom_intensity": 0.025, "bloom_radius": 5.0,
            "use_ssr": False,
            "use_motion_blur": True, "motion_blur_shutter": 0.45, "motion_blur_position": "START",
            "bokeh_max_size": 40.0,
            # Eevee Next (Blender 4.2+) equivalents
            "use_shadows": True, "shadow_ray_count": 2, "shadow_step_count": 8,
            "use_raytracing": False, "fast_gi_distance": 1.0,
        }.items():
            _set(ee, attr, val)
    vs = scene.view_settings
    import os
    choice = os.environ.get("CARTOON_VIEW", "")
    try:
        if choice == "agx":
            vs.view_transform = "AgX"; vs.look = "AgX - Punchy"
        elif choice == "filmic":
            vs.view_transform = "Filmic"; vs.look = "Medium High Contrast"
        else:
            # Standard sRGB matches the bright, saturated look of TV kids' animation;
            # material values are tuned for it (AgX/Filmic grey out light blues and pinks).
            vs.view_transform = "Standard"; vs.look = "None"
    except Exception:
        vs.view_transform = "Standard"
    vs.exposure = 0.0 if outdoor else 0.25
    vs.gamma = 1.0
    scene.render.film_transparent = False


def build_world(scene, outdoor: bool = True):
    """Sky gradient world: lights the scene softly from above, warmer near the horizon."""
    world = bpy.data.worlds.new("Sky"); scene.world = world; world.use_nodes = True
    nt = world.node_tree; nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    coord = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    nt.links.new(coord.outputs["Generated"], sep.inputs[0])
    nt.links.new(sep.outputs["Z"], ramp.inputs["Fac"])
    # Generated coords in a world shader are the view direction: Z = 0 horizon, 1 zenith.
    cr = ramp.color_ramp
    cr.elements[0].position = 0.0; cr.elements[0].color = (*SKY_HORIZON, 1)
    cr.elements[1].position = 0.55; cr.elements[1].color = (*SKY_ZENITH, 1)
    mid = cr.elements.new(0.12); mid.color = (0.30, 0.52, 0.88, 1)
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = 1.0 if outdoor else 0.45
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    try:
        world.mist_settings.start = 9.0; world.mist_settings.depth = 45.0; world.mist_settings.falloff = "QUADRATIC"
    except Exception:
        pass
    return world


def build_lights(scene, outdoor: bool = True):
    """Sun (only shadow caster) + shadowless sky bounce and rim."""
    col = bpy.context.collection
    sun_d = bpy.data.lights.new("Sun", "SUN")
    sun_d.energy = 3.6 if outdoor else 2.2
    sun_d.color = SUN_COLOR
    sun_d.angle = math.radians(2.5)          # soft but defined shadow edge
    _set(sun_d, "use_contact_shadow", True); _set(sun_d, "contact_shadow_distance", 0.25)
    _set(sun_d, "contact_shadow_thickness", 0.05)
    _set(sun_d, "shadow_cascade_max_distance", 35.0); _set(sun_d, "shadow_cascade_count", 4)
    _set(sun_d, "shadow_buffer_bias", 0.02)
    sun = bpy.data.objects.new("Sun", sun_d)
    sun.rotation_euler = (math.radians(42), math.radians(8), math.radians(-38))   # warm afternoon, from camera-left
    col.objects.link(sun)
    # Ground bounce: warm-green light from below the horizon, no shadows.
    b_d = bpy.data.lights.new("Bounce", "SUN"); b_d.energy = 0.35; b_d.color = (0.85, 0.95, 0.70)
    b_d.use_shadow = False; _set(b_d, "specular_factor", 0.0)
    bounce = bpy.data.objects.new("Bounce", b_d); bounce.rotation_euler = (math.radians(180 - 30), 0, math.radians(150))
    col.objects.link(bounce)
    # Rim/back light for character separation (no shadow, so no second shadow on the ground).
    r_d = bpy.data.lights.new("Rim", "SUN"); r_d.energy = 1.6; r_d.color = (1.0, 0.97, 0.92)
    r_d.use_shadow = False; _set(r_d, "diffuse_factor", 0.6)
    rim = bpy.data.objects.new("Rim", r_d); rim.rotation_euler = (math.radians(-60), 0, math.radians(20))
    col.objects.link(rim)
    if not outdoor:
        # Interiors: window light as a large soft area light.
        a_d = bpy.data.lights.new("Window", "AREA"); a_d.energy = 600; a_d.size = 4; a_d.color = SUN_COLOR
        a = bpy.data.objects.new("Window", a_d); a.location = (1.5, 1.0, 4.0); col.objects.link(a)
        _set(a_d, "use_contact_shadow", True)
        sun_d.energy = 1.2
    return sun


# Light per kind of place: (exposure, sky strength, sun energy, window energy)
PLACE_LIGHT = {True: (0.0, 1.0, 3.6, 0.0), False: (0.25, 0.45, 1.2, 600.0)}
BLACK_EXPOSURE = -9.0


def key_place_lighting(scene, segments, frame_of, fade_s):
    """segments: [(start seconds, outdoor)]. Keys the light of each place (switching on the cut)
    and an exposure fade to black before each change and back after it."""
    world = scene.world
    bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None) if world and world.use_nodes else None
    sun = bpy.data.objects.get("Sun"); window = bpy.data.objects.get("Window")
    vs = scene.view_settings
    def put(frame, outdoor, exposure=None):
        exp, sky, sun_e, win_e = PLACE_LIGHT[outdoor]
        vs.exposure = exp if exposure is None else exposure
        scene.keyframe_insert('view_settings.exposure', frame=frame)
        if bg is not None:
            bg.inputs["Strength"].default_value = sky
            bg.inputs["Strength"].keyframe_insert("default_value", frame=frame)
        if sun is not None:
            sun.data.energy = sun_e; sun.data.keyframe_insert("energy", frame=frame)
        if window is not None:
            window.data.energy = win_e; window.data.keyframe_insert("energy", frame=frame)
    prev = None
    for t, outdoor in segments:
        f = frame_of(t)
        if prev is None:
            put(f, outdoor)
        else:
            fps = scene.render.fps
            n = max(2, int(round(fade_s * fps)))
            put(f - n, prev)                                      # full light...
            put(f - 1, prev, BLACK_EXPOSURE)                      # ...faded out on the old place
            put(f, outdoor, BLACK_EXPOSURE)                       # cut while black
            put(f + n, outdoor)                                   # fade in on the new place
        prev = outdoor
    # lights and sky switch exactly on the cut (constant keys); exposure eases in and out
    for idb in [world.node_tree if world else None, sun.data if sun else None, window.data if window else None]:
        ad = getattr(idb, "animation_data", None) if idb is not None else None
        for fc in _action_fcurves(ad.action if ad else None):
            for kp in fc.keyframe_points:
                kp.interpolation = "CONSTANT"


def _action_fcurves(action):
    """F-curves of an action in Blender 4 (action.fcurves) and Blender 5 (layers/strips/channelbags)."""
    if action is None:
        return
    fcurves = getattr(action, "fcurves", None)
    if fcurves is not None and not callable(fcurves):
        yield from fcurves
        return
    for layer in getattr(action, "layers", []) or []:
        for strip in getattr(layer, "strips", []) or []:
            for bag in getattr(strip, "channelbags", []) or []:
                yield from bag.fcurves


def build_compositor(scene):
    """Distance haze from the mist pass, a gentle film grade and a soft vignette."""
    try:
        scene.view_layers[0].use_pass_mist = True
    except Exception:
        pass
    if bpy.app.version >= (5, 0, 0):
        return False      # Blender 5 compositor API differs; the render still looks right without it
    scene.use_nodes = True
    nt = scene.node_tree; nt.nodes.clear()
    rl = nt.nodes.new("CompositorNodeRLayers")
    # aerial perspective: blend toward the sky colour with distance
    haze = nt.nodes.new("CompositorNodeMixRGB"); haze.blend_type = "MIX"
    haze.inputs[2].default_value = (*HAZE, 1)
    scale_mist = nt.nodes.new("CompositorNodeMath"); scale_mist.operation = "MULTIPLY"
    scale_mist.inputs[1].default_value = HAZE_AMOUNT     # light haze: far things still keep their colour
    nt.links.new(rl.outputs["Mist"], scale_mist.inputs[0])
    nt.links.new(scale_mist.outputs[0], haze.inputs[0])
    nt.links.new(rl.outputs["Image"], haze.inputs[1])
    # grade: cool shadows, warm highlights
    cb = nt.nodes.new("CompositorNodeColorBalance"); cb.correction_method = "LIFT_GAMMA_GAIN"
    cb.lift = (0.985, 1.0, 1.03); cb.gamma = (1.0, 1.0, 1.0); cb.gain = (1.04, 1.01, 0.96)
    nt.links.new(haze.outputs[0], cb.inputs["Image"])
    # punchy kids'-TV colour: more saturation and a touch of contrast
    bc = nt.nodes.new("CompositorNodeBrightContrast")
    bc.inputs["Bright"].default_value = 0.0; bc.inputs["Contrast"].default_value = CONTRAST
    nt.links.new(cb.outputs[0], bc.inputs["Image"])
    # vibrance: dull colours (pastels, pale skin, a washed-out sky) gain the most saturation,
    # colours that are already strong barely change, so skin never turns orange
    base = nt.nodes.new("CompositorNodeHueSat")
    base.inputs["Saturation"].default_value = SATURATION
    nt.links.new(bc.outputs[0], base.inputs["Image"])
    boost = nt.nodes.new("CompositorNodeHueSat")
    boost.inputs["Saturation"].default_value = SATURATION + VIBRANCE
    nt.links.new(bc.outputs[0], boost.inputs["Image"])
    sep = nt.nodes.new("CompositorNodeSeparateColor"); sep.mode = "HSV"
    nt.links.new(bc.outputs[0], sep.inputs["Image"])
    dull = nt.nodes.new("CompositorNodeMath"); dull.operation = "SUBTRACT"; dull.use_clamp = True
    dull.inputs[0].default_value = 1.0
    nt.links.new(sep.outputs[1], dull.inputs[1])
    hs = nt.nodes.new("CompositorNodeMixRGB"); hs.blend_type = "MIX"
    nt.links.new(dull.outputs[0], hs.inputs[0])
    nt.links.new(base.outputs[0], hs.inputs[1]); nt.links.new(boost.outputs[0], hs.inputs[2])
    # vignette: blurred ellipse mask, darkens the corners ~15%
    mask = nt.nodes.new("CompositorNodeEllipseMask")
    mask.width = 0.95; mask.height = 0.95
    blur = nt.nodes.new("CompositorNodeBlur"); blur.filter_type = "FAST_GAUSS"
    blur.use_relative = True; blur.factor_x = 30.0; blur.factor_y = 30.0   # percent of frame size
    nt.links.new(mask.outputs["Mask"], blur.inputs["Image"])
    vig = nt.nodes.new("CompositorNodeMath"); vig.operation = "MULTIPLY_ADD"
    vig.inputs[1].default_value = 0.15; vig.inputs[2].default_value = 0.85
    nt.links.new(blur.outputs[0], vig.inputs[0])
    mul = nt.nodes.new("CompositorNodeMixRGB"); mul.blend_type = "MULTIPLY"; mul.inputs[0].default_value = 1.0
    nt.links.new(hs.outputs[0], mul.inputs[1])
    nt.links.new(vig.outputs[0], mul.inputs[2])
    comp = nt.nodes.new("CompositorNodeComposite")
    nt.links.new(mul.outputs[0], comp.inputs["Image"])
    return True


# --------------------------------------------------------------------------
# Materials
# --------------------------------------------------------------------------
def _bsdf(m):
    return m.node_tree.nodes.get("Principled BSDF")


def _noise_mix(m, col_a, col_b, scale, detail=4.0, roughness=0.85, bump=0.0, coords="Object", contrast=(0.35, 0.7)):
    """Replace a material's base colour with noise-driven variation between two colours."""
    nt = m.node_tree; bsdf = _bsdf(m)
    if bsdf is None:
        return
    tc = nt.nodes.new("ShaderNodeTexCoord")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = scale; noise.inputs["Detail"].default_value = detail
    nt.links.new(tc.outputs[coords], noise.inputs["Vector"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = contrast[0]; ramp.color_ramp.elements[0].color = (*col_a, 1)
    ramp.color_ramp.elements[1].position = contrast[1]; ramp.color_ramp.elements[1].color = (*col_b, 1)
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = roughness
    if bump:
        b = nt.nodes.new("ShaderNodeBump"); b.inputs["Strength"].default_value = bump
        fine = nt.nodes.new("ShaderNodeTexNoise"); fine.inputs["Scale"].default_value = scale * 12
        nt.links.new(tc.outputs[coords], fine.inputs["Vector"])
        nt.links.new(fine.outputs["Fac"], b.inputs["Height"])
        nt.links.new(b.outputs["Normal"], bsdf.inputs["Normal"])
    for name in ("Specular IOR Level", "Specular"):
        if name in bsdf.inputs:
            bsdf.inputs[name].default_value = 0.25
            break


def _foliage_material(name, base):
    """Leaves: darker inside the canopy, sunlit yellow-green on top, varied per tree."""
    m = bpy.data.materials.new(name); m.use_nodes = True
    nt = m.node_tree; bsdf = _bsdf(m)
    dark = tuple(c * 0.45 for c in base)
    light = (min(1, base[0] * 1.15 + 0.03), min(1, base[1] * 1.12 + 0.02), base[2] * 0.8)
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Normal"], sep.inputs[0])
    noise = nt.nodes.new("ShaderNodeTexNoise"); noise.inputs["Scale"].default_value = 3.5
    tc = nt.nodes.new("ShaderNodeTexCoord"); nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])
    add = nt.nodes.new("ShaderNodeMath"); add.operation = "MULTIPLY_ADD"
    add.inputs[1].default_value = 0.35
    nt.links.new(sep.outputs["Z"], add.inputs[0]); nt.links.new(noise.outputs["Fac"], add.inputs[2])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.15; ramp.color_ramp.elements[0].color = (*dark, 1)
    ramp.color_ramp.elements[1].position = 0.75; ramp.color_ramp.elements[1].color = (*light, 1)
    mid = ramp.color_ramp.elements.new(0.45); mid.color = (*base, 1)
    nt.links.new(add.outputs[0], ramp.inputs["Fac"])
    info = nt.nodes.new("ShaderNodeObjectInfo")
    hue = nt.nodes.new("ShaderNodeHueSaturation")
    shift = nt.nodes.new("ShaderNodeMapRange")
    shift.inputs["To Min"].default_value = 0.47; shift.inputs["To Max"].default_value = 0.53
    nt.links.new(info.outputs["Random"], shift.inputs["Value"])
    nt.links.new(shift.outputs["Result"], hue.inputs["Hue"])
    nt.links.new(ramp.outputs["Color"], hue.inputs["Color"])
    nt.links.new(hue.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.8
    for name_ in ("Specular IOR Level", "Specular"):
        if name_ in bsdf.inputs:
            bsdf.inputs[name_].default_value = 0.15
            break
    return m


FOLIAGE_PREFIXES = ("Tree", "TreeTop", "FarTree", "FarTreeTop", "Bush", "SBush", "RoundTree", "Plant", "Pine")


def stylize_scene(outdoor: bool = True, seed: int = 7):
    """Upgrade the procedural set: organic foliage, varied ground and path, softer clouds."""
    rnd = random.Random(seed)
    tex = bpy.data.textures.new("FoliageLumps", "CLOUDS")
    tex.noise_scale = 0.32; tex.noise_depth = 2
    leaf_mats = [_foliage_material(f"leaves{i}", c) for i, c in
                 enumerate([(0.10, 0.34, 0.07), (0.14, 0.40, 0.08), (0.08, 0.30, 0.09)])]
    for o in list(bpy.data.objects):
        if o.type != "MESH":
            continue
        base = o.name.rstrip("0123456789_")
        if base in FOLIAGE_PREFIXES or o.name.startswith(("Tree", "FarTree", "Bush", "SBush", "RoundTree", "Pine")):
            if o.name.startswith(("Trunk", "FarTrunk", "PineTrunk", "RoundTrunk")):
                continue
            if not o.name.startswith("Pine"):
                sub = o.modifiers.new("smooth", "SUBSURF"); sub.levels = 1; sub.render_levels = 1
                d = o.modifiers.new("lumps", "DISPLACE"); d.texture = tex
                d.strength = 0.22 * max(o.scale) ** 0.5; d.mid_level = 0.5
                d.texture_coords = "GLOBAL"
            o.data.materials.clear(); o.data.materials.append(rnd.choice(leaf_mats))
            o.rotation_euler = (rnd.uniform(-0.15, 0.15), rnd.uniform(-0.15, 0.15), rnd.uniform(0, 6.28))
        elif o.name.startswith(("Trunk", "FarTrunk", "PineTrunk", "RoundTrunk")):
            # tapered trunks with a slight lean read as real wood, not pipes
            taper = o.modifiers.new("taper", "SIMPLE_DEFORM"); taper.deform_method = "TAPER"
            taper.factor = -0.45; taper.deform_axis = "Z"
            o.rotation_euler = (rnd.uniform(-0.05, 0.05), rnd.uniform(-0.05, 0.05), 0)
    for m in bpy.data.materials:
        n = m.name
        if n in ("grass",):
            _noise_mix(m, (0.13, 0.34, 0.06), (0.26, 0.48, 0.10), 0.22, roughness=0.92, bump=0.15)
        elif n in ("path",):
            _noise_mix(m, (0.55, 0.42, 0.27), (0.70, 0.56, 0.38), 1.6, roughness=0.95, bump=0.3)
        elif n == "sand":
            _noise_mix(m, (0.82, 0.70, 0.48), (0.95, 0.86, 0.64), 2.0, roughness=0.95, bump=0.25)
        elif n == "floor":
            _noise_mix(m, (0.48, 0.30, 0.16), (0.62, 0.42, 0.24), 4.0, roughness=0.6, bump=0.05)
        elif n == "trunk":
            _noise_mix(m, (0.22, 0.13, 0.07), (0.38, 0.24, 0.13), 6.0, roughness=0.9, bump=0.4)
        elif n in ("wall", "house", "school"):
            _noise_mix(m, tuple(c * 0.9 for c in _bsdf(m).inputs["Base Color"].default_value[:3]),
                       tuple(_bsdf(m).inputs["Base Color"].default_value[:3]), 3.0, roughness=0.85, bump=0.05)
        elif n == "cloud":
            b = _bsdf(m)
            b.inputs["Base Color"].default_value = (1, 1, 1, 1)
            for name_ in ("Emission Color", "Emission"):
                if name_ in b.inputs:
                    b.inputs[name_].default_value = (0.85, 0.9, 1.0, 1)
                    break
            if "Emission Strength" in b.inputs:
                b.inputs["Emission Strength"].default_value = 0.6
    # Clouds: no hard sun shadows on the ground from sky decorations
    for o in bpy.data.objects:
        if o.name.startswith("Cloud"):
            _set(o, "visible_shadow", False)
            if o.type == "MESH":
                sub = o.modifiers.new("smooth", "SUBSURF"); sub.levels = 1; sub.render_levels = 2
                d = o.modifiers.new("puff", "DISPLACE"); d.texture = tex; d.strength = 0.25
    # Primitive leftovers that read as toys/candy next to the new set dressing.
    for o in list(bpy.data.objects):
        if o.name.startswith(("Tuft", "Patch", "Flower", "SFlower")) and o.type == "MESH":
            bpy.data.objects.remove(o, do_unlink=True)
    if outdoor:
        scatter_grass(rnd)
        scatter_flowers(rnd)
        build_hills(rnd)


def scatter_grass(rnd, count=650):
    """Instanced grass clumps on the lawn (not on the path), denser near the action."""
    clump_mat = _foliage_material("grass_blades", (0.12, 0.32, 0.06))
    # one small clump mesh of leaning blades, instanced many times (cheap to render)
    bm = bmesh.new()
    for i in range(7):
        ang = i / 7 * 6.283
        r = rnd.uniform(0.01, 0.05)
        mat_rot = Matrix.Rotation(rnd.uniform(-0.45, 0.45), 4, "X") @ Matrix.Rotation(ang, 4, "Z")
        h = rnd.uniform(0.06, 0.13)
        ret = bmesh.ops.create_cone(bm, cap_ends=False, segments=4, radius1=0.016, radius2=0.0, depth=h)
        verts = ret["verts"]
        bmesh.ops.translate(bm, verts=verts, vec=(0, 0, h / 2))
        bmesh.ops.transform(bm, matrix=mat_rot, verts=verts)
        bmesh.ops.translate(bm, verts=verts, vec=(r * math.cos(ang), r * math.sin(ang), 0))
    me = bpy.data.meshes.new("GrassClump"); bm.to_mesh(me); bm.free()
    me.materials.append(clump_mat)
    for p in me.polygons:
        p.use_smooth = True
    placed = 0
    tries = 0
    while placed < count and tries < count * 4:
        tries += 1
        # Gaussian around the action area, clipped to the visible lawn
        x = rnd.gauss(-1.0, 4.5); y = rnd.gauss(0.5, 2.6)
        if not (-12 < x < 10 and -2.6 < y < 6):      # nothing right under the camera lens
            continue
        if -0.42 < y < 1.32 and -9.2 < x < 9.2:      # keep the path clear
            continue
        inst = bpy.data.objects.new(f"Grass{placed}", me)
        inst.location = (x, y, 0)
        s = rnd.uniform(0.6, 1.1)
        inst.scale = (s, s, s * rnd.uniform(0.8, 1.3))
        inst.rotation_euler = (0, 0, rnd.uniform(0, 6.283))
        bpy.context.collection.objects.link(inst)
        placed += 1
    return placed


def scatter_flowers(rnd, count=40):
    """Small daisy-like flowers in clusters at the lawn edges (petals, not balls)."""
    centre = bpy.data.materials.new("flower_centre"); centre.use_nodes = True
    _bsdf(centre).inputs["Base Color"].default_value = (1.0, 0.75, 0.1, 1)
    petals = []
    for i, col in enumerate([(1.0, 1.0, 0.97), (1.0, 0.55, 0.7), (0.75, 0.6, 1.0)]):
        m = bpy.data.materials.new(f"petal_{i}"); m.use_nodes = True
        _bsdf(m).inputs["Base Color"].default_value = (*col, 1); _bsdf(m).inputs["Roughness"].default_value = 0.6
        petals.append(m)
    meshes = []
    for m in petals:
        bm = bmesh.new()
        ret = bmesh.ops.create_uvsphere(bm, u_segments=6, v_segments=4, radius=0.02)
        bmesh.ops.scale(bm, vec=(1, 1, 0.5), verts=ret["verts"])
        bmesh.ops.translate(bm, vec=(0, 0, 0.09), verts=ret["verts"])
        for f in bm.faces:
            f.material_index = 1          # yellow centre
        for k in range(5):
            a = k / 5 * 6.283
            r = bmesh.ops.create_uvsphere(bm, u_segments=6, v_segments=4, radius=0.022)
            bmesh.ops.scale(bm, vec=(1.6, 0.8, 0.3), verts=r["verts"])
            bmesh.ops.rotate(bm, cent=(0, 0, 0), matrix=Matrix.Rotation(a, 3, "Z"), verts=r["verts"])
            bmesh.ops.translate(bm, vec=(0.03 * math.cos(a), 0.03 * math.sin(a), 0.088), verts=r["verts"])
        stem = bmesh.ops.create_cone(bm, cap_ends=False, segments=4, radius1=0.004, radius2=0.004, depth=0.09)
        bmesh.ops.translate(bm, vec=(0, 0, 0.045), verts=stem["verts"])
        me = bpy.data.meshes.new("Daisy"); bm.to_mesh(me); bm.free()
        me.materials.append(m); me.materials.append(centre)
        meshes.append(me)
    n = 0
    for c in range(count // 5):
        cx = rnd.uniform(-8, 7); cy = rnd.choice([rnd.uniform(-2.2, -0.7), rnd.uniform(1.6, 3.8)])
        me = rnd.choice(meshes)
        for k in range(5):
            o = bpy.data.objects.new(f"Daisy{n}", me); n += 1
            o.location = (cx + rnd.gauss(0, 0.25), cy + rnd.gauss(0, 0.2), 0)
            s = rnd.uniform(0.8, 1.3); o.scale = (s, s, s); o.rotation_euler = (0, 0, rnd.uniform(0, 6.28))
            bpy.context.collection.objects.link(o)
    return n


def build_hills(rnd):
    """Rolling hills far behind the set so the horizon is never a bare plane edge."""
    mat = _foliage_material("hills", (0.16, 0.38, 0.10))
    tex = bpy.data.textures.new("HillNoise", "CLOUDS"); tex.noise_scale = 3.0
    for i in range(9):
        ang = math.radians(25 + i * 16)
        r = rnd.uniform(26, 34)
        x = math.cos(ang) * r; y = math.sin(ang) * r * 0.9 + 4
        bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, location=(x, y, -rnd.uniform(5, 7)))
        h = bpy.context.active_object; h.name = f"Hill{i}"
        h.scale = (rnd.uniform(9, 14), rnd.uniform(6, 9), rnd.uniform(9, 12))
        d = h.modifiers.new("roll", "DISPLACE"); d.texture = tex; d.strength = 1.2
        for poly in h.data.polygons:
            poly.use_smooth = True
        h.data.materials.append(mat)
        _set(h, "visible_shadow", False)
    # a line of distant tree clumps on the hills
    leaves = _foliage_material("far_leaves", (0.13, 0.36, 0.12))
    for i in range(26):
        ang = math.radians(rnd.uniform(30, 150)); r = rnd.uniform(18, 24)
        x = math.cos(ang) * r; y = math.sin(ang) * r * 0.9 + 4
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=1, location=(x, y, rnd.uniform(0.6, 1.4)))
        t = bpy.context.active_object; t.name = f"FarClump{i}"
        s = rnd.uniform(1.0, 1.8); t.scale = (s, s, s * rnd.uniform(1.0, 1.4))
        for poly in t.data.polygons:
            poly.use_smooth = True
        t.data.materials.append(leaves)


def stylize_characters(chars: dict):
    """Soft skin, cloth-like roughness and a subtle sheen so characters read as solid forms."""
    for cid, ch in chars.items():
        for o in [ch["arm"], *ch["arm"].children_recursive]:
            if o.type != "MESH":
                continue
            for m in o.data.materials:
                b = _bsdf(m)
                if b is None or m.get("_styled"):
                    continue
                m["_styled"] = True
                n = m.name
                if n.endswith(("_top", "_bottom")):
                    b.inputs["Roughness"].default_value = 0.75
                    if "Sheen Weight" in b.inputs:
                        b.inputs["Sheen Weight"].default_value = 0.4
                elif n.endswith("_skin"):
                    b.inputs["Roughness"].default_value = 0.45
                elif n.endswith("_hair"):
                    b.inputs["Roughness"].default_value = 0.4
                    for name_ in ("Coat Weight", "Clearcoat"):
                        if name_ in b.inputs:
                            b.inputs[name_].default_value = 0.2
                            break
                elif n.endswith(("_white", "_black")) and "eye" not in n:
                    b.inputs["Roughness"].default_value = 0.15
