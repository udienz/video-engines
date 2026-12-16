"""Run from this folder: python3 -m unittest test_audit_handoff
Covers the pure checks; the full run needs a video-editorial checkout."""
import unittest
from pathlib import Path

import audit_handoff as ah

SIMILAR = ah.load("similar_topics", ah.SKILLS / "video-brief/scripts/similar_topics.py")


def status(rows, name):
    return next(r["status"] for r in rows if r["check"] == name)


class SpecTest(unittest.TestCase):
    scenes = {"width": 1080, "height": 1920, "fps": 25, "scenes": [{}] * 6}

    def test_old_25_fps_is_information_not_a_failure(self):
        rows = ah.spec(self.scenes, {"resolution": "1080x1920", "frame_rate": "25"})
        self.assertEqual(status(rows, "frame-rate"), "INFO")
        self.assertEqual(status(rows, "size"), "PASS")

    def test_handoff_and_scenes_file_that_disagree_fail(self):
        rows = ah.spec(self.scenes, {"resolution": "1920x1080", "frame_rate": "30"})
        self.assertEqual((status(rows, "size"), status(rows, "frame-rate")), ("FAIL", "FAIL"))

    def test_too_many_scenes_warn(self):
        scenes = {**self.scenes, "scenes": [{}] * 41}
        self.assertEqual(status(ah.spec(scenes, {"resolution": "1080x1920"}), "scene-count"), "WARN")


class OverlapTest(unittest.TestCase):
    def test_only_close_titles_are_paired(self):
        found = ah.overlaps({"A": {"title": "Mengapa panjang garis pantai bergantung pada penggaris"},
                             "B": {"title": "Panjang garis pantai dan ukuran penggaris"},
                             "C": {"title": "Bagaimana vaksin mRNA bekerja"}}, SIMILAR)
        self.assertEqual((found["A"]["status"], found["B"]["status"], found["C"]["status"]), ("WARN", "WARN", "PASS"))

    def test_a_shared_question_word_alone_is_not_enough(self):
        found = ah.overlaps({"A": {"title": "Apakah alam juga fraktal?"},
                             "B": {"title": "Apakah semua spiral alam spiral emas?"}}, SIMILAR)
        self.assertEqual(found["A"]["status"], "PASS")


class TimingTest(unittest.TestCase):
    def test_the_length_is_an_estimate_from_the_words_and_nothing_is_spoken(self):
        scenes = {"scenes": [{"narration": " ".join(["kata"] * 300)}]}  # 100 s at 3 words per second
        found = ah.timing(scenes, {"duration_range_seconds": "80-120", "duration_target_seconds": "100"})
        self.assertEqual(found["status"], "PASS")
        self.assertIn("nothing spoken", found["detail"])

    def test_an_estimate_outside_the_range_warns_and_never_fails(self):
        scenes = {"scenes": [{"narration": " ".join(["kata"] * 30)}]}
        self.assertEqual(ah.timing(scenes, {"duration_range_seconds": "80-120"})["status"], "WARN")

    def test_the_audit_has_no_voice_engine_in_it(self):
        source = Path(ah.__file__).read_text(encoding="utf-8").lower()
        self.assertNotIn("piper", source)
        self.assertNotIn("audio.py", source)


if __name__ == "__main__":
    unittest.main()
