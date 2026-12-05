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
