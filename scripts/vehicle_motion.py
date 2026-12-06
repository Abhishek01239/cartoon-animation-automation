#!/usr/bin/env python3
"""How a vehicle prop (a car, bus, truck... built with wheels by tools/auto_asset.py) moves.

A story shot can carry {"vehicle": {"id": <prop id>, "move": "arrive" | "leave" | "pass"}}:
arrive drives in from off-screen left and brakes to a stop at its parking spot behind the
characters, leave pulls away to the right, pass drives straight past. The renderer
(scripts/blender_engine.py) samples state_at() every frame: position, distance travelled
(the wheels roll exactly that far: angle = distance / radius) and body_pitch(): the body dips
its nose when braking, squats when pulling away and rocks back on its springs after a stop.
No bpy here, so it is testable.
"""
from __future__ import annotations

MOVES = ("arrive", "leave", "pass")
OFF_LEFT, OFF_RIGHT = -18.0, 16.0          # well outside every camera of the stage (x -7.5..4)


def order_moves(moves: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
    """Keep only moves that make sense in order: a parked vehicle can leave, one that is away
    can arrive or pass. A vehicle whose first move is arrive starts away; otherwise it starts
    parked. Moves that start while the previous one is still driving are dropped."""
    out, away, busy_until = [], None, -1.0
    for t0, t1, mv in sorted(moves):
        if mv not in MOVES or t0 < busy_until:
            continue
        if away is None:
            away = mv in ("arrive", "pass")
        if (mv == "leave" and away) or (mv in ("arrive", "pass") and not away):
            continue
        out.append((t0, t1, mv))
        away = mv != "arrive"
        busy_until = t0 + drive_time(t1 - t0, mv)
    return out


def drive_time(shot_len: float, move: str) -> float:
    """Seconds the move takes: as long as the shot, kept to a believable speed."""
    lo, hi = (5.0, 8.0) if move == "pass" else (3.5, 5.5)   # a friendly 4-9 m/s, never a race
    return min(max(shot_len, lo), hi)


def plan_segments(moves: list[tuple[float, float, str]], park_x: float) -> list[tuple[float, float, float, float, str]]:
    """[(t0, t1, x0, x1, move)] for the ordered moves."""
    segs = []
    for t0, t1, mv in order_moves(moves):
        a, b = {"arrive": (OFF_LEFT, park_x), "leave": (park_x, OFF_RIGHT), "pass": (OFF_LEFT, OFF_RIGHT)}[mv]
        segs.append((t0, t0 + drive_time(t1 - t0, mv), a, b, mv))
    return segs


def _ease(u: float, move: str) -> float:
    if move == "arrive":
        return 1 - (1 - u) ** 2             # comes in at speed, brakes to a stop
    if move == "leave":
        return u * u                        # pulls away
    return u                                # passes at a steady speed


def _x(t: float, segs, start_x: float) -> float:
    x = start_x
    for t0, t1, a, b, mv in segs:
        if t < t0:
            return x
        if t <= t1:
            return a + (b - a) * _ease((t - t0) / (t1 - t0), mv)
        x = b
    return x


def state_at(t: float, segs, park_x: float, dt: float = 1 / 30) -> dict:
    """Position, distance driven so far, acceleration and whether it is on the stage at time t."""
    start_x = segs[0][2] if segs else park_x
    x = _x(t, segs, start_x)
    dist = 0.0
    for t0, t1, a, b, mv in segs:
        if t >= t1:
            dist += abs(b - a)
        elif t > t0:
            dist += abs(_x(t, [(t0, t1, a, b, mv)], a) - a)
    v0 = (_x(t, segs, start_x) - _x(t - dt, segs, start_x)) / dt
    v1 = (_x(t + dt, segs, start_x) - _x(t, segs, start_x)) / dt
    return {"x": x, "distance": dist, "speed": (v0 + v1) / 2, "accel": (v1 - v0) / dt,
            "visible": OFF_LEFT + 0.01 < x < OFF_RIGHT - 0.01}


PITCH_PER_ACCEL = 0.01        # radians of body pitch per m/s^2 (braking dips the nose)
PITCH_MAX = 0.05
SPRING_HZ, SPRING_DAMPING = 1.6, 0.35


def body_pitch(t: float, segs, park_x: float) -> float:
    """Body pitch on soft springs at time t: a damped spring chasing the pitch the acceleration
    asks for, simulated over the last two seconds (the same answer for any frame range)."""
    if not segs:
        return 0.0
    w = 2 * 3.141592653589793 * SPRING_HZ
    dt = 1 / 120
    th = vel = 0.0
    n = int(2.0 / dt)
    for i in range(n + 1):
        ti = t - 2.0 + i * dt
        st = state_at(ti, segs, park_x, dt=1 / 60)
        target = max(-PITCH_MAX, min(PITCH_MAX, PITCH_PER_ACCEL * -st["accel"])) if st["visible"] else 0.0
        acc = -w * w * (th - target) - 2 * SPRING_DAMPING * w * vel
        vel += acc * dt; th += vel * dt
    return max(-PITCH_MAX * 1.3, min(PITCH_MAX * 1.3, th))
