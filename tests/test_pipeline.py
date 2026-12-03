from __future__ import annotations

import json
import math
import os
import shutil
import sys
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from PIL import Image, ImageDraw  # noqa: E402

import asset_manager  # noqa: E402
import generate_starter_assets  # noqa: E402
import groq_story  # noqa: E402
import lip_sync  # noqa: E402
import scene_planner  # noqa: E402
import sound_engine  # noqa: E402
import sprite_extractor  # noqa: E402


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.test_library = PROJECT_ROOT / "temp" / "test_library"
        if cls.test_library.exists():
            shutil.rmtree(cls.test_library)
        generate_starter_assets.generate(cls.test_library, force=True)
        cls.catalog = asset_manager.scan_library(cls.test_library)
        cls.settings = json.loads((PROJECT_ROOT / "config" / "settings.json").read_text(encoding="utf-8"))

    def test_asset_catalogue_has_layered_characters(self) -> None:
        self.assertEqual(self.catalog["errors"], [])
        self.assertIn("milo", self.catalog["characters"])
        milo = self.catalog["characters"]["milo"]
        self.assertIn("arm_left", milo["parts"])
        self.assertIn("mouth_open", milo["parts"])
        self.assertIn("happy", milo["expressions"])

    def test_story_validation_and_plan_scaling(self) -> None:
        story = json.loads((PROJECT_ROOT / "config" / "sample_story.json").read_text(encoding="utf-8"))
        plan = scene_planner.build_render_plan(story, self.catalog, self.settings, target_duration=12)
        self.assertEqual([scene["id"] for scene in plan["scenes"]], ["scene_001", "scene_002", "scene_003"])
        self.assertAlmostEqual(plan["duration_seconds"], 11.5, places=2)
        self.assertEqual(plan["characters"]["milo"]["asset"]["id"], "milo")
        self.assertTrue(plan["scenes"][0]["background"]["path"].endswith(".png"))

    def test_sprite_extractor_grid(self) -> None:
        image = Image.new("RGBA", (40, 20), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rectangle((2, 2, 17, 17), fill=(255, 0, 0, 255))
        draw.rectangle((23, 2, 38, 17), fill=(0, 0, 255, 255))
        frames = sprite_extractor.split_grid(image, rows=1, cols=2)
        self.assertEqual(len(frames), 2)
        self.assertIsNotNone(frames[0].getchannel("A").getbbox())
        self.assertIsNotNone(frames[1].getchannel("A").getbbox())

    def test_openverse_licence_filter_and_generated_sfx(self) -> None:
        self.assertTrue(
            sound_engine.is_verified_openverse_result(
                {"license": "cc0", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/", "url": "https://example.invalid/a.wav"}
            )
        )
        self.assertFalse(
            sound_engine.is_verified_openverse_result(
                {"license": "by-nc", "license_url": "https://example.invalid/license", "url": "https://example.invalid/a.wav"}
            )
        )
        out = PROJECT_ROOT / "temp" / "test_boing.wav"
        meta = sound_engine.generate_sfx("boing", out)
        self.assertEqual(meta["source"], "generated_local")
        self.assertGreater(out.stat().st_size, 1000)

    def test_lip_sync_shapes(self) -> None:
        out = PROJECT_ROOT / "temp" / "test_lipsync.wav"
        sample_rate = 16000
        samples: list[int] = []
        for i in range(sample_rate):
            t = i / sample_rate
            value = 0 if t < 0.25 else int(18000 * math.sin(2 * math.pi * 220 * t))
            samples.append(value)
        with wave.open(str(out), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sample_rate)
            wav.writeframes(b"".join(int(s).to_bytes(2, "little", signed=True) for s in samples))
        timeline = lip_sync.mouth_timeline_for_audio(out, fps=30)
        shapes = {item["shape"] for item in timeline}
        self.assertIn("closed", shapes)
        self.assertTrue({"open", "wide"} & shapes)

    def test_groq_requires_key(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                groq_story.generate_story(genre="adventure", duration_seconds=60, catalog=self.catalog, settings=self.settings)


if __name__ == "__main__":
    unittest.main()
