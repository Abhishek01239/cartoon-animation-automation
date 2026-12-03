#!/usr/bin/env python3
"""Generate original starter assets for smoke tests and first runs.

These are deliberately simple, replaceable production placeholders: layered
character parts with pivots/anchors, expression overlays, mouth shapes,
backgrounds, objects and effects.  Uploaded assets with the same folder and
``character.json`` conventions replace them without code changes.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LIBRARY = PROJECT_ROOT / "assets" / "ANIMATION_LIBRARY"
OUTLINE = (35, 35, 48, 255)
CANVAS = {"width": 600, "height": 800}


def _save(image: Image.Image, path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return str(path.relative_to(PROJECT_ROOT))


def _blank(width: int, height: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    return image, ImageDraw.Draw(image)


def _gradient(width: int, height: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    image = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / max(1, height - 1)
        color = tuple(round(top[i] * (1 - t) + bottom[i] * t) for i in range(3)) + (255,)
        draw.line([(0, y), (width, y)], fill=color)
    return image


def draw_body(shirt: tuple[int, int, int, int], accent: tuple[int, int, int, int]) -> Image.Image:
    image, draw = _blank(240, 280)
    draw.rounded_rectangle((25, 25, 215, 250), radius=42, fill=shirt, outline=OUTLINE, width=7)
    draw.polygon([(85, 28), (155, 28), (120, 82)], fill=accent, outline=OUTLINE)
    draw.rectangle((35, 205, 205, 232), fill=accent, outline=OUTLINE, width=4)
    draw.ellipse((105, 212, 135, 228), fill=(255, 215, 90, 255), outline=OUTLINE, width=3)
    return image


def draw_head(skin: tuple[int, int, int, int], hair: tuple[int, int, int, int], style: str) -> Image.Image:
    image, draw = _blank(280, 280)
    if style == "cat":
        draw.polygon([(55, 78), (85, 18), (120, 72)], fill=hair, outline=OUTLINE)
        draw.polygon([(225, 78), (195, 18), (160, 72)], fill=hair, outline=OUTLINE)
    if style == "monster":
        draw.polygon([(58, 82), (38, 20), (102, 58)], fill=(255, 232, 150, 255), outline=OUTLINE)
        draw.polygon([(222, 82), (242, 20), (178, 58)], fill=(255, 232, 150, 255), outline=OUTLINE)
    draw.ellipse((30, 105, 62, 150), fill=skin, outline=OUTLINE, width=5)
    draw.ellipse((218, 105, 250, 150), fill=skin, outline=OUTLINE, width=5)
    draw.ellipse((38, 42, 242, 258), fill=skin, outline=OUTLINE, width=7)
    if style == "girl":
        draw.pieslice((28, 18, 252, 170), 180, 360, fill=hair, outline=OUTLINE, width=6)
        draw.rectangle((35, 105, 68, 245), fill=hair, outline=OUTLINE, width=5)
        draw.rectangle((212, 105, 245, 245), fill=hair, outline=OUTLINE, width=5)
        draw.ellipse((178, 28, 232, 66), fill=(255, 92, 145, 255), outline=OUTLINE, width=4)
        draw.ellipse((150, 28, 204, 66), fill=(255, 92, 145, 255), outline=OUTLINE, width=4)
    elif style == "villain":
        draw.rectangle((62, 8, 218, 58), fill=(42, 32, 72, 255), outline=OUTLINE, width=6)
        draw.rectangle((35, 52, 245, 78), fill=(42, 32, 72, 255), outline=OUTLINE, width=6)
        draw.rectangle((62, 42, 218, 58), fill=(150, 60, 190, 255))
    elif style == "ghost":
        for x in range(55, 235, 28):
            draw.polygon([(x, 70), (x + 14, 25), (x + 28, 70)], fill=hair, outline=OUTLINE)
    elif style == "cat":
        draw.arc((65, 35, 215, 120), 180, 360, fill=hair, width=18)
        draw.line([(70, 170), (25, 160)], fill=OUTLINE, width=4)
        draw.line([(70, 188), (28, 196)], fill=OUTLINE, width=4)
        draw.line([(210, 170), (255, 160)], fill=OUTLINE, width=4)
        draw.line([(210, 188), (252, 196)], fill=OUTLINE, width=4)
    else:
        draw.pieslice((30, 16, 250, 155), 180, 360, fill=hair, outline=OUTLINE, width=6)
        for x in (62, 105, 150, 195):
            draw.polygon([(x, 62), (x + 22, 18), (x + 42, 64)], fill=hair, outline=OUTLINE)
    draw.ellipse((62, 178, 92, 202), fill=(255, 150, 160, 110))
    draw.ellipse((188, 178, 218, 202), fill=(255, 150, 160, 110))
    return image


def draw_arm(sleeve: tuple[int, int, int, int], skin: tuple[int, int, int, int]) -> Image.Image:
    image, draw = _blank(80, 230)
    draw.rounded_rectangle((18, 8, 62, 118), radius=22, fill=sleeve, outline=OUTLINE, width=6)
    draw.rounded_rectangle((24, 105, 56, 205), radius=16, fill=skin, outline=OUTLINE, width=5)
    draw.ellipse((18, 190, 62, 224), fill=skin, outline=OUTLINE, width=5)
    return image


def draw_leg(pants: tuple[int, int, int, int], shoe: tuple[int, int, int, int]) -> Image.Image:
    image, draw = _blank(90, 230)
    draw.rounded_rectangle((22, 8, 68, 178), radius=18, fill=pants, outline=OUTLINE, width=6)
    draw.rounded_rectangle((12, 172, 84, 212), radius=16, fill=shoe, outline=OUTLINE, width=6)
    return image


def draw_expression(kind: str) -> Image.Image:
    image, draw = _blank(280, 180)
    eye_y = 92
    if kind == "happy":
        draw.arc((62, eye_y - 18, 112, eye_y + 28), 0, 180, fill=OUTLINE, width=8)
        draw.arc((168, eye_y - 18, 218, eye_y + 28), 0, 180, fill=OUTLINE, width=8)
        draw.arc((60, 35, 115, 75), 180, 330, fill=OUTLINE, width=7)
        draw.arc((165, 35, 220, 75), 210, 360, fill=OUTLINE, width=7)
    elif kind == "sad":
        draw.ellipse((72, eye_y, 102, eye_y + 34), fill=OUTLINE)
        draw.ellipse((178, eye_y, 208, eye_y + 34), fill=OUTLINE)
        draw.line([(58, 58), (112, 78)], fill=OUTLINE, width=8)
        draw.line([(222, 58), (168, 78)], fill=OUTLINE, width=8)
        draw.polygon([(96, 135), (108, 162), (84, 162)], fill=(90, 170, 255, 255), outline=OUTLINE)
    elif kind == "angry":
        draw.line([(55, 52), (118, 82)], fill=OUTLINE, width=10)
        draw.line([(225, 52), (162, 82)], fill=OUTLINE, width=10)
        draw.ellipse((74, eye_y + 4, 104, eye_y + 30), fill=OUTLINE)
        draw.ellipse((176, eye_y + 4, 206, eye_y + 30), fill=OUTLINE)
    elif kind == "scared":
        draw.ellipse((62, eye_y - 12, 112, eye_y + 42), fill=(255, 255, 255, 255), outline=OUTLINE, width=5)
        draw.ellipse((168, eye_y - 12, 218, eye_y + 42), fill=(255, 255, 255, 255), outline=OUTLINE, width=5)
        draw.ellipse((80, eye_y + 4, 96, eye_y + 24), fill=OUTLINE)
        draw.ellipse((186, eye_y + 4, 202, eye_y + 24), fill=OUTLINE)
        draw.arc((58, 22, 118, 66), 180, 340, fill=OUTLINE, width=7)
        draw.arc((162, 22, 222, 66), 200, 360, fill=OUTLINE, width=7)
        draw.polygon([(232, 55), (246, 88), (218, 88)], fill=(90, 170, 255, 255), outline=OUTLINE)
    elif kind == "surprised":
        draw.ellipse((64, eye_y - 16, 110, eye_y + 38), fill=(255, 255, 255, 255), outline=OUTLINE, width=5)
        draw.ellipse((170, eye_y - 16, 216, eye_y + 38), fill=(255, 255, 255, 255), outline=OUTLINE, width=5)
        draw.ellipse((80, eye_y, 95, eye_y + 20), fill=OUTLINE)
        draw.ellipse((186, eye_y, 201, eye_y + 20), fill=OUTLINE)
        draw.arc((60, 18, 116, 58), 180, 340, fill=OUTLINE, width=7)
        draw.arc((164, 18, 220, 58), 200, 360, fill=OUTLINE, width=7)
    else:  # neutral
        draw.ellipse((72, eye_y, 102, eye_y + 36), fill=OUTLINE)
        draw.ellipse((178, eye_y, 208, eye_y + 36), fill=OUTLINE)
        draw.ellipse((82, eye_y + 6, 92, eye_y + 16), fill=(255, 255, 255, 255))
        draw.ellipse((188, eye_y + 6, 198, eye_y + 16), fill=(255, 255, 255, 255))
        draw.arc((58, 42, 116, 80), 190, 335, fill=OUTLINE, width=7)
        draw.arc((164, 42, 222, 80), 205, 350, fill=OUTLINE, width=7)
    return image


def draw_mouth(kind: str) -> Image.Image:
    image, draw = _blank(100, 56)
    if kind == "closed":
        draw.arc((18, 8, 82, 42), 15, 165, fill=OUTLINE, width=6)
    elif kind == "small":
        draw.ellipse((34, 16, 66, 42), fill=(90, 35, 45, 255), outline=OUTLINE, width=4)
    elif kind == "open":
        draw.ellipse((24, 8, 76, 50), fill=(90, 35, 45, 255), outline=OUTLINE, width=5)
        draw.ellipse((38, 32, 62, 48), fill=(235, 105, 130, 255))
    elif kind == "wide":
        draw.pieslice((8, 2, 92, 58), 0, 180, fill=(90, 35, 45, 255), outline=OUTLINE, width=5)
        draw.rectangle((24, 12, 76, 24), fill=(255, 255, 255, 255))
        draw.ellipse((34, 34, 66, 52), fill=(235, 105, 130, 255))
    return image


def generate_character(folder: Path, spec: dict[str, Any]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    skin = spec["skin"]
    hair = spec["hair"]
    shirt = spec["shirt"]
    accent = spec["accent"]
    pants = spec["pants"]
    parts: dict[str, Any] = {}

    def add_part(name: str, image: Image.Image, pivot: list[int], anchor: list[int], z: float) -> None:
        path = folder / f"{name}.png"
        parts[name] = {"path": _save(image, path), "pivot": pivot, "anchor": anchor, "z": z, "width": image.width, "height": image.height}

    add_part("leg_left", draw_leg(pants, accent), [45, 18], [265, 555], 0.0)
    add_part("leg_right", draw_leg(pants, accent), [45, 18], [335, 555], 0.0)
    add_part("arm_left", draw_arm(shirt, skin), [40, 22], [205, 385], 0.2)
    add_part("body", draw_body(shirt, accent), [120, 140], [300, 430], 0.4)
    add_part("arm_right", draw_arm(shirt, skin), [40, 22], [395, 385], 0.6)
    add_part("head", draw_head(skin, hair, spec["style"]), [140, 140], [300, 235], 0.8)
    expressions: dict[str, str] = {}
    for expr in ["neutral", "happy", "sad", "angry", "scared", "surprised"]:
        key = f"expression_{expr}"
        add_part(key, draw_expression(expr), [140, 90], [300, 240], 1.0)
        expressions[expr] = key
    mouths: dict[str, str] = {}
    for mouth in ["closed", "small", "open", "wide"]:
        key = f"mouth_{mouth}"
        add_part(key, draw_mouth(mouth), [50, 28], [300, 302], 1.1)
        mouths[mouth] = key

    sidecar = {
        "id": spec["id"],
        "name": spec["name"],
        "category": spec["category"],
        "description": spec["description"],
        "tags": spec["tags"],
        "canvas": CANVAS,
        "parts": parts,
        "expressions": expressions,
        "mouths": mouths,
        "default_expression": "neutral",
        "height_world": 5.2,
    }
    (folder / "character.json").write_text(json.dumps(sidecar, indent=2, sort_keys=True), encoding="utf-8")


def draw_background(kind: str) -> Image.Image:
    width, height = 1080, 1920
    if kind == "forest":
        image = _gradient(width, height, (18, 34, 78), (44, 112, 82))
        draw = ImageDraw.Draw(image)
        draw.ellipse((790, 120, 940, 270), fill=(245, 238, 190, 255))
        for x in range(-80, width, 150):
            draw.polygon([(x, 1120), (x + 95, 520), (x + 190, 1120)], fill=(20, 82, 58, 255))
            draw.rectangle((x + 78, 1080, x + 112, 1320), fill=(84, 52, 32, 255))
        draw.rectangle((0, 1280, width, height), fill=(48, 128, 76, 255))
        draw.rectangle((330, 1390, 750, 1435), fill=(120, 76, 42, 255))
        draw.rectangle((360, 1435, 400, 1540), fill=(90, 54, 30, 255))
        draw.rectangle((680, 1435, 720, 1540), fill=(90, 54, 30, 255))
        return image
    if kind == "school":
        image = _gradient(width, height, (42, 54, 110), (120, 150, 190))
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 1450, width, height), fill=(92, 104, 116, 255))
        draw.rectangle((130, 520, 950, 1480), fill=(238, 196, 128, 255), outline=OUTLINE, width=8)
        draw.polygon([(90, 520), (540, 300), (990, 520)], fill=(150, 62, 62, 255), outline=OUTLINE)
        for x in (210, 410, 610):
            for y in (650, 900):
                draw.rectangle((x, y, x + 130, y + 150), fill=(150, 210, 240, 255), outline=OUTLINE, width=5)
        draw.rectangle((455, 1120, 625, 1480), fill=(92, 54, 34, 255), outline=OUTLINE, width=7)
        draw.ellipse((585, 1290, 610, 1315), fill=(255, 215, 90, 255))
        draw.rectangle((330, 420, 750, 490), fill=(255, 255, 255, 255), outline=OUTLINE, width=5)
        return image
    if kind == "fantasy":
        image = _gradient(width, height, (52, 24, 104), (255, 150, 190))
        draw = ImageDraw.Draw(image)
        rng = random.Random(7)
        for _ in range(130):
            x, y = rng.randrange(width), rng.randrange(1050)
            r = rng.randrange(2, 7)
            draw.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 220, 255))
        draw.arc((190, 430, 890, 1450), 180, 360, fill=(255, 220, 120, 255), width=42)
        draw.rectangle((190, 900, 245, 1500), fill=(255, 220, 120, 255))
        draw.rectangle((835, 900, 890, 1500), fill=(255, 220, 120, 255))
        draw.rectangle((0, 1500, width, height), fill=(88, 52, 140, 255))
        for x in (120, 880, 760):
            draw.polygon([(x, 1500), (x + 55, 1280), (x + 110, 1500)], fill=(120, 230, 255, 255), outline=OUTLINE)
        return image
    if kind == "bedroom":
        image = _gradient(width, height, (238, 205, 170), (210, 150, 130))
        draw = ImageDraw.Draw(image)
        draw.rectangle((620, 260, 940, 720), fill=(150, 210, 240, 255), outline=OUTLINE, width=8)
        draw.line([(780, 260), (780, 720)], fill=OUTLINE, width=6)
        draw.rectangle((90, 1220, 990, 1580), fill=(110, 150, 230, 255), outline=OUTLINE, width=7)
        draw.rectangle((130, 1130, 430, 1300), fill=(255, 255, 255, 255), outline=OUTLINE, width=6)
        draw.rectangle((0, 1580, width, height), fill=(150, 96, 62, 255))
        return image
    if kind == "city":
        image = _gradient(width, height, (70, 130, 210), (190, 220, 240))
        draw = ImageDraw.Draw(image)
        rng = random.Random(11)
        x = 0
        while x < width:
            w = rng.randrange(130, 230)
            h = rng.randrange(650, 1150)
            draw.rectangle((x, 1500 - h, x + w, 1500), fill=(90, 110, 150, 255), outline=OUTLINE, width=5)
            for wy in range(1500 - h + 60, 1420, 110):
                for wx in range(x + 25, x + w - 35, 55):
                    draw.rectangle((wx, wy, wx + 28, wy + 42), fill=(255, 232, 140, 255))
            x += w + 18
        draw.rectangle((0, 1500, width, height), fill=(70, 78, 92, 255))
        return image
    # house
    image = _gradient(width, height, (120, 190, 235), (210, 240, 210))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 1420, width, height), fill=(86, 170, 92, 255))
    draw.rectangle((220, 760, 860, 1430), fill=(255, 226, 170, 255), outline=OUTLINE, width=8)
    draw.polygon([(160, 760), (540, 430), (920, 760)], fill=(190, 70, 60, 255), outline=OUTLINE)
    draw.rectangle((470, 1050, 620, 1430), fill=(110, 66, 38, 255), outline=OUTLINE, width=7)
    draw.rectangle((290, 900, 420, 1030), fill=(150, 210, 240, 255), outline=OUTLINE, width=6)
    draw.rectangle((670, 900, 800, 1030), fill=(150, 210, 240, 255), outline=OUTLINE, width=6)
    return image


def draw_object(kind: str) -> Image.Image:
    if kind == "key":
        image, draw = _blank(260, 140)
        draw.ellipse((18, 25, 105, 112), outline=(255, 190, 40, 255), width=18)
        draw.line([(100, 68), (230, 68)], fill=(255, 190, 40, 255), width=18)
        draw.line([(190, 68), (190, 105)], fill=(255, 190, 40, 255), width=16)
        draw.line([(228, 68), (228, 112)], fill=(255, 190, 40, 255), width=16)
        return image
    if kind == "ball":
        image, draw = _blank(180, 180)
        draw.ellipse((12, 12, 168, 168), fill=(255, 92, 92, 255), outline=OUTLINE, width=7)
        draw.arc((35, 20, 150, 160), 80, 280, fill=(255, 255, 255, 255), width=10)
        return image
    image, draw = _blank(220, 340)
    draw.rectangle((25, 15, 195, 325), fill=(110, 66, 38, 255), outline=OUTLINE, width=8)
    draw.rectangle((55, 55, 165, 150), fill=(150, 210, 240, 255), outline=OUTLINE, width=5)
    draw.ellipse((155, 185, 180, 210), fill=(255, 215, 90, 255), outline=OUTLINE, width=4)
    return image


def draw_effect(kind: str) -> Image.Image:
    if kind == "sparkle":
        image, draw = _blank(220, 220)
        cx, cy = 110, 110
        points = []
        for i in range(16):
            angle = i * math.pi / 8
            radius = 95 if i % 2 == 0 else 34
            points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
        draw.polygon(points, fill=(255, 232, 120, 255), outline=(255, 170, 40, 255))
        return image
    if kind == "rain":
        image, draw = _blank(300, 300)
        for x in range(20, 300, 45):
            draw.line([(x, 20), (x - 25, 120)], fill=(130, 200, 255, 220), width=7)
            draw.line([(x + 15, 150), (x - 10, 250)], fill=(130, 200, 255, 180), width=6)
        return image
    image, draw = _blank(320, 180)
    for offset in (0, 38, 76):
        draw.arc((20 + offset, 25 + offset // 3, 300 - offset, 150 - offset // 4), 190, 350, fill=(210, 240, 255, 230), width=12)
    return image


def generate(library: Path = LIBRARY, force: bool = False) -> dict[str, Any]:
    if (library / "Characters" / "Boys" / "milo" / "character.json").exists() and not force:
        return {"generated": False, "reason": "starter assets already exist"}
    characters = [
        {"id": "milo", "name": "Milo", "category": "Boys", "folder": "Boys/milo", "style": "boy", "description": "Curious boy with a blue shirt and brown spiky hair", "tags": ["boy", "milo", "blue", "curious"], "skin": (255, 205, 165, 255), "hair": (105, 64, 32, 255), "shirt": (52, 132, 235, 255), "accent": (255, 190, 60, 255), "pants": (52, 72, 120, 255)},
        {"id": "nina", "name": "Nina", "category": "Girls", "folder": "Girls/nina", "style": "girl", "description": "Brave girl with a pink dress, dark hair and a bow", "tags": ["girl", "nina", "pink", "brave"], "skin": (255, 190, 150, 255), "hair": (38, 30, 42, 255), "shirt": (245, 105, 165, 255), "accent": (255, 220, 90, 255), "pants": (120, 70, 160, 255)},
        {"id": "baron", "name": "Baron", "category": "Villains", "folder": "Villains/baron", "style": "villain", "description": "Theatrical villain in a purple coat and tall hat", "tags": ["villain", "baron", "purple", "hat"], "skin": (238, 190, 150, 255), "hair": (30, 24, 40, 255), "shirt": (92, 48, 140, 255), "accent": (230, 180, 70, 255), "pants": (42, 36, 66, 255)},
        {"id": "luma", "name": "Luma", "category": "Ghosts", "folder": "Ghosts/luma", "style": "ghost", "description": "Friendly pale ghost who guards lost things", "tags": ["ghost", "luma", "friendly", "pale"], "skin": (235, 248, 255, 235), "hair": (190, 225, 255, 255), "shirt": (220, 240, 255, 220), "accent": (150, 210, 255, 255), "pants": (205, 235, 255, 210)},
        {"id": "grumb", "name": "Grumb", "category": "Monsters", "folder": "Monsters/grumb", "style": "monster", "description": "Gentle green monster with small horns", "tags": ["monster", "grumb", "green", "gentle"], "skin": (130, 215, 130, 255), "hair": (52, 140, 80, 255), "shirt": (240, 150, 60, 255), "accent": (255, 232, 150, 255), "pants": (70, 110, 70, 255)},
        {"id": "pip", "name": "Pip", "category": "Animals", "folder": "Animals/pip", "style": "cat", "description": "Orange cat sidekick with whiskers", "tags": ["animal", "cat", "pip", "orange"], "skin": (255, 180, 95, 255), "hair": (235, 130, 50, 255), "shirt": (255, 180, 95, 255), "accent": (255, 240, 180, 255), "pants": (235, 130, 50, 255)},
    ]
    for spec in characters:
        generate_character(library / "Characters" / spec["folder"], spec)

    backgrounds = {
        "Forests/forest_moon_bench.png": "forest",
        "Schools/school_door_night.png": "school",
        "Fantasy/fantasy_star_gate.png": "fantasy",
        "Bedrooms/bedroom_window.png": "bedroom",
        "Cities/city_street.png": "city",
        "Houses/house_garden.png": "house",
    }
    for rel, kind in backgrounds.items():
        _save(draw_background(kind), library / "Backgrounds" / rel)
    for kind in ["key", "ball", "door"]:
        _save(draw_object(kind), library / "Objects" / f"{kind}.png")
    for kind in ["sparkle", "rain", "whoosh"]:
        _save(draw_effect(kind), library / "Effects" / f"{kind}.png")

    # A small sprite sheet demonstrates the extractor without making the whole
    # pipeline depend on sprite sheets.
    sheet = Image.new("RGBA", (440, 220), (0, 0, 0, 0))
    sparkle = draw_effect("sparkle")
    sheet.alpha_composite(sparkle, (0, 0))
    sheet.alpha_composite(sparkle.resize((170, 170)), (245, 25))
    _save(sheet, library / "Effects" / "sparkle_sheet.png")
    return {"generated": True, "characters": [c["id"] for c in characters], "backgrounds": list(backgrounds)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate replaceable starter animation assets")
    parser.add_argument("--library", default=str(LIBRARY))
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--if-empty", action="store_true", help="Generate only when no character sidecar exists")
    args = parser.parse_args()
    library = Path(args.library)
    if args.if_empty and any(library.rglob("character.json")):
        print(json.dumps({"generated": False, "reason": "character assets already exist"}, indent=2))
        return 0
    print(json.dumps(generate(library, force=args.force), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
