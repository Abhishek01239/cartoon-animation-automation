#!/usr/bin/env python3
"""Background music and sound effects for the 3D pipeline.

Music/SFX are synthesised locally (no downloads, no licence risk): a gentle
melodic loop, footsteps during walks and sparkles at story payoff beats taken
from the shot plan.
"""
from __future__ import annotations
import struct, wave
from pathlib import Path
from typing import Any
import numpy as np

def prepare_audio(plan: dict[str, Any], *, work_dir: Path | str, settings: dict | None = None,
                  allow_download: bool = True) -> dict[str, Any]:
    work_dir = Path(work_dir); audio_dir = work_dir / "audio"; audio_dir.mkdir(parents=True, exist_ok=True)
    duration = float(plan.get("duration_seconds") or 30)
    sr = 44100; n = int(sr * duration); t = np.arange(n) / sr
    music = np.zeros(n)
    notes = [261.6, 329.6, 392.0, 523.3, 392.0, 329.6, 293.7, 392.0]
    for i, f in enumerate(notes * 20):
        s = int(i * 0.75 * sr); e = min(n, s + int(0.7 * sr))
        if s >= n: break
        env = np.exp(-np.arange(e - s) / sr * 3)
        music[s:e] += 0.09 * np.sin(2 * np.pi * f * t[s:e]) * env + 0.03 * np.sin(2 * np.pi * f * 2 * t[s:e]) * env
    for i, f in enumerate([130.8, 98.0, 110.0, 98.0] * 20):
        s = int(i * 2.0 * sr); e = min(n, s + int(1.8 * sr))
        if s >= n: break
        music[s:e] += 0.06 * np.sin(2 * np.pi * f * t[s:e]) * np.exp(-np.arange(e - s) / sr * 1.2)
    sfx = np.zeros(n)
    sparkle_times = []
    for shot in plan.get("shots", []):
        for action in shot.get("actions", []):
            if action.get("action") in ("point", "unlock", "pick_up"):
                sparkle_times.append(float(shot["start"]) + 0.5)
            if action.get("action") == "walk":
                for base in np.arange(float(shot["start"]) + 0.3, float(shot["end"]), 0.55):
                    s = int(base * sr); e = min(n, s + int(0.08 * sr))
                    sfx[s:e] += 0.05 * np.sin(2 * np.pi * 90 * t[s:e]) * np.hanning(e - s)
    for base in sparkle_times:
        for k, f in enumerate([1568, 2093, 2637]):
            s = int((base + k * 0.15) * sr); e = min(n, s + int(0.4 * sr))
            if s < n:
                sfx[s:e] += 0.08 * np.sin(2 * np.pi * f * t[s:e]) * np.exp(-np.arange(e - s) / sr * 8)
    mix = np.clip(music + sfx, -1, 1)
    out = audio_dir / "music_sfx.wav"
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(struct.pack("<%dh" % len(mix), *(mix * 32767).astype(np.int16)))
    return {"music": str(out), "sfx": [], "source": "synthesised"}
