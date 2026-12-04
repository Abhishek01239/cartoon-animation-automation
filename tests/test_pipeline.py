import json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from scene_planner import validate_story, build_render_plan, StoryValidationError
from asset_manager import scan_library
from groq_story import load_story_file

ROOT = Path(__file__).resolve().parent.parent

class Test3DPipeline(unittest.TestCase):
    def setUp(self):
        self.story = load_story_file(ROOT / "config" / "sample_story.json")

    def test_sample_story_valid(self):
        validate_story(self.story)

    def test_unknown_character_rejected(self):
        bad = json.loads(json.dumps(self.story))
        bad["characters"][0]["id"] = "robot"
        with self.assertRaises(StoryValidationError):
            validate_story(bad)

    def test_plan_has_cameras_and_shots(self):
        plan = build_render_plan(self.story, settings={"video": {"fps": 30}})
        self.assertEqual(len(plan["shots"]), 6)
        for shot in plan["shots"]:
            self.assertIn("position", shot["camera"])
            self.assertIn("target", shot["camera"])
        self.assertEqual(plan["video"]["output_width"], 1920)

    def test_registry_ready(self):
        catalog = scan_library()
        self.assertEqual(catalog["errors"], [])
        self.assertIn("milo", catalog["characters"])
        self.assertIn("grandpa", catalog["characters"])
        self.assertIn("dog", catalog["characters"])
        self.assertIn("sunny_park", catalog["environments"])
        self.assertIn("schoolyard", catalog["environments"])

    def test_catalog_story_valid(self):
        story = load_story_file(ROOT / "config" / "catalog_story.json")
        plan = build_render_plan(story, settings={"video": {"fps": 30}})
        self.assertEqual(plan["story"]["scenes"][0]["environment"], "schoolyard")

    def test_no_2d_renderer_modules(self):
        self.assertFalse((ROOT / "scripts" / "sprite_extractor.py").exists())
        self.assertFalse((ROOT / "scripts" / "generate_starter_assets.py").exists())

if __name__ == "__main__":
    unittest.main()
