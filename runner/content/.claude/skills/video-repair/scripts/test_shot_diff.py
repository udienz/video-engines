"""Run from this folder: python3 -m unittest test_shot_diff"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import shot_diff as sd


def plan(*scenes):
    return {"scenes": [{"id": i, "hash": h, "start_frame": s} for i, h, s in scenes]}


OLD = plan(("S1", "a", 0), ("S2", "b", 10), ("S3", "c", 30))


class DiffTest(unittest.TestCase):
    def test_a_longer_scene_shifts_the_ones_after_it_without_changing_them(self):
        result = sd.diff(OLD, plan(("S1", "a", 0), ("S2", "b2", 10), ("S3", "c", 50)))
        self.assertEqual((result["changed"], result["shifted"], result["unchanged"]), (["S2"], ["S3"], ["S1"]))

    def test_added_and_removed_scenes_are_listed(self):
        result = sd.diff(OLD, plan(("S1", "a", 0), ("S4", "d", 10)))
        self.assertEqual((result["added"], result["removed"]), (["S4"], ["S2", "S3"]))

    def run_cli(self, new, expect):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.json", Path(tmp) / "b.json"
            a.write_text(json.dumps(OLD)), b.write_text(json.dumps(new))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return sd.main([str(a), str(b), "--expect", expect])

    def test_expecting_exactly_the_changed_scene_passes(self):
        self.assertEqual(self.run_cli(plan(("S1", "a", 0), ("S2", "b2", 10), ("S3", "c", 30)), "S2"), 0)

    def test_an_unexpected_change_fails(self):
        self.assertEqual(self.run_cli(plan(("S1", "a2", 0), ("S2", "b2", 10), ("S3", "c", 30)), "S2"), 1)

    def test_a_missing_expected_change_fails(self):
        self.assertEqual(self.run_cli(plan(("S1", "a", 0), ("S2", "b", 10), ("S3", "c", 30)), "S2"), 1)


if __name__ == "__main__":
    unittest.main()
