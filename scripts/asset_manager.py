#!/usr/bin/env python3
"""3D asset registry access (replaces the 2D sprite-library scanner).

The production library is now a registry of rigged 3D characters, environments
and props with explicit statuses. A reference image is never a finished model:
only READY_FOR_BLENDER assets may be used by the renderer.
"""
from __future__ import annotations
import json, re
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = PROJECT_ROOT / "assets" / "metadata" / "registry.json"

def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_") or "cartoon"

def load_registry(path: Path | str | None = None) -> dict[str, Any]:
    p = Path(path) if path else REGISTRY_PATH
    if p.is_dir():
        p = p / "metadata" / "registry.json"
    if not p.exists():
        return {"assets": []}
    return json.loads(p.read_text(encoding="utf-8"))

def scan_library(path: Path | str | None = None) -> dict[str, Any]:
    registry = load_registry(path)
    assets = registry.get("assets", [])
    ready = [a for a in assets if a.get("status") == "READY_FOR_BLENDER"]
    characters = sorted({a["character_id"] for a in ready if a.get("character_id")})
    environments = sorted({a["id"].replace("env_", "") for a in ready if a.get("kind") == "environment"})
    errors = []
    if not characters:
        errors.append("no characters yet: upload a character model to the private repo's Inbox/Characters/ "
                      "and let Build models finish")
    if not environments:
        errors.append("no READY_FOR_BLENDER environments in registry")
    return {"characters": characters, "environments": environments,
            "assets": assets, "errors": errors, "warnings": []}

def catalog_summary(catalog: dict[str, Any]) -> str:
    return (f"3D characters: {', '.join(catalog.get('characters', []))}; "
            f"environments: {', '.join(catalog.get('environments', []))}")
