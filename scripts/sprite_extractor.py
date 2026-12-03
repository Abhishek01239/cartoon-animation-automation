#!/usr/bin/env python3
"""Split sprite sheets into individual transparent PNG assets.

Supported modes:
- grid: fixed rows/columns.
- manual: JSON list of crop boxes, for sheets automatic detection cannot read.
- auto: projection-gap detection over the alpha channel.  This only splits when
  transparent gutters separate sprites; it never assumes one image contains
  multiple assets.

Optional background removal converts pixels close to a sampled corner colour
to transparency.  Use it only for flat-colour source art.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Iterable

from PIL import Image


def remove_flat_background(image: Image.Image, tolerance: int = 28) -> Image.Image:
    rgba = image.convert("RGBA")
    pixels = rgba.load()
    width, height = rgba.size
    corners = [pixels[0, 0], pixels[width - 1, 0], pixels[0, height - 1], pixels[width - 1, height - 1]]
    bg = tuple(sum(c[i] for c in corners) // len(corners) for i in range(3))
    for y in range(height):
        for x in range(width):
            r, g, b, a = pixels[x, y]
            if abs(r - bg[0]) <= tolerance and abs(g - bg[1]) <= tolerance and abs(b - bg[2]) <= tolerance:
                pixels[x, y] = (r, g, b, 0)
    return rgba


def trim_alpha(image: Image.Image, padding: int = 2) -> Image.Image:
    rgba = image.convert("RGBA")
    bbox = rgba.getchannel("A").getbbox()
    if not bbox:
        return rgba
    left = max(0, bbox[0] - padding)
    upper = max(0, bbox[1] - padding)
    right = min(rgba.width, bbox[2] + padding)
    lower = min(rgba.height, bbox[3] + padding)
    return rgba.crop((left, upper, right, lower))


def split_grid(image: Image.Image, rows: int, cols: int) -> list[Image.Image]:
    if rows < 1 or cols < 1:
        raise ValueError("rows and cols must be positive")
    width, height = image.size
    frames: list[Image.Image] = []
    for row in range(rows):
        for col in range(cols):
            left = round(col * width / cols)
            upper = round(row * height / rows)
            right = round((col + 1) * width / cols)
            lower = round((row + 1) * height / rows)
            frames.append(image.crop((left, upper, right, lower)))
    return frames


def split_manual(image: Image.Image, boxes: Iterable[dict[str, int]]) -> list[Image.Image]:
    frames: list[Image.Image] = []
    for box in boxes:
        left = int(box["x"])
        upper = int(box["y"])
        right = left + int(box["width"])
        lower = upper + int(box["height"])
        frames.append(image.crop((left, upper, right, lower)))
    return frames


def _segments(flags: list[bool], min_gap: int = 3) -> list[tuple[int, int]]:
    segments: list[tuple[int, int]] = []
    start: int | None = None
    gap = 0
    for index, present in enumerate(flags):
        if present:
            if start is None:
                start = index
            gap = 0
        elif start is not None:
            gap += 1
            if gap >= min_gap:
                segments.append((start, index - gap + 1))
                start = None
                gap = 0
    if start is not None:
        segments.append((start, len(flags)))
    return [(a, b) for a, b in segments if b > a]


def split_auto(image: Image.Image, alpha_threshold: int = 8) -> list[Image.Image]:
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A")
    width, height = rgba.size
    pixels = alpha.load()
    col_present = [any(pixels[x, y] > alpha_threshold for y in range(height)) for x in range(width)]
    row_present = [any(pixels[x, y] > alpha_threshold for x in range(width)) for y in range(height)]
    cols = _segments(col_present)
    rows = _segments(row_present)
    if not cols or not rows:
        return []
    frames: list[Image.Image] = []
    for top, bottom in rows:
        for left, right in cols:
            crop = rgba.crop((left, top, right, bottom))
            if crop.getchannel("A").getbbox():
                frames.append(crop)
    return frames


def extract(
    source: Path,
    out_dir: Path,
    *,
    mode: str = "auto",
    rows: int = 1,
    cols: int = 1,
    manual_boxes: list[dict[str, int]] | None = None,
    remove_background: bool = False,
    trim: bool = True,
    prefix: str | None = None,
) -> list[Path]:
    image = Image.open(source).convert("RGBA")
    if remove_background:
        image = remove_flat_background(image)
    if mode == "grid":
        frames = split_grid(image, rows, cols)
    elif mode == "manual":
        if not manual_boxes:
            raise ValueError("manual mode requires crop boxes")
        frames = split_manual(image, manual_boxes)
    elif mode == "auto":
        frames = split_auto(image)
        if not frames:
            frames = [image]
    else:
        raise ValueError(f"Unknown extraction mode: {mode}")

    out_dir.mkdir(parents=True, exist_ok=True)
    stem = prefix or source.stem
    outputs: list[Path] = []
    for index, frame in enumerate(frames):
        if trim:
            frame = trim_alpha(frame)
        out = out_dir / f"{stem}_{index:03d}.png"
        frame.save(out)
        outputs.append(out)
    metadata = {
        "source": str(source),
        "mode": mode,
        "remove_background": remove_background,
        "frames": [str(p) for p in outputs],
    }
    (out_dir / f"{stem}_extraction.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return outputs


def main() -> int:
    parser = argparse.ArgumentParser(description="Split a sprite sheet into transparent PNG frames")
    parser.add_argument("source")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--mode", choices=["auto", "grid", "manual"], default="auto")
    parser.add_argument("--rows", type=int, default=1)
    parser.add_argument("--cols", type=int, default=1)
    parser.add_argument("--manual-json", help="JSON file containing a list of {x,y,width,height} boxes")
    parser.add_argument("--remove-background", action="store_true")
    parser.add_argument("--no-trim", action="store_true")
    parser.add_argument("--prefix")
    args = parser.parse_args()
    boxes = None
    if args.manual_json:
        boxes = json.loads(Path(args.manual_json).read_text(encoding="utf-8"))
    outputs = extract(
        Path(args.source),
        Path(args.out_dir),
        mode=args.mode,
        rows=args.rows,
        cols=args.cols,
        manual_boxes=boxes,
        remove_background=args.remove_background,
        trim=not args.no_trim,
        prefix=args.prefix,
    )
    print(json.dumps({"frames": [str(p) for p in outputs]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
