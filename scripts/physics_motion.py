#!/usr/bin/env python3
"""Physically grounded character motion, computed per frame (pure Python, no bpy).

Every character gets a choreography of walks, turns, squats and gestures. From it
this module derives, for every frame:

* the root position and facing (yaw), with acceleration/deceleration, no snaps;
* both foot targets for IK legs, from a footstep planner: a foot is either
  planted (it does not move at all, so no foot sliding) or swinging between two
  plants on a lifted arc;
* the hip height, lowered just enough for both legs to reach their feet (this is
  what produces the natural walk bob and bent knees in a squat);
* arm, spine and head angles that follow the gait (arms counter-swing the legs).

The rules (speed limits, cadence, no overlaps) are plain functions so they can be
unit-tested without Blender.
"""
from __future__ import annotations
import bisect, copy, math, zlib
from dataclasses import dataclass, field

FPS = 30

# Proportions of the 1.85 m reference rig (scaled per character).
HIP_HEIGHT = 0.80        # hip joint above ground
ANKLE_HEIGHT = 0.10      # ankle above ground when the foot is flat
LEG_LENGTH = 0.70        # hip joint to ankle
HIP_HALF_WIDTH = 0.135   # lateral foot offset from the body centre

# Gait rules (metres / seconds, for the reference rig).
MAX_WALK_SPEED = 1.45    # brisk walk; anything faster is shortened, never run-slid
MIN_WALK_SPEED = 0.55
MAX_WALK_ACCEL = 2.2      # m/s^2: how quickly a person gets up to speed or stops
PREFERRED_SPEED = 0.95
LAND_AHEAD = 0.5         # foot lands half a step ahead of the body...
SWING_FRACTION = 1.0     # ...and swings for one step of body travel: feet stay within +-half a step
STRIDE_SCALE = 0.85      # cartoon legs are short: shorter, quicker steps than a real adult
HIP_FILTER_S = 0.12      # hip height is low-passed over this window (no bobbing twitch)
MAX_WALK_TURN_RATE = 3.0  # rad/s while walking
MAX_TURN_ACCEL = 16.0     # rad/s^2: turns ease in and out, never start at full speed
PERSONAL_SPACE = 0.75    # characters never end a move closer than this
WALK_AREA = (-7.0, 4.2, -1.3, 1.7)   # x_min, x_max, y_min, y_max of walkable ground
KEY_POS = (0.5, 0.2)                 # where the pick-up prop rests


def smooth_min(a: float, b: float, k: float = 0.03) -> float:
    """min() without a kink, never above the true minimum (so legs still reach)."""
    h = max(k - abs(a - b), 0.0) / k
    return min(a, b) - h * h * k * 0.25


def smoothstep(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def wrap_angle(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


def lerp(a: float, b: float, u: float) -> float:
    return a + (b - a) * u


def lerp_angle(a: float, b: float, u: float) -> float:
    return a + wrap_angle(b - a) * u


def frame_of(t: float, fps: int = FPS) -> int:
    """Blender frame number for a time in seconds (frame 1 = t 0)."""
    return max(1, int(round(t * fps)) + 1)


def cadence_for(speed: float) -> float:
    """Steps per second: people take faster, not only longer, steps when they hurry."""
    return max(1.5, min(2.4, 1.55 + 0.6 * speed))


def step_length(speed: float) -> float:
    """Step length (reference rig) for a walking speed: speed / cadence, scaled to the cartoon leg."""
    return STRIDE_SCALE * speed / cadence_for(speed)


def clamp_to_walk_area(p: tuple[float, float]) -> tuple[float, float]:
    x0, x1, y0, y1 = WALK_AREA
    return (max(x0, min(x1, p[0])), max(y0, min(y1, p[1])))


def separate_target(target: tuple[float, float], others: list[tuple[float, float]],
                    obstacles: list[tuple[float, float, float]] = (),
                    min_gap: float = PERSONAL_SPACE) -> tuple[float, float]:
    """Move a destination so it does not overlap other characters or solid props.

    obstacles are (x, y, radius). The point is pushed along the shortest way out,
    a few times, so stacked conflicts settle.
    """
    x, y = clamp_to_walk_area(target)
    for _ in range(8):
        moved = False
        for ox, oy in others:
            d = math.hypot(x - ox, y - oy)
            if d < min_gap:
                if d < 1e-6:
                    x, y = x, y - min_gap      # exactly on top: step to the side
                else:
                    k = (min_gap - d) / d
                    x, y = x + (x - ox) * k, y + (y - oy) * k
                moved = True
        for ox, oy, r in obstacles:
            d = math.hypot(x - ox, y - oy)
            if d < r:
                if d < 1e-6:
                    x, y = x - r, y
                else:
                    k = (r - d) / d
                    x, y = x + (x - ox) * k, y + (y - oy) * k
                moved = True
        x, y = clamp_to_walk_area((x, y))
        if not moved:
            break
    return (round(x, 4), round(y, 4))


def detour_path(start, end, blockers: list[tuple[float, float, float]]) -> list[tuple[float, float]]:
    """Straight path, bent around anything standing in the way (x, y, radius)."""
    path = [tuple(start), tuple(end)]
    sx, sy = start; ex, ey = end
    dx, dy = ex - sx, ey - sy
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return path
    ux, uy = dx / length, dy / length
    for bx, by, r in blockers:
        along = (bx - sx) * ux + (by - sy) * uy
        if not (0.2 < along < length - 0.2):
            continue
        side = (bx - sx) * -uy + (by - sy) * ux       # blocker's signed lateral offset (left +)
        if abs(side) >= r:
            continue
        # Pass on the side away from the blocker, at least r from its centre.
        lateral = side - r - 0.05 if side >= 0 else side + r + 0.05
        mid = (sx + ux * along - uy * lateral, sy + uy * along + ux * lateral)
        path = [tuple(start), clamp_to_walk_area(mid), tuple(end)]
        break
    return _chaikin(path, 2) if len(path) > 2 else path


def _chaikin(points, iterations):
    for _ in range(iterations):
        out = [points[0]]
        for a, b in zip(points, points[1:]):
            out.append((0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]))
            out.append((0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1]))
        out.append(points[-1])
        points = out
    return points


WALK_CLEARANCE = 0.6     # metres kept between bodies while planning walks


def _collides(cand: "Motion", others: list, t0: float, t1: float) -> bool:
    t = t0
    while t <= t1:
        a = cand.root_at(t)
        for o in others:
            b = o.root_at(t)
            if math.hypot(a[0] - b[0], a[1] - b[1]) < WALK_CLEARANCE:
                return True
        t += 1.0 / 15
    return False


def plan_walk(m: "Motion", t0: float, t1: float, goal, motions: dict, solid=(), max_speed=MAX_WALK_SPEED):
    """Walk m towards goal without touching anyone, using everyone's already-planned motion.

    Tries: direct (with detour), goal shifted sideways, waiting for others to pass.
    If every option collides the character stays where it is (never walks through people).
    Returns True if a walk was added.
    """
    others = [o for k, o in motions.items() if k != m.cid]
    start_t = max(t0, m.time)
    others_now = [o.root_at(start_t)[:2] for o in others]
    base_goal = separate_target(goal, [o.pos for o in others] + others_now, solid)
    options = []
    for delay in (0.0, 1.0, 2.0, 3.5):
        for shift in (0.0, 0.8, -0.8):
            g = separate_target((base_goal[0], base_goal[1] + shift), [o.pos for o in others], solid)
            options.append((delay, g))
    for delay, g in options:
        ts = start_t + delay
        if ts >= t1 - 0.6:
            continue
        cand = copy.deepcopy(m)
        blockers = [(*o.root_at(ts)[:2], PERSONAL_SPACE) for o in others] + list(solid)
        cand.walk(ts, t1, detour_path(cand.pos, g, blockers), max_speed=max_speed)
        # check until everyone's planned motion ends: standing at the goal must stay clear too
        horizon = max([cand.time] + [o.time for o in others]) + 0.5
        if not _collides(cand, others, ts, horizon):
            m.__dict__.update(cand.__dict__)
            return True
    return False


class Polyline:
    def __init__(self, points):
        self.points = [tuple(p) for p in points]
        self.cum = [0.0]
        for a, b in zip(self.points, self.points[1:]):
            self.cum.append(self.cum[-1] + math.dist(a, b))
        self.length = self.cum[-1]

    def at(self, s: float) -> tuple[float, float, float]:
        """(x, y, heading) at distance s along the path."""
        s = max(0.0, min(self.length, s))
        for i in range(len(self.points) - 1):
            if self.cum[i + 1] >= s or i == len(self.points) - 2:
                a, b = self.points[i], self.points[i + 1]
                seg = self.cum[i + 1] - self.cum[i]
                u = 0.0 if seg < 1e-9 else (s - self.cum[i]) / seg
                return (lerp(a[0], b[0], u), lerp(a[1], b[1], u), math.atan2(b[1] - a[1], b[0] - a[0]))
        p = self.points[-1]
        return (p[0], p[1], 0.0)


@dataclass
class FootEvent:
    t_lift: float
    t_land: float
    start: tuple   # (x, y, yaw)
    end: tuple     # (x, y, yaw)
    lift: float


@dataclass
class Gesture:
    kind: str          # talk | point | wave | reach
    t0: float
    t1: float


@dataclass
class Motion:
    """Choreography of one character; call sample() for per-frame channels."""
    cid: str
    pos: tuple
    yaw: float
    scale: float = 1.0
    root_keys: list = field(default_factory=list)      # (t, x, y, yaw), piecewise linear
    feet: dict = field(default_factory=dict)            # side -> list[FootEvent]
    foot_rest: dict = field(default_factory=dict)       # side -> (x, y, yaw) at t=0
    squats: list = field(default_factory=list)          # (t0, t_down, t_up, t1, depth)
    gestures: list = field(default_factory=list)
    walks: list = field(default_factory=list)           # (t0, t1) of walking
    cuts: list = field(default_factory=list)            # times of scene changes (the character is moved)

    def __post_init__(self):
        self.root_keys.append((0.0, self.pos[0], self.pos[1], self.yaw))
        for side, sgn in (("L", 1), ("R", -1)):
            fx, fy = self._lateral(self.pos, self.yaw, sgn)
            self.foot_rest[side] = (fx, fy, self.yaw)
            self.feet[side] = []
        self.time = 0.0

    # --- helpers -------------------------------------------------------
    def _lateral(self, p, yaw, sgn):
        w = HIP_HALF_WIDTH * self.scale * sgn
        return (p[0] - math.sin(yaw) * w, p[1] + math.cos(yaw) * w)

    def _foot_at(self, side, t):
        last = self.foot_rest[side]
        for ev in self.feet[side]:
            if t < ev.t_lift:
                return last
            last = ev.end
        return last

    def _key(self, t, x, y, yaw):
        if self.root_keys and t <= self.root_keys[-1][0] + 1e-6:
            self.root_keys[-1] = (self.root_keys[-1][0], x, y, yaw)
        else:
            self.root_keys.append((t, x, y, yaw))

    def hold_until(self, t):
        if t > self.root_keys[-1][0]:
            self._key(t, self.pos[0], self.pos[1], self.yaw)
        self.time = max(self.time, t)

    # --- actions -------------------------------------------------------
    def turn_to(self, t0: float, yaw: float) -> float:
        """Turn in place with two small re-planting steps. Returns end time."""
        delta = wrap_angle(yaw - self.yaw)
        if abs(delta) < 0.05:
            return t0
        t0 = max(t0, self.time)
        dur = 0.35 + 0.45 * abs(delta) / math.pi
        self.hold_until(t0)
        n = max(8, int(round(dur * FPS)))      # a key every frame: the smoothstep stays smooth
        for i in range(1, n + 1):
            u = i / n
            self._key(t0 + dur * u, self.pos[0], self.pos[1], self.yaw + delta * smoothstep(u))
        if abs(delta) > 0.25:
            # Lead with the foot on the side we turn towards, then bring the other.
            order = ("L", "R") if delta > 0 else ("R", "L")
            for k, side in enumerate(order):
                sgn = 1 if side == "L" else -1
                a, b = (0.0, 0.6) if k == 0 else (0.4, 1.0)
                tgt_yaw = self.yaw + delta
                fx, fy = self._lateral(self.pos, tgt_yaw, sgn)
                start = self._foot_at(side, t0 + dur * a)
                self.feet[side].append(FootEvent(t0 + dur * a, t0 + dur * b, start, (fx, fy, tgt_yaw),
                                                 0.05 * self.scale))
        self.yaw = wrap_angle(self.yaw + delta)
        self.time = t0 + dur
        return self.time

    def walk(self, t0: float, t1: float, points: list, max_speed: float = MAX_WALK_SPEED) -> tuple:
        """Walk along points between t0 and t1 with planted footsteps.

        Speed stays within human limits: a destination too far for the time is
        shortened. Returns (end_time, end_position).
        """
        t0 = max(t0, self.time)
        pts = [self.pos] + [tuple(p) for p in points[1:]] if points else [self.pos]
        if len(pts) > 2:
            pts = _chaikin(pts, 3)                     # round every corner: no instant change of direction
        path = Polyline(pts)
        if path.length < 0.05:
            return (t0, self.pos)
        first_heading = path.at(0.02)[2]
        t0 = self.turn_to(t0, first_heading)
        avail = max(0.4, t1 - t0)
        vmax = max_speed * self.scale
        vmin = MIN_WALK_SPEED * self.scale
        length = path.length
        if length / avail > vmax:                      # too far: stop short instead of sliding
            length = vmax * avail * 0.98
        speed = max(vmin, min(vmax, length / avail if length / avail > PREFERRED_SPEED * self.scale * 0.8
                                 else PREFERRED_SPEED * self.scale))
        accel = MAX_WALK_ACCEL * self.scale
        speed = min(speed, math.sqrt(accel * length))  # short shuffles are slow, never a jolt
        ramp = max(0.3, speed / accel)                 # time to speed up (and to slow down)
        dur = length / speed + ramp                    # trapezoid profile: accel + cruise + decel
        ramp = min(ramp, dur / 2)
        v_peak = length / (dur - ramp)

        def s_at(tt):
            tt = max(0.0, min(dur, tt))
            if tt < ramp:
                return 0.5 * v_peak * tt * tt / ramp
            if tt > dur - ramp:
                r = dur - tt
                return length - 0.5 * v_peak * r * r / ramp
            return 0.5 * v_peak * ramp + v_peak * (tt - ramp)

        def t_of(s):
            lo, hi = 0.0, dur
            for _ in range(40):
                mid = (lo + hi) / 2
                if s_at(mid) < s:
                    lo = mid
                else:
                    hi = mid
            return t0 + (lo + hi) / 2

        # Root keys every frame of the walk.
        nframes = max(2, int(dur * FPS))
        yaw = self.yaw
        dt = dur / nframes
        yaw_rate = 0.0
        for i in range(1, nframes + 1):
            tt = dur * i / nframes
            _x, _y, h = path.at(min(length, s_at(tt) + 0.15))  # look slightly ahead along the path
            # Steer like a body: turning speed is limited AND builds up / dies down gradually.
            want = max(-MAX_WALK_TURN_RATE, min(MAX_WALK_TURN_RATE, 5.0 * wrap_angle(h - yaw)))
            yaw_rate += max(-MAX_TURN_ACCEL * dt, min(MAX_TURN_ACCEL * dt, want - yaw_rate))
            yaw += yaw_rate * dt
            px, py, _ = path.at(s_at(tt))
            self._key(t0 + tt, px, py, yaw)

        # Footsteps: N equal steps, then the trailing foot closes beside the other.
        L0 = step_length(v_peak / self.scale) * self.scale
        n = max(1, round(length / L0))
        L = length / n
        lead = "R" if (self.feet["R"] and self.feet["L"] and
                       self.feet["R"][-1].t_land < self.feet["L"][-1].t_land) else "L"
        sides = [lead, "R" if lead == "L" else "L"]
        for k in range(1, n + 2):
            side = sides[(k - 1) % 2]
            sgn = 1 if side == "L" else -1
            x_k = min(k * L, length)
            land_s = max(0.0, min(length, x_k - LAND_AHEAD * L)) if k <= n else length
            lift_s = max(0.0, land_s - SWING_FRACTION * L)
            if k == 1:
                lift_s, land_s = 0.0, min(length, 0.4 * L)
            px, py, ph = path.at(x_k)
            fx, fy = self._lateral((px, py), ph, sgn)
            t_lift, t_land = t_of(lift_s), t_of(land_s)
            if k == n + 1:   # closing step after the body has arrived
                t_lift = max(t_of(length - 0.5 * L), self.feet[sides[(k - 2) % 2]][-1].t_land - 0.05)
                t_land = max(t_lift + 0.22, t0 + dur)
            if t_land - t_lift < 0.18:
                t_land = t_lift + 0.18
            start = self._foot_at(side, t_lift)
            self.feet[side].append(FootEvent(t_lift, t_land, start, (fx, fy, ph), 0.09 * self.scale))
        end = path.at(length)
        self.pos = (end[0], end[1])
        self.yaw = wrap_angle(yaw)
        self.walks.append((t0, t0 + dur))
        self.time = max(t0 + dur, max(ev.t_land for side in "LR" for ev in self.feet[side][-1:]))
        self.hold_until(self.time)
        return (self.time, self.pos)

    def squat(self, t0: float, t_grab: float, t1: float, depth: float = 0.30):
        """Bend knees and lean to reach the ground; feet stay planted (IK)."""
        t0 = max(t0, self.time)
        t_grab = max(t_grab, t0 + 0.5)
        t1 = max(t1, t_grab + 0.6)
        self.squats.append((t0, t_grab - 0.15, t_grab + 0.25, t1, depth * self.scale))
        self.gestures.append(Gesture("reach", t0, t1))
        self.time = t1
        self.hold_until(t1)
        return t_grab

    def gesture(self, kind: str, t0: float, t1: float):
        self.gestures.append(Gesture(kind, t0, t1))

    def truncate(self, t: float):
        """Drop everything planned after t (a scene change ends whatever was still going on)."""
        if self.time <= t and self.root_keys[-1][0] <= t:
            return
        x, y, yaw = self.root_at(t)
        self.root_keys = [k for k in self.root_keys if k[0] < t] + [(t, x, y, yaw)]
        for side in ("L", "R"):
            evs = [ev for ev in self.feet[side] if ev.t_lift < t]
            if evs and evs[-1].t_land > t:
                ev = evs[-1]
                evs[-1] = FootEvent(ev.t_lift, t, ev.start, ev.end, ev.lift)
            self.feet[side] = evs
        self.walks = [(a, min(b, t)) for a, b in self.walks if a < t]
        self.gestures = [Gesture(g.kind, g.t0, min(g.t1, t)) for g in self.gestures if g.t0 < t]
        self.squats = [sq for sq in self.squats if sq[3] <= t]
        self.pos, self.yaw, self.time = (x, y), wrap_angle(yaw), t

    def place(self, t: float, pos, yaw: float):
        """Scene change: the character is somewhere else from time t on (it happens while the
        picture is faded out, so nothing is seen moving). Feet are planted at the new spot."""
        self.truncate(t)
        self.hold_until(t)
        t2 = t + 1.0 / (4 * FPS)
        self.root_keys.append((t2, pos[0], pos[1], yaw))
        for side, sgn in (("L", 1), ("R", -1)):
            fx, fy = self._lateral(pos, yaw, sgn)
            self.feet[side].append(FootEvent(t, t2, self._foot_at(side, t), (fx, fy, yaw), 0.0))
        self.pos, self.yaw, self.time = (pos[0], pos[1]), wrap_angle(yaw), t2
        self.cuts.append(t)

    def near_cut(self, t: float, margin: float = 0.0) -> bool:
        """Inside a scene change (the picture is faded out from FADE_S before to FADE_S after)."""
        return any(c - FADE_S - margin <= t <= c + FADE_S + margin for c in self.cuts)

    # --- sampling ------------------------------------------------------
    def root_at(self, t):
        keys = self.root_keys
        if t <= keys[0][0]:
            return keys[0][1:]
        if t >= keys[-1][0]:
            return keys[-1][1:]
        if getattr(self, "_times_n", -1) != len(keys):
            self._times = [k[0] for k in keys]; self._times_n = len(keys)
        i = bisect.bisect_left(self._times, t)
        a, b = keys[i - 1], keys[i]
        u = (t - a[0]) / max(1e-9, b[0] - a[0])
        return (lerp(a[1], b[1], u), lerp(a[2], b[2], u), lerp_angle(a[3], b[3], u))

    def foot_sample(self, side, t):
        """(x, y, z_ankle, yaw, pitch) of the foot target."""
        last = self.foot_rest[side]
        for ev in self.feet[side]:
            if t < ev.t_lift:
                break
            if t <= ev.t_land:
                u = (t - ev.t_lift) / max(1e-9, ev.t_land - ev.t_lift)
                e = smoothstep(u)
                x = lerp(ev.start[0], ev.end[0], e)
                y = lerp(ev.start[1], ev.end[1], e)
                yaw = lerp_angle(ev.start[2], ev.end[2], e)
                z = ANKLE_HEIGHT * self.scale + ev.lift * math.sin(math.pi * u)
                pitch = 0.35 * math.sin(math.pi * u) * (1 if u < 0.5 else -0.4)   # toe-off, then heel first
                return (x, y, z, yaw, pitch)
            last = ev.end
        return (last[0], last[1], ANKLE_HEIGHT * self.scale, last[2], 0.0)

    def squat_amount(self, t):
        best = 0.0
        for t0, td, tu, t1, depth in self.squats:
            if t0 <= t <= t1:
                if t < td:
                    a = smoothstep((t - t0) / max(1e-6, td - t0))
                elif t > tu:
                    a = 1 - smoothstep((t - tu) / max(1e-6, t1 - tu))
                else:
                    a = 1.0
                best = max(best, a)
        return best

    def squat_depth(self):
        return max((s[4] for s in self.squats), default=0.0)

    def walking_at(self, t):
        return any(a <= t <= b for a, b in self.walks)

    def _hip_need(self, t: float) -> float:
        """Highest hip that still lets both legs reach their feet (and follows squats)."""
        x, y, yaw = self.root_at(t)
        sc = self.scale
        reach = 0.985 * LEG_LENGTH * sc
        hip_z = HIP_HEIGHT * sc
        for side, sgn in (("L", 1), ("R", -1)):
            hx, hy = self._lateral((x, y), yaw, sgn)
            fx, fy, fz, _fyaw, _p = self.foot_sample(side, t)
            d = math.hypot(fx - hx, fy - hy)
            hip_z = min(hip_z, math.sqrt(max(0.0, reach * reach - d * d)) + fz)
        return min(hip_z, HIP_HEIGHT * sc - self.squat_amount(t) * self.squat_depth())

    def hip_height(self, t: float) -> float:
        """Hip height, low-passed so it never twitches: the average of a moving minimum.

        Every value of the moving minimum near t is <= the need at t, so the average is
        too: the legs always still reach their planted feet.
        """
        sig = (len(self.root_keys), len(self.feet["L"]), len(self.feet["R"]), len(self.squats), self.time,
               self.root_keys[-1], self.feet["L"][-1].t_land if self.feet["L"] else 0.0)
        cache = getattr(self, "_hip_cache", None)
        if cache is None or cache[0] != sig:
            rate = 120.0
            end = max([self.time, self.root_keys[-1][0]] + [ev.t_land for sd in "LR" for ev in self.feet[sd]] +
                      [sq[3] for sq in self.squats]) + 1.0
            n = int(end * rate) + 1
            need = [self._hip_need(i / rate) for i in range(n)]
            h = int(HIP_FILTER_S * rate)
            from collections import deque
            mins = [0.0] * n; dq = deque()
            for i in range(n + h):                     # sliding-window minimum over [i-2h, i] -> centred at i-h
                if i < n:
                    while dq and need[dq[-1]] >= need[i]:
                        dq.pop()
                    dq.append(i)
                while dq[0] < i - 2 * h:
                    dq.popleft()
                c = i - h
                if 0 <= c < n:
                    mins[c] = need[dq[0]]
            pre = [0.0]
            for v in mins:
                pre.append(pre[-1] + v)
            smooth = []
            for i in range(n):                          # centred box average of the moving minimum
                a = max(0, i - h); b = min(n, i + h + 1)
                smooth.append((pre[b] - pre[a]) / (b - a))
            cache = (sig, rate, smooth)
            self._hip_cache = cache
        _, rate, smooth = cache
        x = max(0.0, t * rate)
        i = min(len(smooth) - 2, int(x)); a = min(1.0, x - i)
        return smooth[i] * (1 - a) + smooth[i + 1] * a

    def walk_weight(self, t: float, ramp: float = 0.35) -> float:
        w = 0.0
        for t0, t1 in self.walks:
            if t0 - 0.01 <= t <= t1 + 0.01:
                r = min(ramp, (t1 - t0) / 2)
                w = max(w, min(smoothstep((t - t0) / r), smoothstep((t1 - t) / r)))
        return w

    def sample(self, t: float) -> dict:
        x, y, yaw = self.root_at(t)
        feet = {s: self.foot_sample(s, t) for s in ("L", "R")}
        sc = self.scale
        fwd = (math.cos(yaw), math.sin(yaw))
        forward_offset = {s_: (feet[s_][0] - x) * fwd[0] + (feet[s_][1] - y) * fwd[1] for s_ in ("L", "R")}
        squat = self.squat_amount(t)
        hip_drop = HIP_HEIGHT * sc - self.hip_height(t)
        w = self.walk_weight(t)          # 0 standing .. 1 walking, eased: nothing switches in one frame
        speed_lean = 0.07 * w
        # Arms counter-swing the legs (left arm back when the left foot is forward).
        arm = {s_: w * max(-0.55, min(0.55, 1.6 * forward_offset[s_] / sc)) for s_ in ("L", "R")}
        breath = math.sin(2 * math.pi * t / 3.6)
        sway = math.sin(2 * math.pi * t / 2.6 + (zlib.crc32(self.cid.encode()) % 7))   # same in every render process
        idle = 1.0 - w
        ch = {
            "root": (x, y, yaw),
            "feet": feet,
            "hip_drop": hip_drop,
            "hip_shift": 0.012 * sc * sway * idle,
            "spine": (-0.04 - speed_lean - 0.62 * squat + 0.012 * breath,
                      0.10 * w * (forward_offset["R"] - forward_offset["L"]) / sc),
            "head": (0.03 * breath + 0.30 * squat, 0.04 * sway * idle),
            "upper_arm.L": [0.0, 0.0, arm["L"] + 0.04 * sway * idle],
            "upper_arm.R": [0.0, 0.0, arm["R"] - 0.04 * sway * idle],
            "forearm.L": [0.0, 0.0, -0.22 - 0.25 * max(0.0, -arm["L"])],
            "forearm.R": [0.0, 0.0, -0.22 - 0.25 * max(0.0, -arm["R"])],
        }
        # Gestures blend over the base pose (0.25 s ease in/out) so nothing pops.
        for g in self.gestures:
            if not (g.t0 - 0.01 <= t <= g.t1 + 0.01):
                continue
            blend = 0.3 if g.kind == "talk" else 0.55          # big arm moves take longer to raise and lower
            blend = min(blend, max(0.05, (g.t1 - g.t0) / 2))
            w = min(smoothstep((t - g.t0) / blend), smoothstep((g.t1 - t) / blend))
            if g.kind == "reach":
                w = squat
                pose = {"upper_arm.R": [0.0, 0.0, -0.85], "forearm.R": [0.0, 0.0, -0.25],
                        "upper_arm.L": [0.25, 0.0, -0.15]}
            elif g.kind == "point":
                pose = {"upper_arm.R": [0.0, 0.0, -1.45], "forearm.R": [0.0, 0.0, -0.06]}
            elif g.kind == "wave":
                osc = math.sin(2 * math.pi * (t - g.t0) / 0.55)
                pose = {"upper_arm.R": [-2.35, 0.0, -0.25], "forearm.R": [-0.15 + 0.45 * osc, 0.0, -0.1]}
            else:  # talk: relaxed beats on the downbeat, slower drifting left hand
                beat = math.sin(2 * math.pi * (t - g.t0) / 0.95)
                slow = math.sin(2 * math.pi * (t - g.t0) / 2.1 + 0.6)
                pose = {"upper_arm.R": [0.0, 0.0, -0.42 + 0.16 * beat], "forearm.R": [0.0, 0.0, -0.70 + 0.18 * beat],
                        "upper_arm.L": [0.0, 0.0, -0.08 + 0.06 * slow]}
                ch["head"] = (ch["head"][0] + 0.035 * beat * w, ch["head"][1] + 0.03 * slow * w)
            for bone, rot in pose.items():
                ch[bone] = [lerp(a, b, w) for a, b in zip(ch[bone], rot)]
        return ch


def foot_slide(motion: Motion, fps: int = FPS, until: float = 60.0) -> float:
    """Largest movement of a planted foot between frames (metres). Must be ~0."""
    worst = 0.0
    for side in ("L", "R"):
        prev = None
        for i in range(int(until * fps)):
            t = i / fps
            swinging = any(ev.t_lift - 1e-6 <= t <= ev.t_land + 1e-6 for ev in motion.feet[side])
            p = motion.foot_sample(side, t)
            if motion.near_cut(t, 2.0 / fps):
                prev = None
                continue
            if prev is not None and not swinging and not prev[1]:
                worst = max(worst, math.hypot(p[0] - prev[0][0], p[1] - prev[0][1]))
            prev = (p, swinging)
    return worst


# ---------------------------------------------------------------------------
# Shot actions -> motion (shared by the Blender renderer and the pre-render check)
# ---------------------------------------------------------------------------
REST_YAW = -1.15            # idle facing: cheated towards the camera (which looks along +Y)
CHEST_POS = (3.1, 0.5)

def _facing_partners(cid, motions, cheat=0.45):
    """Face the other characters, cheated part-way towards the camera (staging rule)."""
    m = motions[cid]
    others = [o.pos for k, o in motions.items() if k != cid]
    if not others:
        return REST_YAW
    cx = sum(p[0] for p in others) / len(others); cy = sum(p[1] for p in others) / len(others)
    if math.hypot(cx - m.pos[0], cy - m.pos[1]) < 0.3:
        return REST_YAW
    to_partner = math.atan2(cy - m.pos[1], cx - m.pos[0])
    return lerp_angle(to_partner, -math.pi / 2, cheat)

# Scene changes (the story moves to another place, e.g. from the street into the house):
# everyone walks out (away from the camera, as if going in through a door), the picture fades
# to black, the new place fades in and everyone walks in from the back of the new set.
EXIT_TIME = 2.8          # seconds of walking out before the change
ENTER_TIME = 2.8         # seconds of walking in after it
EXIT_DIR = (0.2, 0.98)   # away from the camera (into the house), a little to the right
TRAVEL = 1.8             # metres walked out and in (at most)
FADE_S = 0.45            # fade to black / back in (blender_engine keys the same times)


def scene_changes(shots) -> list:
    """Start times of the shots where the story moves to another environment."""
    out, prev = [], None
    for shot in shots:
        env = shot.get("environment")
        if env is not None and prev is not None and env != prev:
            out.append(float(shot["start"]))
        if env is not None:
            prev = env
    return out


def _travel(motions: dict, homes: dict, avail: float) -> dict:
    """How far each character walks out (or in) in `avail` seconds at its own pace. Two lined up
    one behind the other (along the exit direction) walk the same distance, so the spots they
    walk to (or come in from) stay as far apart as they were."""
    dist = {c: min(TRAVEL, 0.72 * MAX_WALK_SPEED * m.scale * avail) for c, m in motions.items()}
    ids = list(motions)
    for _ in range(len(ids)):
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                pa, pb = homes[a], homes[b]
                side = abs((pb[0] - pa[0]) * EXIT_DIR[1] - (pb[1] - pa[1]) * EXIT_DIR[0])
                if side < PERSONAL_SPACE + 0.1:
                    dist[a] = dist[b] = min(dist[a], dist[b])
    return dist


def _walk_clear(m: "Motion", others: list, starts, t_end_of, path_of) -> bool:
    """Walk m at the first start time that keeps clear of everyone; False if none does."""
    for ts in starts:
        cand = copy.deepcopy(m)
        cand.walk(ts, t_end_of(ts), path_of(cand))
        horizon = max([cand.time] + [o.time for o in others]) + 0.3
        if not _collides(cand, others, ts, horizon):
            m.__dict__.update(cand.__dict__)
            return True
    return False


def change_scene(motions: dict, tc: float):
    """Walk everyone out before tc and back in after it, in the same arrangement. Everyone turns
    first; the one in front goes first and anyone behind waits until the way is clear, so nobody
    bumps into anyone."""
    homes = {}
    for cid, m in motions.items():
        if m.time > tc - 0.1:
            m.truncate(tc - 0.1)
        homes[cid] = m.pos
    proj = {c: homes[c][0] * EXIT_DIR[0] + homes[c][1] * EXIT_DIR[1] for c in motions}
    t0 = max([m.time for m in motions.values()] + [tc - EXIT_TIME])
    heading = math.atan2(EXIT_DIR[1], EXIT_DIR[0])
    if tc - 0.1 - t0 >= 1.4:
        t_move = max(m.turn_to(t0, heading) for m in motions.values())
        dist = _travel(motions, homes, tc - 0.1 - t_move)
        for c in sorted(motions, key=lambda c: -proj[c]):            # front-most first
            m = motions[c]
            avail = tc - 0.1 - t_move
            if avail < 0.8:
                break
            d = dist[c]
            m.hold_until(t_move)
            others = [o for k, o in motions.items() if k != c]
            _walk_clear(m, others, [t_move + k * 0.4 for k in range(4) if tc - 0.1 - t_move - k * 0.4 >= 0.8],
                        lambda ts: tc - 0.1,
                        lambda cand: [cand.pos, (cand.pos[0] + EXIT_DIR[0] * d, cand.pos[1] + EXIT_DIR[1] * d)])
    dist = _travel(motions, homes, ENTER_TIME - 0.1)
    for cid, m in motions.items():                                    # everyone at the new place's door
        hx, hy = homes[cid]
        d = dist[cid]
        m.place(tc - 0.01, (hx + EXIT_DIR[0] * d, hy + EXIT_DIR[1] * d), heading + math.pi)  # after the old shot's last frame
    for c in sorted(motions, key=lambda c: proj[c]):                  # the one nearest the camera leads
        m = motions[c]
        others = [o for k, o in motions.items() if k != c]
        starts = [tc + 0.05 + k * 0.4 for k in range(6)]
        if not _walk_clear(m, others, starts, lambda ts: ts + ENTER_TIME - 0.05, lambda cand: [cand.pos, homes[c]]):
            m.walk(starts[-1], starts[-1] + ENTER_TIME - 0.05, [m.pos, homes[c]])


def choreograph(story, shots, audio, scales, positions, with_chest):
    """Turn shot actions into physically plausible motion for every human character."""
    placed = {}
    for cid in scales:                                   # starting spots never overlap
        placed[cid] = separate_target(tuple(positions[cid]), list(placed.values()), min_gap=PERSONAL_SPACE + 0.05)
    motions = {cid: Motion(cid, placed[cid], REST_YAW, scale=sc) for cid, sc in scales.items()}
    solid = [(CHEST_POS[0], CHEST_POS[1], 0.85)] if with_chest else []
    grab_time = open_time = sparkle_from = picker = None
    changes = scene_changes(shots)
    for shot in shots:
        s0 = float(shot["start"]); s1 = float(shot["end"])
        if any(abs(s0 - c) < 1e-6 for c in changes):
            change_scene(motions, s0)
        acted = set()
        for action in shot.get("actions", []):
            cid = action["character"]; kind = action["action"]
            if cid not in motions:
                continue
            m = motions[cid]; acted.add(cid)
            others = [o.pos for k, o in motions.items() if k != cid]
            prop_block = [] if kind == "pick_up" else [(KEY_POS[0], KEY_POS[1], 0.45)]
            if kind == "walk":
                to = tuple(action.get("to") or m.pos)
                plan_walk(m, s0 + 0.12, s1 - 0.1, to, motions, solid + prop_block)
            elif kind == "pick_up":
                if sparkle_from is None: sparkle_from = s0
                d = math.hypot(KEY_POS[0] - m.pos[0], KEY_POS[1] - m.pos[1])
                ux, uy = ((KEY_POS[0] - m.pos[0]) / d, (KEY_POS[1] - m.pos[1]) / d) if d > 1e-6 else (1.0, 0.0)
                stand = separate_target((KEY_POS[0] - ux * 0.5 * m.scale, KEY_POS[1] - uy * 0.5 * m.scale), others, solid)
                if math.hypot(stand[0] - m.pos[0], stand[1] - m.pos[1]) > 0.1:
                    plan_walk(m, s0 + 0.1, max(s0 + (s1 - s0) * 0.5, s0 + 3.0), stand, motions, solid)
                t = m.turn_to(m.time + 0.1, math.atan2(KEY_POS[1] - m.pos[1], KEY_POS[0] - m.pos[0]))
                grab_time = m.squat(t + 0.1, t + 1.0, t + 2.0)
                picker = cid
            elif kind == "unlock":
                stand = separate_target((CHEST_POS[0] - 0.95, CHEST_POS[1] - 0.15), others, [])
                if math.hypot(stand[0] - m.pos[0], stand[1] - m.pos[1]) > 0.1:
                    plan_walk(m, s0 + 0.1, max(s0 + (s1 - s0) * 0.5, s0 + 3.0), stand, motions, [])
                t = m.turn_to(m.time + 0.1, math.atan2(CHEST_POS[1] - m.pos[1], CHEST_POS[0] - m.pos[0]))
                m.gesture("point", t + 0.1, t + 1.3)
                open_time = t + 0.8
                m.hold_until(t + 1.4)
            elif kind == "point":
                if sparkle_from is None: sparkle_from = s0
                t = m.turn_to(max(s0, m.time) + 0.1, math.atan2(KEY_POS[1] - m.pos[1], KEY_POS[0] - m.pos[0]))
                m.gesture("point", t + 0.15, max(t + 1.0, s1 - 0.3))
            elif kind == "wave":
                t = m.turn_to(max(s0, m.time) + 0.1, lerp_angle(_facing_partners(cid, motions), -math.pi / 2, 0.5))
                m.gesture("wave", t + 0.1, max(t + 1.2, s1 - 0.2))
            else:   # idle / talk / look: face the group, cheated to camera
                m.turn_to(max(s0, m.time) + 0.15, _facing_partners(cid, motions))
        for cid, m in motions.items():
            if cid not in acted and m.time <= s0 + 0.5:
                want = _facing_partners(cid, motions)
                if abs(wrap_angle(want - m.yaw)) > 0.5:      # only turn when clearly needed
                    m.turn_to(s0 + 0.3, want)
    # Talk gestures only when the speaker is standing (never while walking or squatting).
    for line in audio.get("timeline", []):
        m = motions.get(line["speaker"])
        if m is None:
            continue
        t0 = float(line["start"]); t1 = t0 + float(line["duration"])
        busy = any(a < t1 and b > t0 for a, b in m.walks) or any(s[0] < t1 and s[3] > t0 for s in m.squats) \
            or any(g.t0 < t1 and g.t1 > t0 for g in m.gestures)
        if not busy and t1 - t0 > 0.6:
            m.gesture("talk", t0, t1)
    return {"motions": motions, "grab_time": grab_time, "open_time": open_time,
            "sparkle_from": sparkle_from, "picker": picker}


def validate_motion(motions: dict, duration: float, fps: int = FPS) -> dict:
    """Physics check of a whole choreography, run on every story BEFORE rendering.

    Returns measured values and a list of violations (empty list = OK).
    """
    worst_slide = max((foot_slide(m, fps, duration) for m in motions.values()), default=0.0)
    min_gap = float("inf"); worst_speed = 0.0; worst_turn = 0.0
    ids = list(motions)
    step = 1.0 / fps
    prev = {}
    for i in range(int(duration * fps) + 1):
        t = i * step
        roots = {c: motions[c].root_at(t) for c in ids}
        for a in range(len(ids)):
            for b in range(a + 1, len(ids)):
                ra, rb = roots[ids[a]], roots[ids[b]]
                min_gap = min(min_gap, math.hypot(ra[0] - rb[0], ra[1] - rb[1]))
        for c, r in roots.items():
            if c in prev and not motions[c].near_cut(t, 2.0 * step):
                p = prev[c]
                sc = motions[c].scale
                worst_speed = max(worst_speed, math.hypot(r[0] - p[0], r[1] - p[1]) / step / sc)
                worst_turn = max(worst_turn, abs(wrap_angle(r[2] - p[2])) / step)
        prev = roots
    report = {"max_foot_slide_m": round(worst_slide, 4),
              "min_character_gap_m": round(min_gap, 3) if min_gap != float("inf") else None,
              "max_speed_mps": round(worst_speed, 3), "max_turn_rate_rad_s": round(worst_turn, 3)}
    violations = []
    if worst_slide > 0.005:
        violations.append(f"planted foot slid {worst_slide:.3f} m")
    if min_gap != float("inf") and min_gap < 0.45:
        violations.append(f"characters overlap (gap {min_gap:.2f} m)")
    if worst_speed > MAX_WALK_SPEED * 1.25:
        violations.append(f"moved at {worst_speed:.2f} m/s (faster than a walk)")
    if worst_turn > 9.0:
        violations.append(f"turned at {worst_turn:.1f} rad/s (a snap turn)")
    report["violations"] = violations
    report["passed"] = not violations
    return report


# ---------------------------------------------------------------------------
# Smoothness: no pops, twitches or jerks in any joint, checked before rendering
# ---------------------------------------------------------------------------
# Largest allowed frame-to-frame change of velocity (units/s^2) per channel group.
# Natural motion (walk cycles, gestures, breathing) stays well below these; a pop
# (a value that jumps between two frames) or a snapped pose goes far above.
SMOOTH_LIMITS = {"root": 7.0, "yaw": 35.0, "hips": 8.0, "spine": 40.0, "head": 25.0, "arms": 110.0, "feet": 60.0}


def _channels(s: dict) -> dict:
    out = {"root": [s["root"][0], s["root"][1]], "yaw": [s["root"][2]],
           "hips": [s["hip_drop"], s["hip_shift"]], "spine": list(s["spine"]), "head": list(s["head"]),
           "arms": [v for b in ("upper_arm.L", "upper_arm.R", "forearm.L", "forearm.R") for v in s[b]],
           "feet": [v for side in ("L", "R") for v in s["feet"][side][:3]]}
    return out


def smoothness_metrics(motions: dict, duration: float, fps: int = FPS) -> dict:
    """Worst acceleration (second difference x fps^2) per channel group, over all characters."""
    worst = {k: 0.0 for k in SMOOTH_LIMITS}
    where = {}
    n = int(duration * fps) + 1
    for cid, m in motions.items():
        hist = []
        for i in range(n):
            ch = _channels(m.sample(i / fps))
            hist.append(ch)
            if len(hist) < 3:
                continue
            a, b, c = hist[-3], hist[-2], hist[-1]
            if m.near_cut((i - 1) / fps, HIP_FILTER_S + 2.0 / fps):
                hist.pop(0)
                continue
            for g in worst:
                for va, vb, vc in zip(a[g], b[g], c[g]):
                    d1 = vb - va; d2 = vc - vb
                    if g == "yaw":
                        d1 = wrap_angle(d1); d2 = wrap_angle(d2)
                    acc = abs(d2 - d1) * fps * fps
                    if acc > worst[g]:
                        worst[g] = acc; where[g] = (cid, round((i - 1) / fps, 2))
            hist.pop(0)
    return {"worst": {k: round(v, 2) for k, v in worst.items()}, "where": where}


def validate_smoothness(motions: dict, duration: float, fps: int = FPS) -> dict:
    m = smoothness_metrics(motions, duration, fps)
    violations = [f"{g} popped ({v:.0f} units/s^2 at {m['where'][g][0]} t={m['where'][g][1]}s)"
                  for g, v in m["worst"].items() if v > SMOOTH_LIMITS[g]]
    return {"max_acceleration": m["worst"], "violations": violations}
