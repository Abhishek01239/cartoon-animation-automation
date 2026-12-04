#!/usr/bin/env python3
"""Optional ComfyUI character-reference generation for cartoon-animation-automation.

ComfyUI generates 2D reference images only. A generated reference is NOT a
finished 3D model: it is saved under assets/references/generated/ and the
registry entry stays REFERENCE_GENERATED until a real 3D conversion, rigging
and animation QC pass. The adapter talks to an already-running ComfyUI server
(COMFYUI_URL, default http://127.0.0.1:8188); it does not install ComfyUI or
download models. Practical use needs a GPU-backed ComfyUI server; on CPU the
same workflow is very slow.
"""
from __future__ import annotations
import argparse, json, os, time, urllib.parse, urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

STYLE_SUFFIX = ("full body character reference sheet, front view, A-pose, "
                "premium Western 3D cartoon style, clean solid background, "
                "expressive face, consistent outfit, studio lighting")
NEGATIVE = "blurry, deformed hands, extra fingers, text, watermark, cropped, multiple characters"

def build_workflow(prompt: str, checkpoint: str, seed: int = 42,
                   width: int = 768, height: int = 1024) -> dict:
    """Minimal ComfyUI txt2img workflow (API format)."""
    return {
        "3": {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": 25, "cfg": 7.0, "sampler_name": "euler",
            "scheduler": "normal", "denoise": 1.0,
            "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0],
            "latent_image": ["5", 0]}},
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": checkpoint}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": f"{prompt}, {STYLE_SUFFIX}", "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE, "clip": ["4", 1]}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "char_ref", "images": ["8", 0]}},
    }

def _post_json(url: str, payload: dict, timeout: float = 30) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))

def _get_json(url: str, timeout: float = 30) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))

def generate_reference(character_id: str, prompt: str, *, server_url: str | None = None,
                       checkpoint: str | None = None, seed: int = 42,
                       poll_seconds: float = 5.0, max_wait_seconds: float = 1800) -> Path:
    server = (server_url or os.environ.get("COMFYUI_URL") or "http://127.0.0.1:8188").rstrip("/")
    ckpt = checkpoint or os.environ.get("COMFYUI_CHECKPOINT") or ""
    if not ckpt:
        raise RuntimeError("COMFYUI_CHECKPOINT is not set; name a checkpoint installed on the ComfyUI server")
    queued = _post_json(f"{server}/prompt", {"prompt": build_workflow(prompt, ckpt, seed=seed)})
    prompt_id = queued.get("prompt_id")
    if not prompt_id:
        raise RuntimeError(f"ComfyUI did not queue the workflow: {queued}")
    deadline = time.time() + max_wait_seconds
    while time.time() < deadline:
        history = _get_json(f"{server}/history/{prompt_id}")
        entry = history.get(prompt_id)
        if entry:
            for node in (entry.get("outputs") or {}).values():
                for image in node.get("images", []):
                    query = urllib.parse.urlencode({"filename": image["filename"],
                                                    "subfolder": image.get("subfolder", ""),
                                                    "type": image.get("type", "output")})
                    out_dir = PROJECT_ROOT / "assets" / "references" / "generated"
                    out_dir.mkdir(parents=True, exist_ok=True)
                    out = out_dir / f"{character_id}.png"
                    with urllib.request.urlopen(f"{server}/view?{query}", timeout=60) as resp:
                        out.write_bytes(resp.read())
                    return out
            if (entry.get("status") or {}).get("status_str") == "error":
                raise RuntimeError(f"ComfyUI generation failed: {entry.get('status')}")
        time.sleep(poll_seconds)
    raise RuntimeError("ComfyUI generation timed out")

def main() -> int:
    p = argparse.ArgumentParser(description="Generate a character reference image with ComfyUI")
    p.add_argument("--character", required=True)
    p.add_argument("--prompt", required=True)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()
    out = generate_reference(args.character, args.prompt, seed=args.seed)
    print(json.dumps({"character": args.character, "reference": str(out), "status": "REFERENCE_GENERATED"}))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
