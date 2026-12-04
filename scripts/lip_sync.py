#!/usr/bin/env python3
"""Dialogue timing helpers for the 3D pipeline (mouth movement is applied in
Blender from the measured audio timeline; see character_animation.lip_sync)."""
from __future__ import annotations
import subprocess
from pathlib import Path

def probe_duration(path: Path | str) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True)
    return float(out.stdout.strip())

def build_lip_sync(dialogue_manifest, fps: int = 30) -> dict:
    lines = dialogue_manifest.get("lines", dialogue_manifest) if isinstance(dialogue_manifest, dict) else dialogue_manifest
    return {"fps": fps, "lines": [{"speaker": l.get("speaker"), "start": l.get("start", l.get("start_seconds", 0)),
                                    "duration": l.get("duration", l.get("duration_seconds", 0))} for l in lines]}
