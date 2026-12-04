import json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from scene_planner import validate_story, build_render_plan, StoryValidationError
from asset_manager import scan_library
from groq_story import load_story_file
from render_engine import _missing_ranges, render_frames
from comfyui_refs import build_workflow

ROOT = Path(__file__).resolve().parent.parent

class Test3DPipeline(unittest.TestCase):
    def setUp(self):
        self.story = load_story_file(ROOT / "config" / "sample_story.json")

    def test_sample_story_valid(self):
        validate_story(self.story)

    def test_missing_frame_ranges(self):
        self.assertEqual(_missing_ranges({1, 2, 5}, 6), [(3, 4), (6, 6)])
        self.assertEqual(_missing_ranges(set(range(1, 7)), 6), [])

    def test_render_resume_skips_existing_frames(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / "frames").mkdir()
            plan = {"duration_seconds": 1, "video": {"fps": 30, "width": 1600, "height": 900}}
            (work / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            for i in range(1, 32):
                (work / "frames" / f"frame_{i:04d}.jpg").write_bytes(b"x")
            out = render_frames(work / "plan.json", work_dir=work)
            self.assertEqual(out, work / "frames")
            progress = json.loads((work / "render_progress.json").read_text(encoding="utf-8"))
            self.assertTrue(progress["complete"])

    def test_comfyui_workflow_shape(self):
        wf = build_workflow("a boy in a red hoodie", "model.safetensors")
        self.assertEqual(wf["4"]["inputs"]["ckpt_name"], "model.safetensors")
        self.assertIn("A-pose", wf["6"]["inputs"]["text"])
        self.assertEqual(wf["9"]["class_type"], "SaveImage")

    def test_unknown_character_rejected(self):
        bad = json.loads(json.dumps(self.story))
        bad["characters"][0]["id"] = "robot"
        with self.assertRaises(StoryValidationError):
            validate_story(bad)

    def test_new_character_with_spec_accepted(self):
        story = json.loads(json.dumps(self.story))
        old_id = story["characters"][0]["id"]
        story["characters"][0] = {"id": "zoya", "name": "Zoya", "personality": "brave inventor girl",
            "spec": {"age_group": "teen", "height": 1.7, "girl": True, "skin": [0.98, 0.72, 0.52],
                     "hair": [0.1, 0.05, 0.04], "hair_style": "long", "top": [0.2, 0.7, 0.4],
                     "bottom": [0.15, 0.3, 0.85], "shoes": [0.95, 0.95, 0.95],
                     "accessories": ["glasses"], "voice": "girl"}}
        for scene in story["scenes"]:
            for shot in scene["shots"]:
                for action in shot.get("actions", []):
                    if action.get("character") == old_id: action["character"] = "zoya"
            for line in scene.get("dialogue", []):
                if line.get("speaker") == old_id: line["speaker"] = "zoya"
        validate_story(story)
        plan = build_render_plan(story, settings={"video": {"fps": 30}})
        self.assertTrue(plan["shots"])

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
