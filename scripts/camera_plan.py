#!/usr/bin/env python3
"""Camera planning in pure Python (no bpy), shared by the renderer and the pre-render check.

The camera never jumps inside a shot: every move goes through a critically damped
spring, so it eases in, follows without wobble and eases out. Cuts happen only
on shot boundaries.
"""
from __future__ import annotations
import math

from physics_motion import FPS, KEY_POS, CHEST_POS, FADE_S, wrap_angle, lerp_angle, smoothstep, scene_changes

# Framing per shot type: (distance, camera height, lens mm, target height, f-stop)
FRAMING = {
    "wide_establishing": (9.0, 2.6, 24, 1.0, 8.0), "wide_finale": (7.0, 2.2, 24, 1.0, 8.0),
    "tracking_side": (4.6, 1.45, 28, 1.05, 4.0), "medium_two_shot": (3.8, 1.45, 30, 1.1, 4.0),
    "reaction": (3.0, 1.45, 34, 1.2, 3.2), "over_shoulder": (2.5, 1.7, 30, 0.9, 3.2),
    "low_angle": (3.0, 0.55, 26, 1.25, 4.0), "closeup_reaction": (2.4, 1.5, 40, 1.45, 2.4),
    "object_closeup": (1.3, 0.75, 45, 0.25, 2.0),
}
MAX_SIDE_SWING = math.radians(40)   # camera stays on the scenery side (looking roughly +Y)
SPRING_W = 2.8                      # rad/s: critically damped follow, settles in about 1.5 s
TIGHT = ("closeup_reaction", "object_closeup", "over_shoulder")

# Limits a camera move inside one shot must respect (checked before every render).
MAX_CAM_SPEED = 3.5      # m/s (a smooth dolly-out can be quick; acceleration is what the eye notices)
MAX_CAM_ACCEL = 4.0      # m/s^2
MAX_AIM_RATE = 0.9       # rad/s change of viewing direction


def azimuth_for(typ, pts, yaws):
    """Direction from subject to camera. Two-shots sit perpendicular to the line between
    the characters (180-degree rule) so nobody hides behind anyone; singles favour the face."""
    base = -math.pi / 2
    if len(pts) >= 2 and typ not in ("wide_establishing", "wide_finale"):
        dx = pts[1][0] - pts[0][0]; dy = pts[1][1] - pts[0][1]
        if math.hypot(dx, dy) > 0.2:
            perp = math.atan2(dy, dx) - math.pi / 2
            if math.cos(wrap_angle(perp - base)) < 0:
                perp += math.pi
            base = perp
    elif len(pts) == 1 and typ in ("closeup_reaction", "reaction", "medium_two_shot"):
        base = lerp_angle(yaws[0], base, 0.5)
    d = wrap_angle(base + math.pi / 2)
    return -math.pi / 2 + max(-MAX_SIDE_SWING, min(MAX_SIDE_SWING, d))


def _subjects(shot, motions):
    ids = []
    for a in shot.get("actions", []):
        if a["character"] in motions and a["character"] not in ids:
            ids.append(a["character"])
    if len(ids) < 2 and shot.get("type") not in TIGHT:
        ids += [c for c in motions if c not in ids]
    return ids or list(motions)


class _Spring:
    """Critically damped spring on a vector: no overshoot, no sudden starts or stops."""

    def __init__(self, value, w=SPRING_W):
        self.x = list(value); self.v = [0.0] * len(value); self.w = w

    def step(self, target, dt):
        w = self.w
        for i, tv in enumerate(target):
            # exact critically damped update (stable for any dt)
            d = self.x[i] - tv
            e = math.exp(-w * dt)
            c = self.v[i] + w * d
            self.x[i] = tv + (d + c * dt) * e
            self.v[i] = (self.v[i] - c * w * dt) * e
        return tuple(self.x)


def _desired(shot, typ, ids, motions, t, i, n, az, hfov):
    dist0, cam_h, lens, tz, fstop = FRAMING.get(typ, FRAMING["medium_two_shot"])
    roots = [motions[c].root_at(t) for c in ids]
    pts = [r[:2] for r in roots]
    c = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    spread = max((math.dist(a, b) for a in pts for b in pts), default=0.0)
    dist = dist0
    if typ not in TIGHT:
        dist = max(dist0, (spread / 2 + 0.75) / math.tan(hfov / 2))
    avg_scale = sum(motions[k].scale for k in ids) / len(ids)
    along = (smoothstep(i / n) - 0.5) * 1.2 if typ == "tracking_side" else 0.0
    pos = (c[0] + math.cos(az) * dist + along, c[1] + math.sin(az) * dist)
    tgt = (c[0], c[1], tz * avg_scale)
    if typ == "object_closeup":
        tgt = (KEY_POS[0], KEY_POS[1], tz)
        pos = (KEY_POS[0] + math.cos(az) * dist, KEY_POS[1] + math.sin(az) * dist)
    elif typ == "over_shoulder" and ids:
        a = roots[0]
        ang = math.atan2(CHEST_POS[1] - a[1], CHEST_POS[0] - a[0])
        pos = (a[0] - math.cos(ang) * dist + math.cos(ang - math.pi / 2) * 0.75,
               a[1] - math.sin(ang) * dist + math.sin(ang - math.pi / 2) * 0.75)
        tgt = (CHEST_POS[0], CHEST_POS[1], tz)
    h = cam_h if typ in ("object_closeup", "low_angle") else cam_h * (0.55 + 0.45 * avg_scale)
    return (pos[0], pos[1], h), tgt, lens, fstop


def camera_track(shots, motions, width, height, fps: int = FPS) -> dict:
    """frame -> (camera position, aim target, lens mm, f-stop, shot index) for the whole video."""
    portrait = height > width
    sensor_w = 36.0 * (width / height if portrait else 1.0)    # sensor fit AUTO: 36 mm on the long side
    step = 1.0 / fps
    track = {}
    changes = scene_changes(shots)
    for si, shot in enumerate(shots):
        s0 = float(shot["start"]); s1 = float(shot["end"]); typ = shot.get("type", "medium_two_shot")
        if any(abs(s0 - c) < 1e-6 for c in changes) and typ in TIGHT + ("low_angle",):
            typ = "wide_establishing"          # a new place opens wide, with everyone walking in
        lens = FRAMING.get(typ, FRAMING["medium_two_shot"])[2]
        hfov = 2 * math.atan(sensor_w / 2 / lens)
        ids = _subjects(shot, motions)
        tm = s0 + 0.6 * (s1 - s0)
        mid = [motions[c].root_at(tm) for c in ids]
        az = azimuth_for(typ, [r[:2] for r in mid], [r[2] for r in mid])   # fixed per shot
        n = max(1, int(round((s1 - s0) * fps)))
        spring = None
        for i in range(n + 1):
            t = s0 + i * step
            pos, tgt, lens, fstop = _desired(shot, typ, ids, motions, t, i, n, az, hfov)
            if spring is None:
                spring = _Spring(pos + tgt)        # each shot starts exactly on its framing
                v = spring.x
            else:
                v = spring.step(pos + tgt, step)
            f = int(round(t * fps)) + 1
            track[f] = (tuple(v[:3]), tuple(v[3:]), lens, fstop, si)   # a shot owns its first frame (the cut)
    return track


def validate_camera(track: dict, fps: int = FPS, changes=()) -> dict:
    """Inside a shot the camera must glide: no jumps, no jerks, no whip pans. While the picture
    is faded out for a change of place (`changes`: scene_changes times) nothing is seen."""
    frames = sorted(track)
    worst_speed = worst_accel = worst_aim = 0.0
    dt = 1.0 / fps
    def aim(e):
        p, t = e[0], e[1]
        return math.atan2(t[1] - p[1], t[0] - p[0])
    for a, b, c in zip(frames, frames[1:], frames[2:]):
        ea, eb, ec = track[a], track[b], track[c]
        if not (ea[4] == eb[4] == ec[4]) or c - a != 2:
            continue                                   # a cut between shots is allowed
        if any(abs((b - 1) / fps - t) <= FADE_S for t in changes):
            continue
        v1 = [(eb[0][k] - ea[0][k]) / dt for k in range(3)]
        v2 = [(ec[0][k] - eb[0][k]) / dt for k in range(3)]
        worst_speed = max(worst_speed, math.hypot(*v2))
        worst_accel = max(worst_accel, math.hypot(*[(v2[k] - v1[k]) / dt for k in range(3)]))
        worst_aim = max(worst_aim, abs(wrap_angle(aim(ec) - aim(eb))) / dt)
    report = {"max_camera_speed_mps": round(worst_speed, 3), "max_camera_accel_mps2": round(worst_accel, 3),
              "max_camera_pan_rad_s": round(worst_aim, 3)}
    v = []
    if worst_speed > MAX_CAM_SPEED:
        v.append(f"camera moved at {worst_speed:.2f} m/s inside a shot")
    if worst_accel > MAX_CAM_ACCEL:
        v.append(f"camera jerked ({worst_accel:.1f} m/s^2) inside a shot")
    if worst_aim > MAX_AIM_RATE:
        v.append(f"camera whip-panned at {worst_aim:.2f} rad/s inside a shot")
    report["violations"] = v
    return report
