import json, os, subprocess, sys, unittest
from pathlib import Path
# The real cast starts empty (characters come from uploaded models): tests use a fixed test cast.
os.environ["CAST_FILE"] = str(Path(__file__).resolve().parent / "fixtures" / "cast.json")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from scene_planner import validate_story, build_render_plan, StoryValidationError
from asset_manager import scan_library
from groq_story import load_story_file
from render_engine import _missing_ranges, render_frames
from comfyui_refs import build_workflow
from render_engine import remove_partial_frames
from quality_control import dialogue_overflow, run_qc
from video_editor import build_captions_ass
import math, shutil, subprocess, tempfile

ROOT = Path(__file__).resolve().parent.parent

class Test3DPipeline(unittest.TestCase):
    def setUp(self):
        self.story = load_story_file(ROOT / "tests" / "fixtures" / "sample_story.json")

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
                (work / "frames" / f"frame_{i:04d}.jpg").write_bytes(b"\xff\xd8jpeg\xff\xd9")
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

    def test_invented_characters_rejected(self):
        """Every episode uses the recurring cast; the writer cannot invent new characters."""
        story = json.loads(json.dumps(self.story))
        story["characters"][0] = {"id": "zoya", "name": "Zoya", "spec": {"height": 1.7}}
        with self.assertRaises(StoryValidationError):
            validate_story(story)

    def test_cast_look_overrides_writer(self):
        story = json.loads(json.dumps(self.story))
        story["characters"][0]["name"] = "Somebody Else"
        story["characters"][0]["spec"] = {"top": [0, 0, 0]}
        out = validate_story(story)
        self.assertEqual(out["characters"][0]["name"], "Ben")
        self.assertNotIn("spec", out["characters"][0])

    def test_no_model_assets_in_public_repo(self):
        """3D models are private: never tracked here, and the cast only points into private_assets/."""
        import cast
        model_ext = (".blend", ".blend1", ".glb", ".gltf", ".fbx", ".obj", ".dae", ".3ds", ".max", ".ma", ".mb",
                     ".stl", ".ply", ".usd", ".usda", ".usdc", ".usdz", ".ms3d", ".wrl", ".vrm", ".rar", ".7z")
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
        leaked = [f for f in tracked if f.lower().endswith(model_ext)
                  or (f.lower().endswith(".zip") and f.startswith("assets/"))]
        self.assertEqual(leaked, [], "model files must stay in the private assets repo")
        for cid, path in cast.MODELS.items():
            self.assertTrue(path.startswith("private_assets/"), f"{cid}: {path} is not in private_assets/")

    def test_cast_is_consistent(self):
        import cast
        voices = json.loads((ROOT / "config" / "voices.json").read_text())
        for cid, c in cast.CHARACTERS.items():
            self.assertIn(c["voice"], voices, cid)
            self.assertTrue(1.0 <= c["look"]["height"] <= 2.1)
        registry = scan_library(ROOT / "tests" / "fixtures" / "registry.json")
        self.assertEqual(set(registry["characters"]), cast.ALL_IDS)

    def test_plan_has_cameras_and_shots(self):
        plan = build_render_plan(self.story, settings={"video": {"fps": 30}})
        self.assertEqual(len(plan["shots"]), 6)
        for shot in plan["shots"]:
            self.assertIn("position", shot["camera"])
            self.assertIn("target", shot["camera"])
        self.assertEqual(plan["video"]["output_width"], 1920)

    def test_registry_ready(self):
        catalog = scan_library(ROOT / "tests" / "fixtures" / "registry.json")
        self.assertEqual(catalog["errors"], [])
        self.assertIn("ben", catalog["characters"])
        self.assertIn("grandpa_bob", catalog["characters"])
        self.assertIn("dog", catalog["characters"])
        self.assertIn("sunny_park", catalog["environments"])
        self.assertIn("schoolyard", catalog["environments"])

    def test_catalog_story_valid(self):
        story = load_story_file(ROOT / "tests" / "fixtures" / "catalog_story.json")
        plan = build_render_plan(story, settings={"video": {"fps": 30}})
        self.assertEqual(plan["story"]["scenes"][0]["environment"], "schoolyard")

    def test_no_2d_renderer_modules(self):
        self.assertFalse((ROOT / "scripts" / "sprite_extractor.py").exists())
        self.assertFalse((ROOT / "scripts" / "generate_starter_assets.py").exists())

    def test_partial_frames_removed(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "frame_0001.jpg").write_bytes(b"\xff\xd8ok\xff\xd9")
            (d / "frame_0002.jpg").write_bytes(b"\xff\xd8cut-off")
            (d / "frame_0003.jpg").write_bytes(b"")
            self.assertEqual(sorted(remove_partial_frames(d)), ["frame_0002.jpg", "frame_0003.jpg"])
            self.assertTrue((d / "frame_0001.jpg").exists())

    def test_dialogue_overflow(self):
        fits = {"timeline": [{"start": 50.0, "duration": 9.0}]}
        late = {"timeline": [{"start": 55.0, "duration": 7.0}]}
        self.assertEqual(dialogue_overflow(fits, 60.0), 0.0)
        self.assertAlmostEqual(dialogue_overflow(late, 60.0), 2.3)
        self.assertEqual(dialogue_overflow(None, 60.0), 0.0)

    def test_plan_carries_loudness_target(self):
        plan = build_render_plan(self.story, settings={"video": {"fps": 30, "target_loudness_lufs": -14}})
        self.assertEqual(plan["video"]["target_loudness_lufs"], -14.0)

    def test_captions_escape_braces(self):
        plan = {"title": "The {Big} Day", "story": {"characters": [{"id": "a", "name": "Ann"}]}}
        ass = build_captions_ass(plan, {"timeline": [{"speaker": "a", "text": "hi {x}", "start": 1, "duration": 1}]}, 1080, 1920)
        self.assertIn("The Big Day", ass)
        self.assertIn("Ann: hi x", ass)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_qc_flags_silent_and_static_video(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "v.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=108x192:d=6:r=30",
                            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "6",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)], check=True)
            plan = {"duration_seconds": 6, "video": {"fps": 30, "output_width": 108, "output_height": 192}}
            report = run_qc(plan, final_video=out, audio_timeline={"timeline": []})
            self.assertTrue(report["resolution_ok"])
            self.assertTrue(report["duration_ok"])
            self.assertFalse(report["motion_ok"])
            self.assertFalse(report["audio_ok"])
            self.assertFalse(report["passed"])

    def test_pop_detector(self):
        from quality_control import find_pops
        smooth = [0.0] + [2.0 + 0.1 * (i % 5) for i in range(200)]
        self.assertEqual(find_pops(smooth, set())["pop_frames"], [])
        popped = list(smooth); popped[120] = 25.0          # e.g. a chunk seam that does not match
        self.assertEqual(find_pops(popped, set())["pop_frames"], [120])
        self.assertEqual(find_pops(popped, {120})["pop_frames"], [])   # a planned cut is fine
        frozen = list(smooth); frozen[50] = 0.0
        self.assertEqual(find_pops(frozen, set())["freeze_frames"], [50])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_combine_then_qc_passes_good_video(self):
        from video_editor import combine
        with tempfile.TemporaryDirectory() as td:
            work = Path(td); frames = work / "frames"; frames.mkdir()
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "nullsrc=s=90x160:r=30:d=6.04,format=rgb24,"
                            "geq=r='128+100*sin(2*PI*(X/40+T/2))':g='128+100*sin(2*PI*(Y/50+T/3))':b='128'",
                            "-q:v", "3", str(frames / "frame_%04d.jpg")], check=True)
            music, line = work / "music.wav", work / "line.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=220:d=6", str(music)], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=2", str(line)], check=True)
            plan = {"title": "Test", "duration_seconds": 6, "story": {"characters": []},
                    "video": {"fps": 30, "output_width": 108, "output_height": 192, "target_loudness_lufs": -16}}
            timeline = {"timeline": [{"speaker": "a", "text": "hello", "start": 1.0, "duration": 2.0, "file": str(line)}]}
            out = combine(plan, timeline, music, frames, work / "out" / "v.mp4")
            report = run_qc(plan, final_video=out, audio_timeline=timeline)
            self.assertTrue(report["passed"], report)

class TestPhysicsMotion(unittest.TestCase):
    """Rules every rendered video must obey: checked here and before each render."""

    def test_walk_keeps_planted_feet_still(self):
        import physics_motion as pm
        m = pm.Motion("a", (-6.0, 0.0), 0.0)
        m.walk(1.0, 6.0, [(-6.0, 0.0), (0.0, 0.5)])
        self.assertEqual(pm.foot_slide(m, until=10), 0.0)

    def test_walk_speed_is_capped(self):
        import physics_motion as pm
        m = pm.Motion("a", (-6.0, 0.0), 0.0)
        m.walk(0.0, 2.0, [(-6.0, 0.0), (3.0, 0.0)])   # 9 m in 2 s is impossible on foot
        rep = pm.validate_motion({"a": m}, 10.0)
        self.assertLessEqual(rep["max_speed_mps"], pm.MAX_WALK_SPEED * 1.25)
        self.assertTrue(rep["passed"], rep)

    def test_turns_are_eased_not_snapped(self):
        import physics_motion as pm
        m = pm.Motion("a", (0.0, 0.0), 0.0)
        end = m.turn_to(1.0, 3.0)
        self.assertGreater(end - 1.0, 0.5)
        self.assertTrue(pm.validate_motion({"a": m}, 5.0)["passed"])

    def test_hips_lower_so_legs_reach_their_feet(self):
        import physics_motion as pm
        m = pm.Motion("a", (-6.0, 0.0), 0.0)
        m.walk(0.0, 5.0, [(-6.0, 0.0), (-1.0, 0.0)])
        drops = [m.sample(t / 30)["hip_drop"] for t in range(30, 120)]
        self.assertGreater(max(drops), 0.02)       # dips at double support
        self.assertLess(max(drops), 0.15)

    def test_targets_keep_personal_space(self):
        import physics_motion as pm
        g = pm.separate_target((0.0, 0.0), [(0.1, 0.0)], [(3.1, 0.5, 0.85)])
        self.assertGreaterEqual(math.hypot(g[0] - 0.1, g[1]), pm.PERSONAL_SPACE - 1e-3)

    def test_sample_story_passes_physics_check(self):
        import main
        story = load_story_file(ROOT / "tests" / "fixtures" / "sample_story.json")
        plan = build_render_plan(story, settings={"video": {"fps": 30}}, target_duration=60.0)
        audio = {"timeline": [{"speaker": l["speaker"], "start": l["start"], "duration": 2.5}
                              for sc in plan["story"]["scenes"] for l in sc.get("dialogue", [])]}
        report = main.physics_check(plan, audio)
        self.assertTrue(report["passed"], report)

    def test_random_stories_obey_physics(self):
        import random
        import physics_motion as pm
        from scene_planner import START_POSITIONS
        for seed in range(12):
            r = random.Random(seed)
            ids = r.sample(["ben", "zoe", "mia", "grandpa_bob"], r.randint(2, 4))
            shots, t = [], 0.0
            while t < 60:
                d = min(60 - t, r.uniform(4, 12)); acts = []
                for c in r.sample(ids, r.randint(1, len(ids))):
                    k = r.choice(["walk", "walk", "talk", "point", "wave", "pick_up", "unlock", "look"])
                    a = {"character": c, "action": k}
                    if k == "walk":
                        a["to"] = [r.uniform(-6, 3), r.uniform(-1, 1.5)]
                    acts.append(a)
                shots.append({"start": t, "end": t + d, "actions": acts}); t += d
            audio = {"timeline": [{"speaker": r.choice(ids), "start": s, "duration": 2.0} for s in range(2, 56, 7)]}
            chor = pm.choreograph({"characters": [{"id": c} for c in ids]}, shots, audio,
                                  {c: __import__("cast").scale_of(c) for c in ids},
                                  {c: START_POSITIONS[c] for c in ids}, True)
            report = pm.validate_motion(chor["motions"], 60.0)
            self.assertTrue(report["passed"], (seed, report))
            smooth = pm.validate_smoothness(chor["motions"], 60.0)
            self.assertEqual(smooth["violations"], [], (seed, smooth))
            import camera_plan as cp
            for i, sh in enumerate(shots):
                sh["type"] = list(cp.FRAMING)[(seed + i) % len(cp.FRAMING)]
            cam = cp.validate_camera(cp.camera_track(shots, chor["motions"], 1080, 1920))
            self.assertEqual(cam["violations"], [], (seed, cam))

    def test_render_chunks_compute_identical_motion(self):
        """Every chunk is a separate process: poses must not depend on Python's hash seed."""
        code = ("import sys, json; sys.path.insert(0, 'scripts'); import main\n"
                "from scene_planner import build_render_plan; from groq_story import load_story_file\n"
                "import physics_motion as pm, cast\n"
                "story = load_story_file('tests/fixtures/sample_story.json')\n"
                "plan = build_render_plan(story, settings={'video': {'fps': 30}}, target_duration=60.0)\n"
                "ids = [c['id'] for c in story['characters'] if c['id'] != 'dog']\n"
                "ch = pm.choreograph(story, plan['shots'], {'timeline': []}, {c: cast.scale_of(c) for c in ids},"
                " dict(cast.START_POSITIONS), False)\n"
                "print(json.dumps([ch['motions'][c].sample(t / 30.0)['upper_arm.L'] + [ch['motions'][c].sample(t / 30.0)['hip_shift']]"
                " for c in ids for t in (119, 120, 121, 900)]))\n")
        outs = []
        for seed in ("1", "2"):
            env = dict(os.environ, PYTHONHASHSEED=seed)
            outs.append(subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                                       capture_output=True, text=True, check=True).stdout)
        self.assertEqual(outs[0], outs[1])

    def test_face_animation_is_smooth_and_natural(self):
        from face_motion import FacePlan
        lines = [{"start": 2.0, "duration": 2.0, "text": "Hello there Pepper", "emotion": "surprised"}]
        fp = FacePlan("ben", [(2.0, "surprised"), (6.0, "sad")], lines, 12.0)
        self.assertEqual(fp.blinks, FacePlan("ben", [(2.0, "surprised"), (6.0, "sad")], lines, 12.0).blinks)
        self.assertGreaterEqual(len(fp.blinks), 2)
        b = fp.blinks[0]
        self.assertLess(fp.sample(b)["eye"], 0.3)                     # shut at the blink...
        self.assertGreater(fp.sample(b + 0.25)["eye"], 0.85)          # ...open again within 0.25 s
        self.assertGreater(fp.sample(b - 0.2)["eye"], 0.85)           # and not slowly closing before it
        prev = None
        for i in range(0, 12 * 120):                                  # brows glide, never jump
            v = fp.sample(i / 120)["brow_raise"]
            if prev is not None:
                self.assertLess(abs(v - prev), 0.004)
            prev = v

if __name__ == "__main__":
    unittest.main()


class TestAssetCast(unittest.TestCase):
    """Stories cast only characters whose 3D models are in the library."""

    def _solo(self, cid):
        story = load_story_file(Path(__file__).resolve().parent / "fixtures" / "sample_story.json")
        story["characters"] = [{"id": cid}]
        for scene in story["scenes"]:
            for shot in scene["shots"]:
                shot["actions"] = [dict(a, character=cid) for a in shot.get("actions", [])
                                   if a.get("character") == cid or a.get("action") in ("talk", "idle", "look", "wave")]
            for line in scene.get("dialogue", []):
                line["speaker"] = cid
        return story

    def test_pool_is_models_on_disk(self):
        import cast
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(cast.model_ids(td), [])
            pool, why = cast.story_pool("models", td)
            self.assertEqual(set(pool), cast.ALL_IDS)       # nothing there: whole cast, with a warning
            self.assertIn("WARNING", why)
            cid, rel = next(iter(cast.MODELS.items()))
            (Path(td) / rel).parent.mkdir(parents=True)
            (Path(td) / rel).write_bytes(b"x")
            pool, why = cast.story_pool("models", td)
            self.assertEqual(pool, [cid])
            self.assertEqual(set(cast.story_pool("all", td)[0]), cast.ALL_IDS)

    def test_real_cast_is_only_uploaded_models(self):
        """config/cast.json holds no built-in characters: every one comes from an uploaded model,
        kept in the private repo (only the metadata is public)."""
        real = json.loads((ROOT / "config" / "cast.json").read_text(encoding="utf-8"))
        self.assertNotIn("pet", real)
        for c in real["characters"]:
            self.assertTrue(c["look"]["model"].startswith("private_assets/Characters/"), c["id"])
        reg = json.loads((ROOT / "assets" / "metadata" / "registry.json").read_text(encoding="utf-8"))
        for a in reg["assets"]:
            if a.get("kind") == "character":
                self.assertTrue(a["file"].startswith("private_assets/"), a["id"])

    def test_empty_cast_says_upload_a_model(self):
        with tempfile.TemporaryDirectory() as d:
            empty = Path(d) / "cast.json"
            real = json.loads((ROOT / "config" / "cast.json").read_text(encoding="utf-8"))
            real["characters"] = []
            empty.write_text(json.dumps(real))
            code = ("import os, sys; os.environ['CAST_FILE'] = sys.argv[1]; sys.path.insert(0, 'scripts'); "
                    "import cast; print(cast.story_pool('models')); print(sorted(cast.ALL_IDS))")
            out = subprocess.run([sys.executable, "-c", code, str(empty)], cwd=ROOT,
                                 capture_output=True, text=True, check=True).stdout
        self.assertIn("no characters yet", out)
        self.assertIn("[]", out.splitlines()[-1])

    def test_writer_sees_only_the_pool(self):
        import cast, groq_story
        cid = next(iter(cast.MODELS))
        others = cast.HUMAN_IDS - {cid}
        msgs = groq_story._messages("comedy", 60, {}, [], None, pool=[cid])
        system = msgs[0]["content"]
        self.assertIn("solo story", system)
        for o in others:
            self.assertNotIn(f"- {o}:", system)
        two = sorted(cast.HUMAN_IDS)[:2]
        self.assertIn("YOU choose", groq_story._messages("comedy", 60, {}, [], None, pool=two)[0]["content"])

    def test_story_outside_pool_is_rejected(self):
        story = load_story_file(Path(__file__).resolve().parent / "fixtures" / "sample_story.json")
        ids = [c["id"] for c in story["characters"]]
        with self.assertRaises(StoryValidationError):
            validate_story(json.loads(json.dumps(story)), allowed=ids[:1])
        validate_story(json.loads(json.dumps(story)), allowed=ids)

    def test_solo_model_story_plans_and_obeys_physics(self):
        import cast
        from main import physics_check
        cid = next(iter(cast.MODELS))
        story = validate_story(self._solo(cid), allowed=[cid])
        plan = build_render_plan(story, target_duration=60.0)
        timeline = {"timeline": [{"speaker": cid, "start": float(l["start"]), "duration": 2.0}
                                 for sc in story["scenes"] for l in sc.get("dialogue", [])]}
        report = physics_check(plan, timeline)
        self.assertTrue(report["passed"], report["violations"])


class TestCharacterProfile(unittest.TestCase):
    """New characters get a name/role from their model; named ones are never touched."""

    def test_only_placeholders_are_profiled(self):
        import character_profile as cp
        self.assertTrue(cp.needs_profile({"id": "cool_kid", "name": "Cool Kid", "role": cp.PLACEHOLDER_ROLE}))
        self.assertFalse(cp.needs_profile({"id": "cool_kid", "name": "Sam", "role": cp.PLACEHOLDER_ROLE}))
        self.assertFalse(cp.needs_profile({"id": "x", "name": "X", "role": cp.PLACEHOLDER_ROLE, "profiled_from": "m"}))
        for c in json.loads(cp.CAST_PATH.read_text())["characters"]:
            self.assertFalse(cp.needs_profile(c), c["id"])

    def test_profile_is_saved_and_cleaned(self):
        import character_profile as cp
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            cast = json.loads(cp.CAST_PATH.read_text())
            new = {"id": "boy", "name": "Boy", "age": 9, "role": cp.PLACEHOLDER_ROLE, "personality": "p",
                   "voice": "boy", "start": [-4, 0.9],
                   "look": dict(cast["characters"][0]["look"], model="private_assets/Characters/boy/boy.blend")}
            cast["characters"].append(new)
            (td / "cast.json").write_text(json.dumps(cast))
            (td / "private_assets/Characters/boy").mkdir(parents=True)
            (td / "private_assets/Characters/boy/boy.blend").write_bytes(b"x")
            (td / "private_assets/Characters/boy/boy_report.json").write_text(json.dumps(
                {"source": "cartoon Young Boy.blend", "pipeline": "rigged", "face": "shapekeys",
                 "checks": {"rig_height": 1.595, "parts": 9, "face_channels": ["jaw"]}}))
            seen = {}
            def fake_ask(facts, sheet, c):
                seen["facts"] = facts
                taken = cast["characters"][0]["name"]
                return {"name": taken, "age": 200, "role": "Ben's classmate who builds robots",
                        "personality": "Inventive and a bit shy.", "voice": "robot", "height_m": 5, "_from": "test"}
            old = (cp.CAST_PATH, cp.PRIVATE, cp.ask)
            cp.CAST_PATH, cp.PRIVATE, cp.ask = td / "cast.json", td / "private_assets", fake_ask
            try:
                cp.main()
            finally:
                cp.CAST_PATH, cp.PRIVATE, cp.ask = old
            out = next(c for c in json.loads((td / "cast.json").read_text())["characters"] if c["id"] == "boy")
            self.assertEqual(seen["facts"]["uploaded_file_name"], "cartoon Young Boy.blend")
            self.assertEqual(out["role"], "Ben's classmate who builds robots")
            self.assertEqual(out["name"], "Boy")              # a taken name is refused
            self.assertEqual(out["age"], 90)                  # clamped
            self.assertIn(out["voice"], cp.VOICES)
            self.assertLessEqual(out["look"]["height"], 1.95)
            self.assertTrue(out["profiled_from"])
            self.assertFalse(cp.needs_profile(out))          # never re-profiled


class TestOwnLibrary(unittest.TestCase):
    """Props and backgrounds from the private Inbox: listed here, models only in the private repo."""

    def _lib(self, td):
        import library
        td = Path(td)
        for rel in ("private_assets/Props/car/car.blend", "private_assets/Props/sofa/sofa.blend",
                    "private_assets/Backgrounds/room/room.blend"):
            (td / rel).parent.mkdir(parents=True, exist_ok=True); (td / rel).write_bytes(b"x")
        data = {"props": {
            "car": {"file": "private_assets/Props/car/car.blend", "built_height": 26.5, "height_m": 0.2,
                    "pickable": True, "description": "a red toy car"},
            "sofa": {"file": "private_assets/Props/sofa/sofa.blend", "built_height": 0.8, "height_m": 0.9,
                     "pickable": True},                         # too big to carry, whatever the answer said
            "gone": {"file": "private_assets/Props/gone/gone.blend", "pickable": True, "height_m": 0.1}},
            "backgrounds": {"room": {"file": "private_assets/Backgrounds/room/room.blend",
                                     "description": "a cozy room", "interior": True}}}
        return library.story_assets(td, data), data

    def test_story_assets_use_own_models_first(self):
        import library
        with tempfile.TemporaryDirectory() as td:
            a, data = self._lib(td)
            self.assertEqual(a["environments"], ["room"])
            self.assertEqual(a["objects"], ["car"])
            self.assertEqual(a["props"], ["car", "sofa"])              # "gone" has no model file here
            self.assertAlmostEqual(library.prop_scale(data["props"]["car"]), 0.2 / 26.5)
        empty = library.story_assets("/nonexistent", {"props": {}, "backgrounds": {}})
        self.assertIn("sunny_park", empty["environments"])
        self.assertIn("golden_key", empty["objects"])

    def test_validator_and_prompt_follow_the_library(self):
        import groq_story
        with tempfile.TemporaryDirectory() as td:
            a, _ = self._lib(td)
            story = load_story_file(Path(__file__).resolve().parent / "fixtures" / "sample_story.json")
            ids = [c["id"] for c in story["characters"]]
            bad = json.loads(json.dumps(story))
            with self.assertRaises(StoryValidationError):          # built-in park is not one of the sets
                validate_story(bad, allowed=ids, assets=a)
            good = json.loads(json.dumps(story))
            for sc in good["scenes"]:
                sc["environment"] = "room"; sc["props"] = ["sofa", "made_up"]
                for sh in sc["shots"]:
                    for act in sh.get("actions", []):
                        if act.get("action") == "pick_up":
                            act["object"] = "car"
            out = validate_story(good, allowed=ids, assets=a)
            self.assertEqual(out["scenes"][0]["props"], ["sofa"])
            system = groq_story._messages("comedy", 60, {}, [], None, pool=ids, assets=a)[0]["content"]
            self.assertIn("room (a cozy room)", system)
            self.assertIn("car (a red toy car)", system)
            self.assertIn("Set dressing", system)
            self.assertNotIn("golden_key", system)

    def test_inbox_ids_and_kinds(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import import_private_models as imp
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.assertEqual(imp.id_for(d / "cartoon_Young-Boy_v2.fbx", set()), "young_boy")
            self.assertEqual(imp.id_for(d / "ben.blend", {"ben"}), "ben")             # replaces Ben's model
            self.assertEqual(imp.id_for(d / "Toy Car.glb", {"toy_car"}), "toy_car")   # same name: replaced
            self.assertEqual(imp.id_for(d / "model.glb", set()), "character")
            old = imp.INBOX
            imp.INBOX = d / "Inbox"
            try:
                for rel in ("Characters/tom.glb", "Props/car.zip", "Backgrounds/room", "loose.fbx",
                            "Props/README.md", "Props/bad.fbx.error.txt"):
                    p = imp.INBOX / rel; p.parent.mkdir(parents=True, exist_ok=True)
                    p.mkdir() if "." not in p.name else p.write_bytes(b"x")
                got = sorted((k, p.name) for k, p in imp.items())
                self.assertEqual(got, [("background", "room"), ("character", "loose.fbx"),
                                       ("character", "tom.glb"), ("prop", "car.zip")])
            finally:
                imp.INBOX = old

    def test_library_points_only_at_private_files(self):
        import library
        for kind in ("props", "backgrounds"):
            for aid, e in library.load()[kind].items():
                self.assertTrue(e["file"].startswith("private_assets/"), aid)


class TestVehicles(unittest.TestCase):
    """Vehicle props (built with separate wheels) can arrive, leave or pass in a story."""

    def _assets(self):
        import library
        return {**library.story_assets("/nonexistent", {"props": {}, "backgrounds": {}}),
                "props": ["pony_car", "sofa"], "vehicles": ["pony_car"]}

    def test_moves_are_ordered_and_sensible(self):
        import vehicle_motion as vm
        # parked from the start: arriving first is impossible, leaving works, then it may come back
        self.assertEqual([m for *_t, m in vm.order_moves([(2, 5, "arrive"), (1, 4, "leave"), (9, 12, "arrive")])],
                         ["leave", "arrive"])
        # first move arrive: it starts away; a second arrive while parked is dropped
        self.assertEqual([m for *_t, m in vm.order_moves([(0, 3, "arrive"), (5, 8, "arrive"), (10, 13, "leave")])],
                         ["arrive", "leave"])
        self.assertEqual(vm.order_moves([(0, 3, "fly")]), [])

    def test_arrive_brakes_to_a_stop_and_wheels_roll_the_distance(self):
        import vehicle_motion as vm
        segs = vm.plan_segments([(4.0, 7.0, "arrive")], park_x=-1.5)
        before, mid, after = (vm.state_at(t, segs, -1.5) for t in (2.0, 5.0, 8.0))
        self.assertFalse(before["visible"]); self.assertEqual(before["distance"], 0.0)
        self.assertTrue(mid["visible"]); self.assertLess(mid["accel"], 0)          # braking
        self.assertAlmostEqual(after["x"], -1.5); self.assertAlmostEqual(after["speed"], 0.0)
        self.assertAlmostEqual(after["distance"], -1.5 - vm.OFF_LEFT)
        # smooth: no jump between frames
        xs = [vm.state_at(f / 30, segs, -1.5)["x"] for f in range(0, 300)]
        self.assertLess(max(abs(b - a) for a, b in zip(xs, xs[1:])), 0.5)

    def test_leave_pulls_away_and_disappears(self):
        import vehicle_motion as vm
        segs = vm.plan_segments([(10.0, 13.0, "leave")], park_x=0.6)
        self.assertTrue(vm.state_at(5.0, segs, 0.6)["visible"])
        self.assertAlmostEqual(vm.state_at(5.0, segs, 0.6)["x"], 0.6)
        self.assertGreater(vm.state_at(10.5, segs, 0.6)["accel"], 0)              # pulling away
        self.assertFalse(vm.state_at(20.0, segs, 0.6)["visible"])

    def test_story_vehicle_moves_are_validated(self):
        story = load_story_file(ROOT / "tests" / "fixtures" / "sample_story.json")
        story = json.loads(json.dumps(story))
        shots = story["scenes"][0]["shots"]
        shots[0]["vehicle"] = {"id": "pony_car", "move": "arrive"}
        shots[1]["vehicle"] = {"id": "sofa", "move": "pass"}                      # not a vehicle: dropped
        if len(shots) > 2:
            shots[2]["vehicle"] = {"id": "pony_car", "move": "fly"}               # unknown move: dropped
        a = self._assets()
        story["scenes"][0]["environment"] = a["environments"][0]
        out = validate_story(story, assets=a)
        sh = out["scenes"][0]["shots"]
        self.assertEqual(sh[0]["vehicle"], {"id": "pony_car", "move": "arrive"})
        self.assertNotIn("vehicle", sh[1])
        if len(sh) > 2:
            self.assertNotIn("vehicle", sh[2])
        self.assertIn("pony_car", out["scenes"][0]["props"])                     # the car is on the set

    def test_writer_is_told_about_vehicles(self):
        import groq_story
        system = groq_story._messages("comedy", 60, {}, [], None, pool=None, assets=self._assets())[0]["content"]
        self.assertIn("Vehicles (these props can drive): pony_car", system)
        self.assertIn('"move": "arrive"', system)

    def test_library_lists_vehicles(self):
        import library
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "private_assets/Props/pony_car/pony_car.blend"
            f.parent.mkdir(parents=True); f.write_bytes(b"x")
            data = {"props": {"pony_car": {"file": "private_assets/Props/pony_car/pony_car.blend", "vehicle": True,
                                           "wheel_radius": 0.21, "built_height": 1.34, "height_m": 1.4}},
                    "backgrounds": {}}
            a = library.story_assets(td, data)
            self.assertEqual(a["vehicles"], ["pony_car"])
            self.assertEqual(a["objects"], library.BUILT_IN_OBJECTS)                  # far too big to carry


class TestVehicleSprings(unittest.TestCase):
    def test_body_pitch_is_smooth_and_settles(self):
        import vehicle_motion as vm
        segs = vm.plan_segments([(2.0, 6.0, "arrive")], park_x=-1.5)
        stop = segs[0][1]
        ps = [vm.body_pitch(f / 30, segs, -1.5) for f in range(0, 30 * 12)]
        self.assertLess(max(abs(b - a) for a, b in zip(ps, ps[1:])), 0.01)       # no pops between frames
        self.assertGreater(max(ps[int(2.5 * 30):int(stop * 30)]), 0.01)          # nose dips while braking
        self.assertLess(abs(ps[-1]), 0.002)                                      # settled when parked


class TestGroqModelChoice(unittest.TestCase):
    def test_models_come_from_what_the_key_can_use(self):
        import character_profile as cp
        old = cp._MODELS
        try:
            cp._MODELS = ["openai/gpt-oss-120b", "whisper-large-v3", "meta-llama/llama-4-scout-17b-16e-instruct",
                          "meta-llama/llama-guard-4-12b"]
            self.assertEqual(cp.vision_models(), ["meta-llama/llama-4-scout-17b-16e-instruct"])
            self.assertEqual(cp.text_model(), "openai/gpt-oss-120b")
            cp._MODELS = ["qwen/qwen3-32b", "openai/gpt-oss-20b"]
            self.assertEqual(cp.vision_models(), [])
            self.assertEqual(cp.text_model(), "openai/gpt-oss-20b")     # the configured model is gone: any chat model
        finally:
            cp._MODELS = old


class TestPaintedFace(unittest.TestCase):
    """Painted-face detection (tools/painted_face.detect) on a synthetic front view."""

    def _face(self, mouth=True):
        import numpy as np
        G = 220
        ys = np.linspace(-1, 1, G); zs = np.linspace(0, 2, G)
        Y, Z = np.meshgrid(ys, zs)
        rgb = np.full((G, G, 3), np.nan); depth = np.full((G, G), np.nan)
        head = Y ** 2 + (Z - 1.0) ** 2 < 0.9 ** 2
        rgb[head] = (0.25, 0.14, 0.08)                         # dark hair all round
        depth[head] = 0.5 - 0.3 * (Y[head] ** 2)
        face = (Y / 0.7) ** 2 + ((Z - 0.95) / 0.75) ** 2 < 1
        rgb[face] = (0.85, 0.62, 0.48); depth[face] = 0.8 - 0.2 * (Y[face] ** 2)
        for ey in (-0.3, 0.3):
            white = ((Y - ey) / 0.16) ** 2 + ((Z - 1.15) / 0.11) ** 2 < 1
            rgb[white] = (0.95, 0.95, 0.95)
            iris = (Y - ey) ** 2 + (Z - 1.14) ** 2 < 0.085 ** 2
            rgb[iris] = (0.08, 0.04, 0.02)
        if mouth:
            line = (np.abs(Y) < 0.13) & (np.abs(Z - (0.72 + 0.4 * Y ** 2)) < 0.012)
            rgb[line] = (0.55, 0.25, 0.22)
        return rgb, depth, ys, zs

    def test_finds_eyes_and_mouth(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import painted_face as pf
        info = pf.detect(*self._face())
        self.assertIsNotNone(info)
        (l, r) = info["eyes"]
        self.assertAlmostEqual(l["y"], -0.3, delta=0.04); self.assertAlmostEqual(r["y"], 0.3, delta=0.04)
        self.assertAlmostEqual(l["z"], 1.15, delta=0.04)
        self.assertAlmostEqual(l["ry"], 0.16, delta=0.04)          # grown out to the eye white
        self.assertTrue(info["mouth"]["found"])
        self.assertAlmostEqual(info["mouth"]["z"], 0.72, delta=0.04)
        self.assertAlmostEqual(info["mouth"]["y"], 0.0, delta=0.04)

    def test_no_painted_mouth_falls_back_to_proportion(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import painted_face as pf
        info = pf.detect(*self._face(mouth=False))
        self.assertFalse(info["mouth"]["found"])
        self.assertLess(info["mouth"]["z"], 1.0)

    def test_blank_head_has_no_face(self):
        import numpy as np
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import painted_face as pf
        rgb, depth, ys, zs = self._face(mouth=False)
        rgb[~np.isnan(depth)] = (0.85, 0.62, 0.48)
        self.assertIsNone(pf.detect(rgb, depth, ys, zs))


class TestSceneChanges(unittest.TestCase):
    """Stories that move between places: walk out, fade, walk in at the new place."""

    @staticmethod
    def _story(seed, ids, places):
        import random
        r = random.Random(seed)
        shots, t, env = [], 0.0, places[0]
        while t < 60:
            d = min(60 - t, r.uniform(4, 12)); acts = []
            if r.random() < 0.35:
                env = r.choice([e for e in places if e != env])
            for c in r.sample(ids, r.randint(1, len(ids))):
                k = r.choice(["walk", "walk", "talk", "point", "wave", "pick_up", "look"])
                a = {"character": c, "action": k}
                if k == "walk":
                    a["to"] = [r.uniform(-6, 3), r.uniform(-1, 1.5)]
                acts.append(a)
            shots.append({"start": t, "end": t + d, "actions": acts, "environment": env}); t += d
        return shots

    def _run(self, shots, ids):
        import physics_motion as pm, cast
        return pm.choreograph({"characters": [{"id": c} for c in ids]}, shots, {"timeline": []},
                              {c: cast.scale_of(c) for c in ids},
                              {c: cast.START_POSITIONS.get(c, (-5 + 2 * i, 0.3)) for i, c in enumerate(ids)}, False)

    def test_walk_out_fade_and_walk_in(self):
        import physics_motion as pm
        ids = ["rosie", "nick"]
        shots = [{"start": 0, "end": 10, "actions": [{"character": "rosie", "action": "talk"}], "environment": "street"},
                 {"start": 10, "end": 20, "actions": [{"character": "nick", "action": "talk"}], "environment": "room"}]
        self.assertEqual(pm.scene_changes(shots), [10.0])
        m = self._run(shots, ids)["motions"]
        for c in ids:
            before, at_cut = m[c].root_at(7.0), m[c].root_at(9.9)
            out = (at_cut[0] - before[0]) * pm.EXIT_DIR[0] + (at_cut[1] - before[1]) * pm.EXIT_DIR[1]
            self.assertGreater(out, 0.3, c)                          # walked away (into the house)
            self.assertEqual(m[c].cuts, [9.99])
            self.assertTrue(m[c].near_cut(10.2) and not m[c].near_cut(11.0))
            arrived = m[c].root_at(14.0)
            self.assertLess(math.hypot(arrived[0] - before[0], arrived[1] - before[1]), 0.05, c)   # same spot, new place
            self.assertGreater(m[c].root_at(10.1)[1], arrived[1] + 0.3, c)                          # came in from the back
        self.assertTrue(pm.validate_motion(m, 20.0)["passed"])
        self.assertEqual(pm.validate_smoothness(m, 20.0)["violations"], [])

    def test_random_stories_moving_between_places_obey_physics(self):
        import physics_motion as pm, camera_plan as cp
        for seed in range(8):
            ids = ["rosie", "nick", "max", "meera", "arjun"][: 2 + seed % 4]
            shots = self._story(seed, ids, ["house_street", "city_loft", "home_living_room"])
            m = self._run(shots, ids)["motions"]
            self.assertTrue(pm.validate_motion(m, 60.0)["passed"], (seed, pm.validate_motion(m, 60.0)))
            self.assertEqual(pm.validate_smoothness(m, 60.0)["violations"], [], seed)
            for i, sh in enumerate(shots):
                sh["type"] = list(cp.FRAMING)[(seed + i) % len(cp.FRAMING)]
            cam = cp.validate_camera(cp.camera_track(shots, m, 1080, 1920), changes=pm.scene_changes(shots))
            self.assertEqual(cam["violations"], [], seed)

    def test_writer_is_told_it_can_move_between_places(self):
        import groq_story
        assets = {"environments": ["city_loft", "house_street"], "own_backgrounds": True,
                  "environment_notes": {"city_loft": "INDOORS: a flat", "house_street": "OUTDOORS: a street"},
                  "objects": ["golden_key"], "object_notes": {}, "props": [], "prop_notes": {}}
        env, _obj, _props = groq_story._asset_rules(assets)
        self.assertIn("move between places", env)
        self.assertIn("INDOORS", env)
        one = dict(assets, environments=["house_street"])
        self.assertNotIn("move between places", groq_story._asset_rules(one)[0])

    def test_library_rooms_are_indoors(self):
        import library
        lib = library.load()
        for bid, e in lib["backgrounds"].items():
            self.assertIn(e["description"].split(":")[0], ("INDOORS", "OUTDOORS"), bid)
            self.assertEqual(e["description"].startswith("OUTDOORS"), bool(e.get("outdoor", not e.get("interior"))), bid)
            self.assertFalse(Path(e["file"]).is_absolute())

    def test_new_backgrounds_are_named_indoors_or_outdoors(self):
        import character_profile as cpf
        room = cpf.clean_asset("backgrounds", {"name": "Kids Room", "description": "a cosy room"}, {"id": "r", "interior": True})
        self.assertEqual(room["description"], "INDOORS: a cosy room")
        yard = cpf.clean_asset("backgrounds", {"name": "yard", "description": "INDOORS: a yard", "outdoor": True}, {"id": "y"})
        self.assertEqual(yard["description"], "OUTDOORS: a yard")


class TestLockedModels(unittest.TestCase):
    """The models are in the public repo only locked (encrypted), one file per model."""

    def test_every_model_the_cast_and_library_use_is_locked(self):
        import library
        root = Path(__file__).resolve().parent.parent
        index = json.loads((root / "assets" / "encrypted" / "index.json").read_text())
        wanted = [c["look"]["model"] for c in json.loads((root / "config" / "cast.json").read_text())["characters"]
                  if c.get("look", {}).get("model")]
        lib = library.load()
        wanted += [e["file"] for kind in ("props", "backgrounds") for e in lib[kind].values()]
        for path in wanted:
            rel = path.replace("private_assets/", "", 1)
            self.assertIn(rel, index, f"{rel} has no locked copy: run tools/pack_private_assets.sh")
            f = root / "assets" / "encrypted" / index[rel]["file"]
            self.assertTrue(f.is_file(), f)
            self.assertEqual(f.read_bytes()[:8], b"Salted__", f"{f.name} is not encrypted")

    def test_no_plain_model_file_in_the_public_repo(self):
        out = subprocess.run(["git", "ls-files"], cwd=Path(__file__).resolve().parent.parent,
                             capture_output=True, text=True, check=True).stdout.split()
        bad = [f for f in out if f.lower().endswith((".blend", ".glb", ".gltf", ".fbx", ".blend1"))]
        self.assertEqual(bad, [])


class TestStoryPlaces(unittest.TestCase):
    def test_unknown_place_maps_to_a_set(self):
        import library, scene_planner as sp
        a = library.story_assets()
        envs, notes = a["environments"], a["environment_notes"]
        for name in ("sunny_park", "forest", "beach", "kitchen", "office", "school_playground", ""):
            self.assertIn(sp.closest_environment(name, envs, notes), envs)
        if "house_street" in envs:
            self.assertEqual(sp.closest_environment("beach", envs, notes), "house_street")

    def test_prompt_names_only_own_places(self):
        import library, groq_story
        a = library.story_assets()
        if not a.get("own_backgrounds"):
            self.skipTest("no own backgrounds")
        system = groq_story._messages("adventure", 60, {}, [], None, "", None, a)[0]["content"]
        for word in ("beach", "playground", "forest/garden"):
            self.assertNotIn(word, system)


class TestStoryRepair(unittest.TestCase):
    def test_writer_mistakes_are_repaired(self):
        import copy, random, library, cast, scene_planner as sp
        assets = library.story_assets()
        pool = sorted(cast.HUMAN_IDS)
        base = json.loads((ROOT / "tests" / "fixtures" / "sample_story.json").read_text())
        rng = random.Random(3)
        for k in range(60):
            st = copy.deepcopy(base)
            st["genre"] = rng.choice(["adventure", "silly", None])
            st["characters"] = [{"id": "nobody"}] + [{"id": c} for c in rng.sample(pool, 2)] + [{"id": pool[0]}]
            for sc in st["scenes"]:
                sc["environment"] = rng.choice(["beach", "forest", "kitchen", "spaceship"])
                for sh in sc["shots"]:
                    sh["type"] = rng.choice(["wide", "closeup", "drone_shot", sh["type"]])
                    sh["start"] = float(sh["start"]) + rng.uniform(-2, 2)
                    for a in sh.get("actions", []):
                        a["action"] = rng.choice(["happy", "run", "laugh", "grab", "jump", "teleport", a["action"]])
                        if rng.random() < 0.2:
                            a["character"] = "ghost"
                for line in sc.get("dialogue", []):
                    if rng.random() < 0.2:
                        line["speaker"] = "narrator"
            fixed = sp.repair_story(st, genre="adventure", duration_seconds=60, allowed=pool, assets=assets)
            sp.validate_story(fixed, allowed=pool, assets=assets)
            ends = [sh["end"] for sc in fixed["scenes"] for sh in sc["shots"]]
            self.assertAlmostEqual(ends[-1], 60.0)


class TestBlender5Actions(unittest.TestCase):
    """GitHub's runner has Blender 5, where Action.fcurves is gone (layers/strips/channelbags)."""
    def test_fcurves_found_in_both_layouts(self):
        import types, importlib
        mu = types.ModuleType("mathutils"); mu.Matrix = object
        stubs = {"bpy": types.ModuleType("bpy"), "bmesh": types.ModuleType("bmesh"), "mathutils": mu}
        saved = {k: sys.modules.get(k) for k in stubs}
        sys.modules.update({k: v for k, v in stubs.items() if k not in sys.modules})
        try:
            look_dev = importlib.import_module("look_dev")
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
        fc = object()
        b4 = types.SimpleNamespace(fcurves=[fc])
        bag = types.SimpleNamespace(fcurves=[fc])
        b5 = types.SimpleNamespace(layers=[types.SimpleNamespace(strips=[types.SimpleNamespace(channelbags=[bag])])])
        self.assertEqual(list(look_dev._action_fcurves(b4)), [fc])
        self.assertEqual(list(look_dev._action_fcurves(b5)), [fc])
        self.assertEqual(list(look_dev._action_fcurves(None)), [])

    def test_no_direct_action_fcurves(self):
        for f in ("blender_engine.py", "look_dev.py", "character_animation.py"):
            src = (ROOT / "scripts" / f).read_text()
            import re
            self.assertIsNone(re.search(r"\.action\.fcurves", src), f)
