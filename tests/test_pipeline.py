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
import youtube_auth  # noqa: E402
import youtube_publisher  # noqa: E402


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

    def test_youtube_metadata_and_credentials(self) -> None:
        story = json.loads((PROJECT_ROOT / "config" / "sample_story.json").read_text(encoding="utf-8"))
        plan = scene_planner.build_render_plan(story, self.catalog, self.settings, target_duration=12)
        metadata = youtube_publisher.build_youtube_metadata(plan, self.settings, privacy_override="public", env={})
        self.assertEqual(metadata["status"]["privacyStatus"], "public")
        self.assertTrue(metadata["snippet"]["title"].endswith("#Shorts"))
        self.assertIn("adventure", metadata["snippet"]["tags"])
        self.assertEqual(metadata["snippet"]["categoryId"], "1")

        token = {"refresh_token": "refresh", "client_id": "client", "client_secret": "secret"}
        credentials = youtube_publisher.load_credentials({"YOUTUBE_TOKEN_JSON": json.dumps(token)})
        self.assertEqual(credentials["refresh_token"], "refresh")
        self.assertEqual(credentials["client_id"], "client")

    def test_youtube_resumable_upload_with_fake_session(self) -> None:
        class FakeResponse:
            def __init__(self, status_code, json_data=None, headers=None, text=""):
                self.status_code = status_code
                self._json = json_data or {}
                self.headers = headers or {}
                self.text = text

            def json(self):
                return self._json

        class FakeSession:
            def __init__(self):
                self.put_calls = 0

            def post(self, url, **kwargs):
                if url == youtube_publisher.TOKEN_URI:
                    return FakeResponse(200, {"access_token": "access-token"})
                return FakeResponse(200, {}, {"Location": "https://upload.example/session"})

            def put(self, url, **kwargs):
                self.put_calls += 1
                if self.put_calls == 1:
                    return FakeResponse(308, {}, {"Range": "bytes=0-3"})
                return FakeResponse(201, {"id": "video123"})

        video = PROJECT_ROOT / "temp" / "test_youtube_upload.mp4"
        video.write_bytes(b"123456789")
        story = json.loads((PROJECT_ROOT / "config" / "sample_story.json").read_text(encoding="utf-8"))
        plan = scene_planner.build_render_plan(story, self.catalog, self.settings, target_duration=12)
        env = {"YOUTUBE_TOKEN_JSON": json.dumps({"refresh_token": "r", "client_id": "c", "client_secret": "s"})}
        session = FakeSession()
        result = youtube_publisher.publish_video(video, plan=plan, settings=self.settings, session=session, env=env)
        self.assertEqual(result["video_id"], "video123")
        self.assertEqual(result["url"], "https://youtu.be/video123")

    def test_youtube_auth_url_and_code_extraction(self) -> None:
        url = youtube_auth.build_authorization_url("client-id")
        self.assertIn("youtube.upload", url)
        self.assertIn("yt-analytics.readonly", url)
        self.assertIn("access_type=offline", url)
        self.assertEqual(youtube_auth.extract_code("http://localhost:8080/?code=abc123&scope=x"), "abc123")
        self.assertEqual(youtube_auth.extract_code("plain-code"), "plain-code")

    def test_groq_requires_key(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                groq_story.generate_story(genre="adventure", duration_seconds=60, catalog=self.catalog, settings=self.settings)


if __name__ == "__main__":
    unittest.main()
