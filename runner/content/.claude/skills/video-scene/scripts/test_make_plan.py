"""Run from this folder: python3 -m unittest test_make_plan"""
import hashlib
import json
import tempfile
import unittest
import wave
from pathlib import Path

import make_plan as mp

RATE = 8000


def wav(path: Path, seconds: float):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes(b"\x01\x00" * round(seconds * RATE))


class Fixture:
    def __init__(self, tmp: Path, seconds=(1.0, 2.0, 1.5), fps=10, svg=b"<svg/>"):
        self.root, self.voice, self.out = tmp / "editorial", tmp / "voice", tmp / "plan"
        (self.root / "topics").mkdir(parents=True), self.voice.mkdir()
        (self.root / "topics/a.svg").write_bytes(svg)
        row = f"| AST-A | `a.svg` | {len(svg)} | `{hashlib.sha256(svg).hexdigest()}` | x | y |\n"
        (self.root / "topics/ASSET-MANIFEST.md").write_text(row)
        scenes = [{"id": f"S{i + 1}", "assets": ["AST-A"], "screen_text": f"t{i + 1}", "narration": "satu dua. tiga empat"}
                  for i in range(len(seconds))]
        self.scenes = tmp / "x.scenes.json"
        self.scenes.write_text(json.dumps({"deliverable_id": "DEL-X", "title": "T", "width": 1080, "height": 1920, "fps": fps,
                                           "asset_manifest": "topics/ASSET-MANIFEST.md", "scenes": scenes}))
        rows, start, words = [], 0, []
        for i, sec in enumerate(seconds):
            frames = -(-round(sec * fps * 1000) // 1000)
            wav(self.voice / f"S{i + 1}.wav", sec)
            rows.append({"id": f"S{i + 1}", "file": f"S{i + 1}.wav", "seconds": sec, "frames": frames, "start_frame": start})
            words.append({"id": f"S{i + 1}", "words": [{"word": w, "start": 0.1 * k, "end": 0.1 * k + 0.1}
                                                      for k, w in enumerate(["satu", "dua.", "tiga", "empat"])]})
            start += frames
        (self.voice / "voice.json").write_text(json.dumps({"fps": fps, "scenes": rows, "total_frames": start}))
        (self.voice / "words.json").write_text(json.dumps(words))

    def build(self):
        return mp.build(self.scenes, self.voice, self.root, self.out)


class PlanTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_plan_has_scenes_chunks_and_audio_of_the_exact_length(self):
        plan = Fixture(self.tmp).build()
        self.assertEqual([s["start_frame"] for s in plan["scenes"]], [0, 10, 30])
        self.assertEqual([w["chunk"] for w in plan["scenes"][0]["words"]], [0, 0, 1, 1])  # chunk ends after "dua."
        with wave.open(str(self.out(plan))) as w:
            self.assertEqual(w.getnframes() / w.getframerate(), plan["total_frames"] / plan["fps"])

    def out(self, plan):
        return self.tmp / "plan" / plan["audio"]

    def test_a_longer_scene_does_not_change_the_hash_of_the_scenes_after_it(self):
        (self.tmp / "a").mkdir()
        (self.tmp / "b").mkdir()
        first = Fixture(self.tmp / "a").build()
        second = Fixture(self.tmp / "b", seconds=(1.0, 3.0, 1.5)).build()
        hashes = lambda p: [s["hash"] for s in p["scenes"]]
        self.assertEqual(hashes(first)[0], hashes(second)[0])
        self.assertNotEqual(hashes(first)[1], hashes(second)[1])
        self.assertEqual(hashes(first)[2], hashes(second)[2])
        self.assertNotEqual(first["scenes"][2]["start_frame"], second["scenes"][2]["start_frame"])

    def test_a_changed_image_changes_the_hash(self):
        a = Fixture(self.tmp).build()
        (self.tmp / "b").mkdir()
        b = Fixture(self.tmp / "b", svg=b"<svg><g/></svg>").build()
        self.assertNotEqual(a["scenes"][0]["hash"], b["scenes"][0]["hash"])

    def test_an_asset_that_does_not_match_its_checksum_is_refused(self):
        fx = Fixture(self.tmp)
        (fx.root / "topics/a.svg").write_bytes(b"<svg>tampered</svg>")
        with self.assertRaises(mp.PlanError):
            fx.build()

    def test_a_voice_made_at_another_fps_is_refused(self):
        fx = Fixture(self.tmp)
        scenes = json.loads(fx.scenes.read_text())
        scenes["fps"] = 30
        fx.scenes.write_text(json.dumps(scenes))
        with self.assertRaises(mp.PlanError):
            fx.build()

    def with_shots(self, fx, shots):
        """Add a video.visual_plan whose scene S2 holds `shots` (each is the render object of one animation shot)."""
        doc = json.loads(fx.scenes.read_text())
        plan_shots = [{"id": f"S2-{i + 1}", "kind": "animation_explanatory",
                       "timing": {"start_ms": 1000 + a, "end_ms": 1000 + b, "duration_ms": b - a},
                       "animation_brief": {"concept": "c", "emphasis": [], "motion": "build", "aspect": "9:16",
                                           "narration_link": "S2", "render": r}} for i, (a, b, r) in enumerate(shots)]
        doc["video"] = {"visual_plan": {"scenes": [{"id": "S2", "start_ms": 1000, "end_ms": 3000, "shots": plan_shots}]}}
        fx.scenes.write_text(json.dumps(doc))

    def test_scenes_without_a_3d_shot_are_byte_identical_to_a_plan_without_a_visual_plan(self):
        (self.tmp / "a").mkdir()
        (self.tmp / "b").mkdir()
        plain = Fixture(self.tmp / "a")
        plain.build()
        planned = Fixture(self.tmp / "b")
        self.with_shots(planned, [(0, 1000, {"mode": "2d"})])
        planned.build()
        self.assertEqual((plain.out / "plan.json").read_bytes(), (planned.out / "plan.json").read_bytes())

    def test_a_3d_shot_becomes_scene_relative_frames_with_defaults(self):
        fx = Fixture(self.tmp)
        self.with_shots(fx, [(500, 1500, {"mode": "3d", "template": "orbit_object@1"})])
        plan = fx.build()
        self.assertNotIn("shots", plan["scenes"][0])
        shot = plan["scenes"][1]["shots"][0]
        self.assertEqual((shot["from"], shot["frames"]), (5, 10))  # 10 fps; scene S2 is 20 frames long
        self.assertEqual((shot["template"], shot["params"], shot["seed"], shot["area"]), ("orbit_object@1", {}, 0, "full"))

    def test_3d_scene_hash_changes_with_params_and_other_scenes_keep_theirs(self):
        (self.tmp / "a").mkdir()
        (self.tmp / "b").mkdir()
        one, two = Fixture(self.tmp / "a"), Fixture(self.tmp / "b")
        self.with_shots(one, [(0, 1000, {"mode": "3d", "template": "orbit_object@1", "params": {"turns": 1}})])
        self.with_shots(two, [(0, 1000, {"mode": "3d", "template": "orbit_object@1", "params": {"turns": 2}})])
        a, b = one.build(), two.build()
        self.assertNotEqual(a["scenes"][1]["hash"], b["scenes"][1]["hash"])
        self.assertEqual(a["scenes"][0]["hash"], b["scenes"][0]["hash"])
        self.assertEqual(a["scenes"][2]["hash"], b["scenes"][2]["hash"])

    def test_a_3d_shot_without_a_template_or_outside_its_scene_is_refused(self):
        fx = Fixture(self.tmp)
        self.with_shots(fx, [(0, 1000, {"mode": "3d"})])
        with self.assertRaises(mp.PlanError):
            fx.build()
        self.with_shots(fx, [(0, 5000, {"mode": "3d", "template": "orbit_object@1"})])  # S2 lasts only 2000 ms
        with self.assertRaises(mp.PlanError):
            fx.build()


if __name__ == "__main__":
    unittest.main()
