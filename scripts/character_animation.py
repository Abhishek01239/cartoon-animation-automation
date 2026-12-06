"""3D character motion, facial animation, lip-sync and path following (bpy-side).

Replaces the 2D sprite-plane animation helpers. Characters are rigged 3D
armatures; motion is procedural (walk cycles matched to travel distance,
gestures, bends) with expressions and mouth movement driven by dialogue timing.
"""
from __future__ import annotations
import math

FPS = 30
MOTION_V2 = False  # set from plan.motion_version by blender_engine

def _smoothstep(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)

def F(seconds: float) -> int:
    return max(1, int(round(seconds * FPS)) + 1)

def key_bone(arm, bone: str, seconds: float, rot=(0.0, 0.0, 0.0)):
    pb = arm.pose.bones[bone]
    pb.rotation_mode = "XYZ"
    pb.rotation_euler = rot
    pb.keyframe_insert("rotation_euler", frame=F(seconds))

def key_obj(obj, seconds: float, loc=None, rot=None, scale=None):
    if loc is not None:
        obj.location = loc; obj.keyframe_insert("location", frame=F(seconds))
    if rot is not None:
        obj.rotation_euler = rot; obj.keyframe_insert("rotation_euler", frame=F(seconds))
    if scale is not None:
        obj.scale = scale; obj.keyframe_insert("scale", frame=F(seconds))

def interpolate_path(waypoints, start_s, end_s):
    if len(waypoints) < 2:
        yield (start_s, waypoints[0][0], waypoints[0][1], 0.0); return
    segments = []; total = 0.0
    for a, b in zip(waypoints, waypoints[1:]):
        d = math.dist(a, b); segments.append((a, b, d)); total += d
    duration = max(0.01, end_s - start_s)
    steps = max(2, int(duration * 10))
    for i in range(steps + 1):
        t = start_s + duration * i / steps
        dist = total * (_smoothstep(i / steps) if MOTION_V2 else i / steps)
        acc = 0.0; x, y = waypoints[-1]
        for a, b, d in segments:
            if acc + d >= dist:
                f = 0.0 if d == 0 else (dist - acc) / d
                x = a[0] + (b[0] - a[0]) * f; y = a[1] + (b[1] - a[1]) * f
                break
            acc += d
        yield (t, x, y, dist)

def move_along(arm, waypoints, start_s, end_s, bob=True):
    distance = sum(math.dist(a, b) for a, b in zip(waypoints, waypoints[1:]))
    for t, x, y, travelled in interpolate_path(waypoints, start_s, end_s):
        phase = 2 * math.pi * travelled / (2 * 0.62)
        z = abs(math.sin(phase)) * 0.035 if bob else 0.0
        key_obj(arm, t, loc=(x, y, z))
    return distance

def walk_cycle(arm, start_s, end_s, distance, stride=0.62):
    duration = max(0.01, end_s - start_s)
    steps = max(2, int(duration * 10))
    for i in range(steps + 1):
        t = start_s + duration * i / steps
        travelled = distance * (_smoothstep(i / steps) if MOTION_V2 else i / steps)
        phase = 2 * math.pi * travelled / (2 * stride)
        swing = 0.52 * math.sin(phase)
        key_bone(arm, "thigh.L", t, (0, 0, swing))
        key_bone(arm, "thigh.R", t, (0, 0, -swing))
        key_bone(arm, "shin.L", t, (0, 0, -max(0.0, math.sin(phase - 0.7)) * 0.75))
        key_bone(arm, "shin.R", t, (0, 0, -max(0.0, math.sin(phase + math.pi - 0.7)) * 0.75))
        key_bone(arm, "upper_arm.L", t, (0, 0, -swing * 0.8))
        key_bone(arm, "upper_arm.R", t, (0, 0, swing * 0.8))
        key_bone(arm, "forearm.L", t, (0, 0, -0.25 - max(0.0, -swing) * 0.3))
        key_bone(arm, "forearm.R", t, (0, 0, -0.25 - max(0.0, swing) * 0.3))
        key_bone(arm, "spine", t, (0, 0, -0.06))
        key_bone(arm, "head", t, (0, 0, 0.03 * math.sin(phase)))

def idle(arm, start_s, end_s):
    steps = max(2, int((end_s - start_s) * 5))
    for i in range(steps + 1):
        t = start_s + (end_s - start_s) * i / steps
        sway = math.sin(2 * math.pi * t / 2.4)
        key_bone(arm, "upper_arm.L", t, (0, 0, 0.05 * sway))
        key_bone(arm, "upper_arm.R", t, (0, 0, -0.05 * sway))
        key_bone(arm, "head", t, (0, 0.04 * sway, 0.02 * sway))
        key_bone(arm, "spine", t, (0, 0, -0.02))
        if MOTION_V2:
            breath = math.sin(2 * math.pi * t / 3.6)
            key_bone(arm, "hips", t, (0, 0, 0.02 * breath))
            key_bone(arm, "head", t, (0, 0.05 * sway, 0.02 * sway + 0.012 * breath))

def talk_gesture(arm, start_s, end_s):
    steps = max(2, int((end_s - start_s) * 6))
    for i in range(steps + 1):
        t = start_s + (end_s - start_s) * i / steps
        wave_ = math.sin(2 * math.pi * t / 0.9)
        key_bone(arm, "upper_arm.R", t, (0, 0, -0.55 + 0.25 * wave_))
        key_bone(arm, "forearm.R", t, (0, 0, -0.45 + 0.2 * wave_))
        key_bone(arm, "head", t, (0, 0.05 * wave_, 0.03 * wave_))
        if MOTION_V2:
            slow = math.sin(2 * math.pi * t / 2.3 + 0.7)
            key_bone(arm, "upper_arm.L", t, (0, 0, 0.06 * slow))
            key_bone(arm, "spine", t, (0, 0, -0.03 + 0.015 * slow))

def point_at(arm, at_s, hold_until):
    key_bone(arm, "upper_arm.R", at_s, (0, 0, -1.35))
    key_bone(arm, "forearm.R", at_s, (0, 0, -0.08))
    key_bone(arm, "upper_arm.R", hold_until, (0, 0, -1.35))
    key_bone(arm, "forearm.R", hold_until, (0, 0, -0.08))
    key_bone(arm, "upper_arm.R", hold_until + 0.4, (0, 0, 0.0))
    key_bone(arm, "forearm.R", hold_until + 0.4, (0, 0, -0.2))

def bend_pickup(arm, start_s, grab_s, end_s):
    key_bone(arm, "spine", start_s, (0, 0, -0.05))
    key_bone(arm, "spine", grab_s, (0, 0, -1.05))
    key_bone(arm, "spine", end_s, (0, 0, -0.05))
    key_bone(arm, "hips", start_s, (0, 0, 0.0))
    key_bone(arm, "hips", grab_s, (0, 0, -0.35))
    key_bone(arm, "hips", end_s, (0, 0, 0.0))
    key_bone(arm, "upper_arm.R", start_s, (0, 0, 0.0))
    key_bone(arm, "upper_arm.R", grab_s, (0, 0, -0.9))
    key_bone(arm, "upper_arm.R", end_s, (0, 0, -0.35))
    key_bone(arm, "forearm.R", grab_s, (0, 0, -0.15))
    key_bone(arm, "head", grab_s, (0, 0, -0.35))
    key_bone(arm, "head", end_s, (0, 0, 0.0))

def wave(arm, start_s, end_s):
    key_bone(arm, "upper_arm.R", start_s, (0, 0, -2.5))
    steps = max(2, int((end_s - start_s) * 8))
    for i in range(steps + 1):
        t = start_s + (end_s - start_s) * i / steps
        key_bone(arm, "forearm.R", t, (0, 0, -0.3 + 0.45 * math.sin(2 * math.pi * t / 0.6)))
    key_bone(arm, "upper_arm.R", end_s, (0, 0, -2.5))

EXPRESSIONS = {
    "neutral": (0.0, 0.0, 0.25, 1.0), "happy": (0.012, 0.0, 0.45, 1.0),
    "surprised": (0.035, 0.0, 1.0, 1.25), "curious": (0.02, 0.35, 0.4, 1.05),
    "excited": (0.03, 0.0, 0.8, 1.15), "sad": (-0.015, -0.3, 0.15, 0.9),
    "angry": (-0.02, 0.5, 0.3, 0.9), "scared": (0.03, 0.2, 0.7, 1.2),
}

def set_expression(face, emotion, seconds):
    brow_raise, brow_tilt, mouth_open, eye_scale = EXPRESSIONS.get(emotion, EXPRESSIONS["neutral"])
    for side in ("L", "R"):
        brow = face[f"brow{side}"]; base = face[f"brow{side}_base"]
        brow.location = (base[0], base[1], base[2] + brow_raise)
        brow.keyframe_insert("location", frame=F(seconds))
        brow.rotation_euler = (brow_tilt if side == "L" else -brow_tilt, 0, 0)
        brow.keyframe_insert("rotation_euler", frame=F(seconds))
        eye = face[f"eye{side}"]; bs = face[f"eye{side}_scale"]
        eye.scale = (bs[0], bs[1], bs[2] * eye_scale)
        eye.keyframe_insert("scale", frame=F(seconds))
    mouth = face["mouth"]; bs = face["mouth_scale"]
    mouth.scale = (bs[0], bs[1], bs[2] * (0.35 + mouth_open))
    mouth.keyframe_insert("scale", frame=F(seconds))

def blink(face, start_s, end_s, period=2.8):
    t = start_s + period
    while t < end_s:
        for side in ("L", "R"):
            eye = face[f"eye{side}"]; bs = face[f"eye{side}_scale"]
            eye.scale = (bs[0], bs[1], bs[2] * 0.12); eye.keyframe_insert("scale", frame=F(t))
            eye.scale = bs; eye.keyframe_insert("scale", frame=F(t + 0.12))
        t += period

def _wav_envelope(path, bucket_s=1/12):
    """RMS loudness buckets from a PCM wav; None when unreadable."""
    try:
        import struct, wave
        with wave.open(str(path), "rb") as w:
            rate, width, frames = w.getframerate(), w.getsampwidth(), w.getnframes()
            raw = w.readframes(frames)
        if width != 2 or rate <= 0:
            return None
        samples = struct.unpack(f"<{len(raw)//2}h", raw)
        per = max(1, int(rate * bucket_s))
        env = []
        for i in range(0, len(samples), per):
            chunk = samples[i:i+per]
            env.append((sum(v*v for v in chunk) / max(1, len(chunk))) ** 0.5 / 32768.0)
        peak = max(env) if env else 0.0
        return [min(1.0, v / peak) if peak > 0 else 0.0 for v in env]
    except Exception:
        return None

def _viseme_width(text, frac):
    """Mouth width factor from the letter being spoken at this fraction."""
    letters = [c.lower() for c in str(text) if c.isalpha()]
    if not letters:
        return 1.0
    ch = letters[min(len(letters) - 1, int(frac * len(letters)))]
    if ch in "mbp": return 0.55   # lips closed
    if ch in "ouqw": return 0.7   # rounded
    if ch in "aei": return 1.15  # open vowels
    return 1.0

def lip_sync(face, lines):
    mouth = face["mouth"]; bs = face["mouth_scale"]
    for line in lines:
        start = float(line["start"]); dur = float(line["duration"])
        envelope = _wav_envelope(line.get("file")) if MOTION_V2 else None
        steps = max(2, int(dur * (12 if envelope else 9)))
        for i in range(steps + 1):
            t = start + dur * i / steps
            if envelope:
                level = envelope[min(len(envelope) - 1, int(i / steps * len(envelope)))]
                open_amt = 0.35 + 0.95 * level
                width = _viseme_width(line.get("text", ""), i / steps)
                mouth.scale = (bs[0], bs[1] * width, bs[2] * open_amt)
            else:
                open_amt = 0.45 + 0.75 * abs(math.sin(math.pi * i * 1.7))
                mouth.scale = (bs[0], bs[1], bs[2] * open_amt)
            mouth.keyframe_insert("scale", frame=F(t))
        mouth.scale = (bs[0], bs[1], bs[2] * 0.4)
        mouth.keyframe_insert("scale", frame=F(start + dur + 0.15))


def _bake_shader_face(face, plan, frames):
    """Faces painted in the skin shader (imported models): key its control values."""
    trees = face["nodes"] if isinstance(face["nodes"], (list, tuple)) else [face["nodes"]]
    for f in frames:
        c = plan.sample((f - 1) / FPS)
        vals = {
            "blink": min(1.0, c["blink"]),
            "eye_size": 0.92 + 0.35 * (c["eye_scale"] - 1.0),
            "look_y": c["look"][0], "look_z": c["look"][1],
            "mouth_open": max(0.0, min(1.0, (c["mouth_open"] - 0.62) / 0.65)),
            "mouth_wide": c["mouth_width"],
            "brow": c["brow_raise"] * 0.25,
        }
        for nodes in trees:
            for name, v in vals.items():
                node = nodes.get(name)
                if node is not None:
                    node.outputs[0].default_value = v
                    node.outputs[0].keyframe_insert("default_value", frame=f)


def _bake_parts_face(face, plan, frames):
    """Separate eye / jaw meshes (imported models): eyes squash shut, the jaw drops to talk."""
    for f in frames:
        c = plan.sample((f - 1) / FPS)
        for eye, base, axis in face["eyes"]:
            sc = list(base)
            sc[axis] = base[axis] * max(0.08, c["eye"])
            eye.scale = sc
            eye.keyframe_insert("scale", frame=f)
        open_ = max(0.0, min(1.2, (c["mouth_open"] - 0.62) / 0.65))
        for jaw, base, down in face["jaws"]:
            jaw.location = tuple(b + d * open_ for b, d in zip(base, down))
            jaw.keyframe_insert("location", frame=f)


def shape_key_values(c):
    """FacePlan sample -> values for the standard shape-key channels (ARKit-style faces)."""
    clamp = lambda v: max(0.0, min(1.0, v))
    raise_, tilt, smile = c["brow_raise"], c["brow_tilt"], c.get("smile", 0.0)
    look_x, look_y = c["look"]
    jaw = clamp((c["mouth_open"] - 0.62) / 0.65)
    narrow = clamp((1.0 - c["mouth_width"]) / 0.4)          # rounded lips: o, u, w
    v = {
        "blink": clamp(c["blink"]), "blink_L": clamp(c["blink"]), "blink_R": clamp(c["blink"]),
        "wide_L": clamp((c["eye_scale"] - 1.0) * 3.0), "wide_R": clamp((c["eye_scale"] - 1.0) * 3.0),
        "jaw": 0.55 * jaw,
        "smile": clamp(smile) * (1 - 0.5 * jaw), "smile_L": clamp(smile) * (1 - 0.5 * jaw),
        "smile_R": clamp(smile) * (1 - 0.5 * jaw),
        "frown": clamp(-smile), "frown_L": clamp(-smile), "frown_R": clamp(-smile),
        "pucker": 0.6 * narrow, "funnel": 0.4 * narrow * jaw,
        "brow_up": clamp(raise_ / 0.03 + max(0.0, -tilt) * 1.5),
        "brow_outer_L": clamp(raise_ / 0.035), "brow_outer_R": clamp(raise_ / 0.035),
        "brow_down": clamp(-raise_ / 0.02 + max(0.0, tilt) * 1.4),
        "brow_down_L": clamp(-raise_ / 0.02 + max(0.0, tilt) * 1.4),
        "brow_down_R": clamp(-raise_ / 0.02 + max(0.0, tilt) * 1.4),
        # look_x > 0: towards the character's left -> left eye looks out, right eye looks in
        "look_out_L": clamp(look_x / 0.6) * 0.6, "look_in_R": clamp(look_x / 0.6) * 0.6,
        "look_in_L": clamp(-look_x / 0.6) * 0.6, "look_out_R": clamp(-look_x / 0.6) * 0.6,
        "look_up_L": clamp(look_y / 0.3) * 0.5, "look_up_R": clamp(look_y / 0.3) * 0.5,
        "look_down_L": clamp(-look_y / 0.35) * 0.5, "look_down_R": clamp(-look_y / 0.35) * 0.5,
    }
    return v


def _bake_shapekey_face(face, plan, frames):
    """Models with their own face shape keys: drive blink, jaw, smile, brows and eye look."""
    for f in frames:
        vals = shape_key_values(plan.sample((f - 1) / FPS))
        for ch, blocks in face["keys"].items():
            v = vals.get(ch, 0.0)
            for kb in blocks:
                kb.value = v
                kb.keyframe_insert("value", frame=f)


def bake_face(face, plan, frames):
    """Key a face_motion.FacePlan on the given frames (every rendered frame)."""
    if face.get("kind") == "none":
        return None
    if face.get("kind") == "shapekeys":
        return _bake_shapekey_face(face, plan, frames)
    if face.get("kind") == "shader":
        return _bake_shader_face(face, plan, frames)
    if face.get("kind") == "parts":
        return _bake_parts_face(face, plan, frames)
    for f in frames:
        c = plan.sample((f - 1) / FPS)
        for side in ("L", "R"):
            brow = face[f"brow{side}"]; base = face[f"brow{side}_base"]
            brow.location = (base[0], base[1], base[2] + c["brow_raise"])
            brow.keyframe_insert("location", frame=f)
            brow.rotation_euler = (c["brow_tilt"] if side == "L" else -c["brow_tilt"], 0, 0)
            brow.keyframe_insert("rotation_euler", frame=f)
            eye = face[f"eye{side}"]; bs = face[f"eye{side}_scale"]
            eye.scale = (bs[0], bs[1], bs[2] * c["eye"])
            eye.keyframe_insert("scale", frame=f)
        mouth = face["mouth"]; ms = face["mouth_scale"]
        mouth.scale = (ms[0], ms[1] * c["mouth_width"], ms[2] * c["mouth_open"])
        mouth.keyframe_insert("scale", frame=f)
