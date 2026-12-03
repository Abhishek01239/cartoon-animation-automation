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


def draw_body(shirt: tuple[int, int, int, int], accent: tuple[int, int, int, int], pattern: str = "plain") -> Image.Image:
    image, draw = _blank(240, 280)
    draw.rounded_rectangle((25, 25, 215, 250), radius=42, fill=shirt, outline=OUTLINE, width=7)
    # Soft side shading keeps the flat vector style from looking unfinished.
    draw.rounded_rectangle((178, 38, 208, 238), radius=24, fill=(0, 0, 0, 28))
    draw.rounded_rectangle((34, 38, 58, 238), radius=20, fill=(255, 255, 255, 36))
    draw.polygon([(85, 28), (155, 28), (120, 82)], fill=accent, outline=OUTLINE)
    if pattern == "stripes":
        for y in (105, 135, 165):
            draw.line([(38, y), (202, y)], fill=accent, width=10)
    elif pattern == "star":
        cx, cy = 120, 140
        points = []
        for i in range(10):
            angle = -math.pi / 2 + i * math.pi / 5
            radius = 42 if i % 2 == 0 else 18
            points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
        draw.polygon(points, fill=accent, outline=OUTLINE)
    elif pattern == "heart":
        draw.ellipse((82, 105, 122, 145), fill=accent, outline=OUTLINE, width=4)
        draw.ellipse((118, 105, 158, 145), fill=accent, outline=OUTLINE, width=4)
        draw.polygon([(84, 128), (156, 128), (120, 178)], fill=accent, outline=OUTLINE)
    elif pattern == "pocket":
        draw.rounded_rectangle((88, 120, 152, 178), radius=12, fill=accent, outline=OUTLINE, width=5)
        draw.line([(88, 140), (152, 140)], fill=OUTLINE, width=4)
    elif pattern == "cape":
        draw.polygon([(35, 45), (70, 45), (52, 238), (24, 238)], fill=accent, outline=OUTLINE)
        draw.polygon([(205, 45), (170, 45), (188, 238), (216, 238)], fill=accent, outline=OUTLINE)
    draw.rectangle((35, 205, 205, 232), fill=accent, outline=OUTLINE, width=4)
    draw.ellipse((105, 212, 135, 228), fill=(255, 215, 90, 255), outline=OUTLINE, width=3)
    return image


def draw_head(skin: tuple[int, int, int, int], hair: tuple[int, int, int, int], style: str) -> Image.Image:
    image, draw = _blank(280, 280)
    if style in {"cat", "dog", "rabbit"}:
        draw.polygon([(55, 78), (85, 18), (120, 72)], fill=hair, outline=OUTLINE)
        draw.polygon([(225, 78), (195, 18), (160, 72)], fill=hair, outline=OUTLINE)
    if style == "rabbit":
        draw.ellipse((62, 2, 102, 92), fill=hair, outline=OUTLINE, width=5)
        draw.ellipse((178, 2, 218, 92), fill=hair, outline=OUTLINE, width=5)
        draw.ellipse((74, 18, 90, 72), fill=(255, 170, 200, 255))
        draw.ellipse((190, 18, 206, 72), fill=(255, 170, 200, 255))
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
    elif style in {"cat", "dog", "rabbit"}:
        draw.arc((65, 35, 215, 120), 180, 360, fill=hair, width=18)
        if style == "dog":
            draw.ellipse((38, 78, 76, 190), fill=hair, outline=OUTLINE, width=5)
            draw.ellipse((204, 78, 242, 190), fill=hair, outline=OUTLINE, width=5)
            draw.ellipse((118, 168, 162, 196), fill=(60, 45, 50, 255), outline=OUTLINE, width=4)
        else:
            draw.line([(70, 170), (25, 160)], fill=OUTLINE, width=4)
            draw.line([(70, 188), (28, 196)], fill=OUTLINE, width=4)
            draw.line([(210, 170), (255, 160)], fill=OUTLINE, width=4)
            draw.line([(210, 188), (252, 196)], fill=OUTLINE, width=4)
    elif style == "cap":
        draw.pieslice((30, 16, 250, 155), 180, 360, fill=hair, outline=OUTLINE, width=6)
        draw.rectangle((28, 78, 252, 104), fill=(230, 70, 70, 255), outline=OUTLINE, width=6)
        draw.ellipse((118, 20, 162, 48), fill=(230, 70, 70, 255), outline=OUTLINE, width=4)
    elif style == "bun":
        draw.pieslice((28, 18, 252, 170), 180, 360, fill=hair, outline=OUTLINE, width=6)
        draw.ellipse((108, 2, 172, 58), fill=hair, outline=OUTLINE, width=5)
        draw.ellipse((128, 14, 152, 38), fill=(255, 220, 90, 255), outline=OUTLINE, width=3)
        draw.rectangle((35, 105, 62, 225), fill=hair, outline=OUTLINE, width=5)
        draw.rectangle((218, 105, 245, 225), fill=hair, outline=OUTLINE, width=5)
    elif style == "robot":
        draw.rectangle((52, 34, 228, 250), fill=skin, outline=OUTLINE, width=7)
        draw.line([(140, 34), (140, 8)], fill=OUTLINE, width=6)
        draw.ellipse((128, 0, 152, 24), fill=(255, 90, 90, 255), outline=OUTLINE, width=4)
        draw.rectangle((70, 205, 210, 232), fill=hair, outline=OUTLINE, width=4)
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
    add_part("body", draw_body(shirt, accent, str(spec.get("pattern") or "plain")), [120, 140], [300, 430], 0.4)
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
    if kind == "forest_day":
        image = _gradient(width, height, (105, 190, 245), (190, 235, 190))
        draw = ImageDraw.Draw(image)
        draw.ellipse((820, 110, 970, 260), fill=(255, 226, 90, 255), outline=(240, 170, 40, 255), width=6)
        for cx, cy, s in [(180, 220, 90), (430, 170, 70), (700, 260, 80)]:
            draw.ellipse((cx - s, cy - s // 3, cx + s, cy + s // 3), fill=(255, 255, 255, 230))
            draw.ellipse((cx - s // 2, cy - s // 2, cx + s // 2, cy + s // 3), fill=(255, 255, 255, 230))
        for x in range(-60, width, 170):
            draw.polygon([(x, 1180), (x + 90, 620), (x + 180, 1180)], fill=(42, 145, 82, 255), outline=OUTLINE)
            draw.rectangle((x + 74, 1140, x + 106, 1340), fill=(105, 66, 38, 255))
        draw.rectangle((0, 1320, width, height), fill=(76, 178, 96, 255))
        draw.polygon([(430, 1920), (540, 1320), (650, 1320), (820, 1920)], fill=(210, 180, 120, 255))
        return image
    if kind == "school_classroom":
        image = _gradient(width, height, (245, 225, 180), (220, 180, 140))
        draw = ImageDraw.Draw(image)
        draw.rectangle((110, 300, 970, 850), fill=(58, 105, 82, 255), outline=OUTLINE, width=10)
        draw.rectangle((150, 340, 930, 810), fill=(72, 125, 96, 255))
        for y in (430, 540, 650):
            draw.line([(190, y), (760, y)], fill=(255, 255, 255, 210), width=8)
        draw.rectangle((0, 1450, width, height), fill=(150, 96, 62, 255))
        for x in (120, 430, 740):
            draw.rectangle((x, 1240, x + 220, 1360), fill=(170, 110, 66, 255), outline=OUTLINE, width=6)
            draw.rectangle((x + 25, 1360, x + 55, 1500), fill=(120, 76, 42, 255))
            draw.rectangle((x + 165, 1360, x + 195, 1500), fill=(120, 76, 42, 255))
        return image
    if kind == "school_playground":
        image = _gradient(width, height, (120, 200, 245), (220, 245, 220))
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 1400, width, height), fill=(92, 190, 105, 255))
        draw.rectangle((120, 520, 960, 1180), fill=(245, 205, 140, 255), outline=OUTLINE, width=8)
        draw.polygon([(80, 520), (540, 300), (1000, 520)], fill=(170, 75, 65, 255), outline=OUTLINE)
        draw.rectangle((460, 900, 620, 1180), fill=(100, 62, 38, 255), outline=OUTLINE, width=7)
        draw.line([(180, 1500), (180, 1120)], fill=OUTLINE, width=10)
        draw.line([(900, 1500), (900, 1120)], fill=OUTLINE, width=10)
        draw.line([(180, 1120), (900, 1120)], fill=OUTLINE, width=10)
        draw.line([(360, 1120), (360, 1320)], fill=OUTLINE, width=6)
        draw.line([(720, 1120), (720, 1320)], fill=OUTLINE, width=6)
        draw.rectangle((300, 1320, 420, 1360), fill=(230, 80, 80, 255), outline=OUTLINE, width=5)
        draw.rectangle((660, 1320, 780, 1360), fill=(80, 140, 240, 255), outline=OUTLINE, width=5)
        return image
    if kind == "city_night":
        image = _gradient(width, height, (20, 28, 80), (70, 80, 130))
        draw = ImageDraw.Draw(image)
        draw.ellipse((820, 110, 950, 240), fill=(245, 238, 190, 255))
        rng = random.Random(23)
        for _ in range(90):
            x, y = rng.randrange(width), rng.randrange(700)
            draw.ellipse((x, y, x + 4, y + 4), fill=(255, 255, 220, 255))
        x = 0
        while x < width:
            w = rng.randrange(140, 240)
            h = rng.randrange(700, 1200)
            draw.rectangle((x, 1500 - h, x + w, 1500), fill=(38, 48, 82, 255), outline=OUTLINE, width=5)
            for wy in range(1500 - h + 60, 1420, 105):
                for wx in range(x + 25, x + w - 35, 55):
                    if rng.random() > 0.35:
                        draw.rectangle((wx, wy, wx + 28, wy + 42), fill=(255, 220, 120, 255))
            x += w + 16
        draw.rectangle((0, 1500, width, height), fill=(42, 48, 66, 255))
        return image
    if kind == "city_park":
        image = _gradient(width, height, (130, 205, 250), (210, 245, 205))
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 1280, width, height), fill=(82, 185, 100, 255))
        draw.polygon([(360, 1920), (500, 1280), (610, 1280), (760, 1920)], fill=(205, 180, 125, 255))
        for x, y, s in [(180, 760, 150), (860, 720, 170), (540, 620, 120)]:
            draw.rectangle((x - 18, y + s, x + 18, y + s + 220), fill=(105, 66, 38, 255))
            draw.ellipse((x - s, y - s, x + s, y + s), fill=(54, 160, 86, 255), outline=OUTLINE, width=6)
        draw.rectangle((330, 1420, 750, 1470), fill=(130, 82, 48, 255), outline=OUTLINE, width=5)
        draw.rectangle((360, 1470, 400, 1580), fill=(95, 58, 34, 255))
        draw.rectangle((680, 1470, 720, 1580), fill=(95, 58, 34, 255))
        return image
    if kind == "house_kitchen":
        image = _gradient(width, height, (250, 230, 190), (225, 190, 150))
        draw = ImageDraw.Draw(image)
        draw.rectangle((80, 420, 1000, 760), fill=(180, 120, 80, 255), outline=OUTLINE, width=7)
        for x in (150, 380, 610):
            draw.rectangle((x, 470, x + 180, 700), fill=(205, 145, 95, 255), outline=OUTLINE, width=5)
        draw.rectangle((80, 980, 1000, 1250), fill=(240, 240, 235, 255), outline=OUTLINE, width=7)
        draw.rectangle((130, 1030, 420, 1200), fill=(70, 80, 95, 255), outline=OUTLINE, width=5)
        draw.rectangle((0, 1500, width, height), fill=(165, 110, 70, 255))
        draw.ellipse((650, 1080, 760, 1180), fill=(230, 80, 80, 255), outline=OUTLINE, width=5)
        return image
    if kind == "bedroom_night":
        image = _gradient(width, height, (45, 55, 110), (105, 90, 150))
        draw = ImageDraw.Draw(image)
        draw.rectangle((620, 240, 950, 730), fill=(25, 35, 85, 255), outline=OUTLINE, width=8)
        draw.ellipse((800, 300, 900, 400), fill=(245, 238, 190, 255))
        for x, y in [(680, 330), (730, 520), (860, 600), (690, 640)]:
            draw.ellipse((x, y, x + 8, y + 8), fill=(255, 255, 220, 255))
        draw.rectangle((90, 1220, 990, 1580), fill=(95, 120, 205, 255), outline=OUTLINE, width=7)
        draw.rectangle((130, 1130, 430, 1300), fill=(255, 255, 255, 255), outline=OUTLINE, width=6)
        draw.rectangle((0, 1580, width, height), fill=(90, 64, 80, 255))
        return image
    if kind == "fantasy_castle":
        image = _gradient(width, height, (90, 140, 230), (245, 190, 220))
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 1500, width, height), fill=(105, 175, 120, 255))
        draw.rectangle((250, 760, 830, 1500), fill=(225, 215, 245, 255), outline=OUTLINE, width=8)
        for x in (180, 760):
            draw.rectangle((x, 560, x + 140, 1500), fill=(235, 225, 250, 255), outline=OUTLINE, width=8)
            draw.polygon([(x - 20, 560), (x + 70, 380), (x + 160, 560)], fill=(150, 80, 190, 255), outline=OUTLINE)
        draw.polygon([(230, 760), (540, 520), (850, 760)], fill=(150, 80, 190, 255), outline=OUTLINE)
        draw.rectangle((470, 1160, 610, 1500), fill=(95, 58, 38, 255), outline=OUTLINE, width=7)
        for x in (330, 650):
            draw.rectangle((x, 900, x + 90, 1040), fill=(255, 230, 140, 255), outline=OUTLINE, width=5)
        return image
    if kind == "fantasy_cave":
        image = _gradient(width, height, (35, 30, 70), (80, 60, 120))
        draw = ImageDraw.Draw(image)
        for x in range(-40, width, 130):
            draw.polygon([(x, 0), (x + 65, 330), (x + 130, 0)], fill=(70, 62, 105, 255), outline=OUTLINE)
        draw.rectangle((0, 1520, width, height), fill=(55, 45, 85, 255))
        for x, h, color in [(160, 360, (120, 230, 255, 255)), (850, 430, (255, 150, 230, 255)), (520, 280, (170, 255, 190, 255))]:
            draw.polygon([(x, 1520), (x + 55, 1520 - h), (x + 110, 1520)], fill=color, outline=OUTLINE)
        draw.ellipse((430, 1050, 650, 1270), fill=(255, 230, 150, 70))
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
    if kind == "book":
        image, draw = _blank(260, 200)
        draw.rounded_rectangle((25, 25, 235, 175), radius=16, fill=(70, 130, 230, 255), outline=OUTLINE, width=7)
        draw.rectangle((45, 45, 215, 155), fill=(255, 250, 225, 255), outline=OUTLINE, width=4)
        draw.line([(130, 45), (130, 155)], fill=OUTLINE, width=5)
        for y in (75, 105, 135):
            draw.line([(62, y), (112, y)], fill=(120, 120, 130, 255), width=4)
            draw.line([(148, y), (198, y)], fill=(120, 120, 130, 255), width=4)
        return image
    if kind == "treasure_chest":
        image, draw = _blank(300, 220)
        draw.rounded_rectangle((25, 80, 275, 200), radius=18, fill=(130, 78, 42, 255), outline=OUTLINE, width=8)
        draw.pieslice((25, 15, 275, 150), 180, 360, fill=(160, 95, 50, 255), outline=OUTLINE, width=8)
        draw.rectangle((130, 80, 170, 200), fill=(255, 190, 60, 255), outline=OUTLINE, width=5)
        draw.ellipse((132, 118, 168, 154), fill=(255, 220, 90, 255), outline=OUTLINE, width=5)
        return image
    if kind == "balloon":
        image, draw = _blank(180, 300)
        draw.ellipse((25, 15, 155, 175), fill=(240, 80, 110, 255), outline=OUTLINE, width=7)
        draw.ellipse((55, 45, 90, 95), fill=(255, 255, 255, 90))
        draw.polygon([(82, 172), (98, 172), (90, 192)], fill=(190, 50, 80, 255), outline=OUTLINE)
        draw.line([(90, 192), (75, 290)], fill=OUTLINE, width=4)
        return image
    if kind == "umbrella":
        image, draw = _blank(300, 240)
        draw.pieslice((15, 20, 285, 190), 180, 360, fill=(80, 170, 255, 255), outline=OUTLINE, width=7)
        for x in (60, 115, 185, 240):
            draw.line([(150, 35), (x, 112)], fill=OUTLINE, width=4)
        draw.line([(150, 105), (150, 205)], fill=OUTLINE, width=8)
        draw.arc((150, 180, 205, 235), 0, 180, fill=OUTLINE, width=8)
        return image
    if kind == "magic_wand":
        image, draw = _blank(260, 180)
        draw.line([(35, 145), (185, 55)], fill=(120, 70, 35, 255), width=16)
        cx, cy = 205, 48
        points = []
        for i in range(10):
            angle = -math.pi / 2 + i * math.pi / 5
            radius = 42 if i % 2 == 0 else 18
            points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
        draw.polygon(points, fill=(255, 220, 90, 255), outline=OUTLINE)
        return image
    if kind == "backpack":
        image, draw = _blank(220, 260)
        draw.rounded_rectangle((35, 45, 185, 235), radius=36, fill=(240, 120, 70, 255), outline=OUTLINE, width=8)
        draw.rounded_rectangle((65, 120, 155, 205), radius=20, fill=(255, 190, 80, 255), outline=OUTLINE, width=5)
        draw.arc((70, 10, 150, 70), 180, 360, fill=OUTLINE, width=8)
        return image
    if kind == "clock":
        image, draw = _blank(220, 220)
        draw.ellipse((15, 15, 205, 205), fill=(255, 250, 225, 255), outline=OUTLINE, width=9)
        draw.line([(110, 110), (110, 55)], fill=OUTLINE, width=8)
        draw.line([(110, 110), (155, 130)], fill=OUTLINE, width=8)
        draw.ellipse((100, 100, 120, 120), fill=(230, 80, 80, 255))
        return image
    if kind == "potion":
        image, draw = _blank(180, 260)
        draw.rectangle((70, 20, 110, 55), fill=(160, 110, 70, 255), outline=OUTLINE, width=5)
        draw.rectangle((62, 50, 118, 105), fill=(190, 230, 255, 255), outline=OUTLINE, width=5)
        draw.ellipse((25, 95, 155, 245), fill=(150, 90, 230, 255), outline=OUTLINE, width=7)
        draw.ellipse((58, 135, 82, 160), fill=(255, 255, 255, 110))
        draw.ellipse((95, 175, 118, 198), fill=(255, 255, 255, 90))
        return image
    if kind == "map":
        image, draw = _blank(300, 210)
        draw.rounded_rectangle((20, 25, 280, 185), radius=14, fill=(245, 225, 170, 255), outline=OUTLINE, width=7)
        draw.line([(55, 150), (115, 95), (175, 125), (240, 60)], fill=(190, 80, 60, 255), width=7)
        draw.ellipse((228, 48, 254, 74), fill=(230, 60, 60, 255), outline=OUTLINE, width=4)
        draw.polygon([(60, 55), (90, 25), (120, 55)], fill=(80, 160, 90, 255), outline=OUTLINE)
        return image
    if kind == "lantern":
        image, draw = _blank(180, 260)
        draw.rectangle((45, 45, 135, 215), fill=(255, 220, 120, 255), outline=OUTLINE, width=8)
        draw.rectangle((60, 70, 120, 190), fill=(255, 245, 180, 255), outline=OUTLINE, width=4)
        draw.arc((55, 5, 125, 55), 180, 360, fill=OUTLINE, width=7)
        draw.rectangle((35, 215, 145, 238), fill=(90, 60, 40, 255), outline=OUTLINE, width=5)
        return image
    image, draw = _blank(220, 340)
    draw.rectangle((25, 15, 195, 325), fill=(110, 66, 38, 255), outline=OUTLINE, width=8)
    draw.rectangle((55, 55, 165, 150), fill=(150, 210, 240, 255), outline=OUTLINE, width=5)
    draw.ellipse((155, 185, 180, 210), fill=(255, 215, 90, 255), outline=OUTLINE, width=4)
    return image


def draw_vehicle(kind: str) -> Image.Image:
    if kind == "bicycle":
        image, draw = _blank(340, 220)
        draw.ellipse((25, 120, 115, 210), outline=OUTLINE, width=9)
        draw.ellipse((225, 120, 315, 210), outline=OUTLINE, width=9)
        draw.line([(70, 165), (150, 90), (270, 165), (150, 165), (70, 165)], fill=(230, 70, 80, 255), width=10)
        draw.line([(150, 90), (135, 65)], fill=OUTLINE, width=8)
        draw.line([(270, 165), (255, 80)], fill=OUTLINE, width=8)
        draw.line([(235, 80), (285, 80)], fill=OUTLINE, width=8)
        return image
    if kind == "car":
        image, draw = _blank(360, 210)
        draw.rounded_rectangle((25, 95, 335, 175), radius=28, fill=(70, 150, 240, 255), outline=OUTLINE, width=8)
        draw.polygon([(85, 98), (135, 45), (245, 45), (300, 98)], fill=(120, 190, 255, 255), outline=OUTLINE)
        draw.rectangle((150, 58, 190, 95), fill=(210, 240, 255, 255), outline=OUTLINE, width=4)
        draw.rectangle((205, 58, 245, 95), fill=(210, 240, 255, 255), outline=OUTLINE, width=4)
        for cx in (95, 270):
            draw.ellipse((cx - 32, 145, cx + 32, 209), fill=(40, 40, 50, 255), outline=OUTLINE, width=5)
            draw.ellipse((cx - 12, 165, cx + 12, 189), fill=(220, 220, 220, 255))
        return image
    if kind == "bus":
        image, draw = _blank(380, 240)
        draw.rounded_rectangle((25, 35, 355, 190), radius=24, fill=(255, 190, 60, 255), outline=OUTLINE, width=8)
        for x in (55, 125, 195, 265):
            draw.rectangle((x, 65, x + 52, 120), fill=(190, 230, 255, 255), outline=OUTLINE, width=4)
        for cx in (95, 285):
            draw.ellipse((cx - 30, 165, cx + 30, 225), fill=(40, 40, 50, 255), outline=OUTLINE, width=5)
        return image
    if kind == "rocket":
        image, draw = _blank(220, 340)
        draw.polygon([(110, 10), (165, 120), (150, 250), (70, 250), (55, 120)], fill=(240, 245, 255, 255), outline=OUTLINE)
        draw.ellipse((82, 105, 138, 165), fill=(120, 200, 255, 255), outline=OUTLINE, width=6)
        draw.polygon([(70, 220), (25, 285), (75, 285)], fill=(230, 80, 80, 255), outline=OUTLINE)
        draw.polygon([(150, 220), (195, 285), (145, 285)], fill=(230, 80, 80, 255), outline=OUTLINE)
        draw.polygon([(85, 285), (110, 335), (135, 285)], fill=(255, 170, 60, 255), outline=OUTLINE)
        return image
    image, draw = _blank(340, 220)
    draw.polygon([(35, 145), (305, 145), (260, 195), (80, 195)], fill=(150, 90, 55, 255), outline=OUTLINE)
    draw.line([(170, 145), (170, 35)], fill=OUTLINE, width=8)
    draw.polygon([(178, 40), (178, 135), (265, 135)], fill=(255, 255, 255, 255), outline=OUTLINE)
    draw.polygon([(162, 55), (162, 135), (95, 135)], fill=(255, 220, 120, 255), outline=OUTLINE)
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
    if kind == "hearts":
        image, draw = _blank(280, 220)
        for cx, cy, s in [(70, 80, 34), (150, 55, 26), (220, 105, 38), (120, 150, 24)]:
            draw.ellipse((cx - s, cy - s // 2, cx, cy + s // 2), fill=(255, 90, 140, 255), outline=OUTLINE, width=4)
            draw.ellipse((cx, cy - s // 2, cx + s, cy + s // 2), fill=(255, 90, 140, 255), outline=OUTLINE, width=4)
            draw.polygon([(cx - s + 4, cy + 8), (cx + s - 4, cy + 8), (cx, cy + s + 18)], fill=(255, 90, 140, 255), outline=OUTLINE)
        return image
    if kind == "stars":
        image, draw = _blank(300, 220)
        for cx, cy, r in [(70, 70, 34), (160, 45, 24), (235, 90, 40), (125, 150, 28), (220, 170, 22)]:
            points = []
            for i in range(10):
                angle = -math.pi / 2 + i * math.pi / 5
                radius = r if i % 2 == 0 else r * 0.45
                points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
            draw.polygon(points, fill=(255, 225, 100, 255), outline=(230, 160, 40, 255))
        return image
    if kind == "explosion":
        image, draw = _blank(300, 260)
        cx, cy = 150, 130
        points = []
        for i in range(24):
            angle = i * math.pi / 12
            radius = 118 if i % 2 == 0 else 62
            points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
        draw.polygon(points, fill=(255, 150, 50, 255), outline=(200, 70, 30, 255))
        draw.ellipse((105, 85, 195, 175), fill=(255, 220, 90, 255), outline=(230, 130, 40, 255), width=5)
        return image
    if kind == "smoke":
        image, draw = _blank(320, 220)
        for cx, cy, r in [(90, 130, 55), (150, 95, 70), (225, 125, 60), (170, 150, 75)]:
            draw.ellipse((cx - r, cy - r // 2, cx + r, cy + r // 2), fill=(190, 195, 205, 210), outline=(130, 135, 145, 255), width=4)
        return image
    if kind == "lightning":
        image, draw = _blank(180, 300)
        draw.polygon([(105, 10), (45, 150), (90, 150), (65, 290), (145, 125), (98, 125)], fill=(255, 225, 70, 255), outline=(220, 160, 30, 255))
        return image
    if kind == "snow":
        image, draw = _blank(300, 260)
        rng = random.Random(5)
        for _ in range(45):
            x, y = rng.randrange(15, 285), rng.randrange(15, 245)
            r = rng.randrange(4, 10)
            draw.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, 235), outline=(190, 220, 255, 255))
        return image
    if kind == "magic_circle":
        image, draw = _blank(320, 320)
        draw.ellipse((25, 25, 295, 295), outline=(160, 110, 255, 255), width=10)
        draw.ellipse((65, 65, 255, 255), outline=(255, 180, 240, 255), width=6)
        for i in range(8):
            angle = i * math.pi / 4
            x = 160 + 105 * math.cos(angle)
            y = 160 + 105 * math.sin(angle)
            draw.ellipse((x - 10, y - 10, x + 10, y + 10), fill=(255, 230, 140, 255), outline=OUTLINE, width=3)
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
        {"id": "arjun", "name": "Arjun", "category": "Boys", "folder": "Boys/arjun", "style": "boy", "pattern": "pocket", "description": "Kind boy in a green hoodie who loves maps", "tags": ["boy", "arjun", "green", "kind", "map"], "skin": (190, 130, 90, 255), "hair": (30, 24, 28, 255), "shirt": (60, 170, 95, 255), "accent": (255, 220, 90, 255), "pants": (70, 80, 120, 255)},
        {"id": "leo", "name": "Leo", "category": "Boys", "folder": "Boys/leo", "style": "cap", "pattern": "star", "description": "Sporty boy with a red cap and star shirt", "tags": ["boy", "leo", "cap", "sporty", "red"], "skin": (255, 205, 165, 255), "hair": (80, 48, 28, 255), "shirt": (245, 245, 245, 255), "accent": (230, 70, 70, 255), "pants": (45, 90, 160, 255)},
        {"id": "sara", "name": "Sara", "category": "Girls", "folder": "Girls/sara", "style": "bun", "pattern": "heart", "description": "Smart girl with a bun and purple heart dress", "tags": ["girl", "sara", "smart", "purple", "bun"], "skin": (205, 145, 105, 255), "hair": (45, 30, 35, 255), "shirt": (155, 95, 220, 255), "accent": (255, 120, 170, 255), "pants": (95, 65, 150, 255)},
        {"id": "mia", "name": "Mia", "category": "Girls", "folder": "Girls/mia", "style": "girl", "pattern": "stripes", "description": "Cheerful girl in a yellow striped top", "tags": ["girl", "mia", "cheerful", "yellow"], "skin": (255, 215, 180, 255), "hair": (150, 90, 45, 255), "shirt": (255, 205, 70, 255), "accent": (255, 120, 90, 255), "pants": (80, 150, 220, 255)},
        {"id": "vex", "name": "Vex", "category": "Villains", "folder": "Villains/vex", "style": "robot", "pattern": "cape", "description": "Sneaky robot villain with a cape and antenna", "tags": ["villain", "vex", "robot", "sneaky"], "skin": (190, 205, 220, 255), "hair": (70, 80, 100, 255), "shirt": (55, 60, 85, 255), "accent": (230, 70, 90, 255), "pants": (45, 50, 70, 255)},
        {"id": "boo", "name": "Boo", "category": "Ghosts", "folder": "Ghosts/boo", "style": "ghost", "pattern": "star", "description": "Tiny shy ghost with a star glow", "tags": ["ghost", "boo", "shy", "small"], "skin": (240, 250, 255, 230), "hair": (175, 215, 255, 255), "shirt": (225, 245, 255, 215), "accent": (255, 220, 100, 255), "pants": (205, 235, 255, 205)},
        {"id": "blob", "name": "Blob", "category": "Monsters", "folder": "Monsters/blob", "style": "monster", "pattern": "heart", "description": "Round purple monster who loves snacks", "tags": ["monster", "blob", "purple", "funny"], "skin": (190, 140, 240, 255), "hair": (110, 75, 180, 255), "shirt": (255, 170, 210, 255), "accent": (255, 235, 150, 255), "pants": (120, 85, 175, 255)},
        {"id": "bibo", "name": "Bibo", "category": "Animals", "folder": "Animals/bibo", "style": "dog", "pattern": "pocket", "description": "Loyal brown dog with floppy ears", "tags": ["animal", "dog", "bibo", "loyal", "brown"], "skin": (205, 150, 95, 255), "hair": (145, 90, 50, 255), "shirt": (205, 150, 95, 255), "accent": (255, 230, 170, 255), "pants": (145, 90, 50, 255)},
        {"id": "runa", "name": "Runa", "category": "Animals", "folder": "Animals/runa", "style": "rabbit", "pattern": "heart", "description": "Fast white rabbit with long ears", "tags": ["animal", "rabbit", "runa", "fast", "white"], "skin": (250, 250, 255, 255), "hair": (230, 235, 245, 255), "shirt": (250, 250, 255, 255), "accent": (255, 150, 190, 255), "pants": (225, 230, 245, 255)},
    ]
    for spec in characters:
        generate_character(library / "Characters" / spec["folder"], spec)

    backgrounds = {
        "Forests/forest_moon_bench.png": "forest",
        "Forests/forest_day_path.png": "forest_day",
        "Schools/school_door_night.png": "school",
        "Schools/school_classroom.png": "school_classroom",
        "Schools/school_playground.png": "school_playground",
        "Fantasy/fantasy_star_gate.png": "fantasy",
        "Fantasy/fantasy_castle.png": "fantasy_castle",
        "Fantasy/fantasy_crystal_cave.png": "fantasy_cave",
        "Bedrooms/bedroom_window.png": "bedroom",
        "Bedrooms/bedroom_night.png": "bedroom_night",
        "Cities/city_street.png": "city",
        "Cities/city_night.png": "city_night",
        "Cities/city_park.png": "city_park",
        "Houses/house_garden.png": "house",
        "Houses/house_kitchen.png": "house_kitchen",
    }
    for rel, kind in backgrounds.items():
        _save(draw_background(kind), library / "Backgrounds" / rel)
    for kind in ["key", "ball", "door", "book", "treasure_chest", "balloon", "umbrella", "magic_wand", "backpack", "clock", "potion", "map", "lantern"]:
        _save(draw_object(kind), library / "Objects" / f"{kind}.png")
    for kind in ["bicycle", "car", "bus", "rocket", "boat"]:
        _save(draw_vehicle(kind), library / "Vehicles" / f"{kind}.png")
    for kind in ["sparkle", "rain", "whoosh", "hearts", "stars", "explosion", "smoke", "lightning", "snow", "magic_circle"]:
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
