#!/usr/bin/env python3
"""Optional signed Cloudinary upload for finished videos.

Credentials are read from environment variables only.  When they are absent,
the script reports ``skipped`` and exits successfully so GitHub Actions can
still publish the MP4 as a workflow artifact.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import requests


def upload_video(path: Path | str, *, public_id: str | None = None) -> dict[str, Any]:
    cloud_name = os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip()
    api_key = os.environ.get("CLOUDINARY_API_KEY", "").strip()
    api_secret = os.environ.get("CLOUDINARY_API_SECRET", "").strip()
    if not (cloud_name and api_key and api_secret):
        return {"uploaded": False, "skipped": True, "reason": "Cloudinary secrets are not configured"}
    video = Path(path)
    timestamp = int(time.time())
    params: dict[str, Any] = {"timestamp": timestamp}
    if public_id:
        params["public_id"] = public_id
    signature_base = "&".join(f"{key}={params[key]}" for key in sorted(params))
    signature = hashlib.sha1(f"{signature_base}{api_secret}".encode("utf-8")).hexdigest()
    data = {**params, "api_key": api_key, "signature": signature}
    url = f"https://api.cloudinary.com/v1_1/{cloud_name}/video/upload"
    with video.open("rb") as handle:
        response = requests.post(url, data=data, files={"file": handle}, timeout=600)
    if response.status_code >= 400:
        raise RuntimeError(f"Cloudinary upload failed with HTTP {response.status_code}: {response.text[:500]}")
    result = response.json()
    return {"uploaded": True, "skipped": False, "secure_url": result.get("secure_url"), "public_id": result.get("public_id"), "bytes": result.get("bytes")}


def main() -> int:
    parser = argparse.ArgumentParser(description="Upload a finished video to Cloudinary when configured")
    parser.add_argument("video")
    parser.add_argument("--public-id")
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    result = upload_video(args.video, public_id=args.public_id)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
