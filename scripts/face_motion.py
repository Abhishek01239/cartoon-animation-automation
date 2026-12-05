#!/usr/bin/env python3
"""Facial animation planned in pure Python (no bpy): expressions, blinks and lip-sync.

All channels are continuous functions of time, sampled on every rendered frame,
so nothing pops, and every render chunk computes exactly the same values
(the blink pattern is seeded from the character id, never from Python's hash()).
"""
from __future__ import annotations
import math, random, zlib
from functools import lru_cache

FPS = 30
# emotion -> (brow raise m, brow tilt rad, resting mouth open, eye scale, smile -1..1)
EXPRESSIONS = {
    "neutral": (0.0, 0.0, 0.25, 1.0, 0.25), "happy": (0.012, 0.0, 0.45, 1.0, 0.8),
    "surprised": (0.035, 0.0, 1.0, 1.25, 0.0), "curious": (0.02, 0.35, 0.4, 1.05, 0.2),
    "excited": (0.03, 0.0, 0.8, 1.15, 0.9), "sad": (-0.015, -0.3, 0.15, 0.9, -0.6),
    "angry": (-0.02, 0.5, 0.3, 0.9, -0.4), "scared": (0.03, 0.2, 0.7, 1.2, -0.3),
}
EXPRESSION_BLEND = 0.3     # s to move from one expression to the next
BLINK_CLOSE, BLINK_HOLD, BLINK_OPEN = 0.06, 0.04, 0.11
LIP_IN = 0.08              # s to blend from rest into speech and back


def _smooth(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def stable_seed(key: str) -> int:
    return zlib.crc32(key.encode("utf-8"))


@lru_cache(maxsize=64)
def wav_envelope(path, bucket_s=1 / 30):
    """RMS loudness buckets (0..1) from a 16-bit PCM wav; None when unreadable."""
    if not path:
        return None
    try:
        import struct, wave
        with wave.open(str(path), "rb") as w:
            rate, width, ch, frames = w.getframerate(), w.getsampwidth(), w.getnchannels(), w.getnframes()
            raw = w.readframes(frames)
        if width != 2 or rate <= 0:
            return None
        samples = struct.unpack(f"<{len(raw) // 2}h", raw)[::max(1, ch)]
        per = max(1, int(rate * bucket_s))
        env = []
        for i in range(0, len(samples), per):
            chunk = samples[i:i + per]
            env.append((sum(v * v for v in chunk) / max(1, len(chunk))) ** 0.5 / 32768.0)
        peak = max(env) if env else 0.0
        return tuple(min(1.0, v / peak) if peak > 0 else 0.0 for v in env)
    except Exception:
        return None


def _viseme_width(text, frac):
    letters = [c.lower() for c in str(text) if c.isalpha()]
    if not letters:
        return 1.0
    pos = frac * len(letters)
    def w(ch):
        if ch in "mbp": return 0.6    # lips together
        if ch in "ouqw": return 0.72  # rounded
        if ch in "aei": return 1.12   # open vowels
        return 1.0
    i = min(len(letters) - 1, int(pos)); j = min(len(letters) - 1, i + 1)
    a = _smooth(pos - int(pos))       # glide between letters instead of switching
    return w(letters[i]) * (1 - a) + w(letters[j]) * a


class FacePlan:
    """Continuous facial channels for one character."""

    def __init__(self, cid: str, expression_events, lines, duration: float):
        self.duration = float(duration)
        ev = sorted(((float(t), e) for t, e in expression_events), key=lambda x: x[0])
        if not ev or ev[0][0] > 0:
            ev.insert(0, (0.0, "neutral"))
        self.events = ev
        self.lines = sorted(({"start": float(l["start"]), "duration": float(l["duration"]),
                              "text": l.get("text", ""), "file": l.get("file")} for l in lines),
                            key=lambda l: l["start"])
        rnd = random.Random(stable_seed(cid))
        blinks = []
        t = rnd.uniform(0.8, 2.5)
        while t < self.duration - 0.3:
            blinks.append(t)
            t += rnd.uniform(2.0, 5.0) if rnd.random() > 0.12 else 0.35   # sometimes a double blink
        # never blink right on top of an expression change: it reads as a twitch
        self.blinks = [b for b in blinks if all(abs(b - et) > 0.2 for et, _ in ev[1:])]
        # gaze: small, quick eye shifts (saccades) every 1-3 s, held in between
        self.gaze = [(0.0, 0.0, 0.0)]
        t = rnd.uniform(0.8, 2.0)
        while t < self.duration:
            self.gaze.append((t, rnd.uniform(-0.6, 0.6), rnd.uniform(-0.35, 0.3)))
            t += rnd.uniform(1.0, 3.0)

    def expression(self, t: float):
        prev = EXPRESSIONS["neutral"]; cur = EXPRESSIONS.get(self.events[0][1], prev); t_cur = -1e9
        for et, emo in self.events:
            if et > t:
                break
            prev_blend = _smooth((et - t_cur) / EXPRESSION_BLEND)    # where we were when this change started
            prev = tuple(p + (c - p) * prev_blend for p, c in zip(prev, cur))
            cur = EXPRESSIONS.get(emo, EXPRESSIONS["neutral"]); t_cur = et
        a = _smooth((t - t_cur) / EXPRESSION_BLEND)
        return tuple(p + (c - p) * a for p, c in zip(prev, cur))

    def blink(self, t: float) -> float:
        """0 = open, 1 = shut."""
        for b in self.blinks:
            if b - BLINK_CLOSE <= t <= b + BLINK_HOLD + BLINK_OPEN:
                if t < b:
                    return _smooth((t - (b - BLINK_CLOSE)) / BLINK_CLOSE)
                if t <= b + BLINK_HOLD:
                    return 1.0
                return 1.0 - _smooth((t - b - BLINK_HOLD) / BLINK_OPEN)
            if b > t + 1:
                break
        return 0.0

    def speech(self, t: float):
        """(weight 0..1, open amount, width) of talking at time t."""
        for ln in self.lines:
            s, d = ln["start"], ln["duration"]
            if not (s - LIP_IN <= t <= s + d + LIP_IN):
                continue
            weight = min(_smooth((t - (s - LIP_IN)) / LIP_IN), _smooth((s + d + LIP_IN - t) / LIP_IN))
            frac = max(0.0, min(1.0, (t - s) / d)) if d > 0 else 0.0
            env = wav_envelope(ln["file"])
            if env:
                x = frac * (len(env) - 1)
                vals = [env[max(0, min(len(env) - 1, int(x) + k))] for k in (-1, 0, 1, 2)]
                level = (vals[0] + 2 * vals[1] + 2 * vals[2] + vals[3]) / 6.0    # light low-pass: no chatter
            else:   # no audio file: soft syllable rhythm (~4.5 per second)
                level = 0.5 + 0.5 * math.sin(2 * math.pi * 4.5 * (t - s)) * (0.7 + 0.3 * math.sin(1.3 * (t - s)))
            return weight, 0.35 + 0.95 * level, _viseme_width(ln["text"], frac)
        return 0.0, 0.0, 1.0

    def look(self, t: float):
        prev = self.gaze[0]; cur = self.gaze[0]
        for g in self.gaze:
            if g[0] > t:
                break
            prev, cur = cur, g
        a = _smooth((t - cur[0]) / 0.09)          # a saccade takes about 90 ms
        return (prev[1] + (cur[1] - prev[1]) * a, prev[2] + (cur[2] - prev[2]) * a)

    def sample(self, t: float) -> dict:
        raise_, tilt, rest_mouth, eye_scale, smile = self.expression(t)
        w, talk_open, width = self.speech(t)
        rest = 0.35 + rest_mouth
        return {
            "brow_raise": raise_, "brow_tilt": tilt,
            "eye": eye_scale * (1.0 - 0.88 * self.blink(t)),
            "mouth_open": rest + (talk_open - rest) * w,
            "mouth_width": 1.0 + (width - 1.0) * w,
            "blink": self.blink(t), "eye_scale": eye_scale, "look": self.look(t), "smile": smile,
        }


def face_plans(characters, audio_timeline, duration, extra_events=None) -> dict:
    """One FacePlan per character from the dialogue (and extra (cid, t, emotion) events)."""
    events = {cid: [] for cid in characters}
    lines = {cid: [] for cid in characters}
    for line in (audio_timeline or {}).get("timeline", []):
        cid = line.get("speaker")
        if cid in events:
            events[cid].append((float(line["start"]), line.get("emotion", "neutral")))
            lines[cid].append(line)
    for cid, t, emo in extra_events or []:
        if cid in events:
            events[cid].append((float(t), emo))
    return {cid: FacePlan(cid, events[cid], lines[cid], duration) for cid in characters}
