"""Tests for qa.py on small synthetic videos with known defects.

Run from this folder:  python3 -m unittest test_qa
Needs ffmpeg and ffprobe. Each clip is 320x568 at 30 fps, about 6 seconds.
"""
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import qa

SIZE = "320x568"


def make(path: Path, vf: str = "", af: str = "", audio: bool = True, seconds: int = 6) -> Path:
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y",
           "-f", "lavfi", "-i", f"testsrc2=size={SIZE}:rate=30:duration={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    if vf:
        cmd += ["-vf", vf]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if audio:
        cmd += (["-af", af] if af else []) + ["-c:a", "aac", "-shortest"]
    cmd.append(str(path))
    subprocess.run(cmd, check=True)
    return path


class QaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._dir = tempfile.TemporaryDirectory()
        cls.dir = Path(cls._dir.name)
        cls.good = make(cls.dir / "good.mp4", af="volume=0.5")
        cls.black = make(cls.dir / "black.mp4", vf="drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='between(t,1.5,4)'")
        cls.white = make(cls.dir / "white.mp4", vf="drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='between(t,1.5,4)'")
        cls.frozen = make(cls.dir / "frozen.mp4", vf="trim=duration=1,tpad=stop_mode=clone:stop_duration=7",
                          seconds=8)
        cls.gap = make(cls.dir / "gap.mp4", af="volume=enable='between(t,1.5,4.5)':volume=0")
        cls.mute = make(cls.dir / "mute.mp4", af="volume=0")
        cls.silent_file = make(cls.dir / "no-audio.mp4", audio=False)

    @classmethod
    def tearDownClass(cls):
        cls._dir.cleanup()

    def check(self, video, *args):
        report = self.dir / "report.json"
        with contextlib.redirect_stdout(io.StringIO()):
            code = qa.main([str(video), "--json", str(report), *args])
        data = json.loads(report.read_text())
        return code, {item["check"]: item["status"] for item in data["checks"]}

    def test_a_clean_clip_passes_every_check_it_can_make(self):
        code, status = self.check(self.good, "--size", SIZE, "--fps", "30", "--duration-range", "5-7",
                                  "--lufs-tolerance", "40")
        self.assertEqual(code, 0, status)
        for name in ("video-codec", "size", "frame-rate", "duration", "black-frames", "white-frames",
                     "frozen-frames", "silence", "loudness"):
            self.assertEqual(status[name], "PASS", name)
        self.assertEqual(status["audio clicks"], "NOT_CHECKED")

    def test_a_black_span_fails(self):
        code, status = self.check(self.black, "--no-audio-expected")
        self.assertEqual((code, status["black-frames"], status["white-frames"]), (1, "FAIL", "PASS"))

    def test_a_white_span_fails(self):
        code, status = self.check(self.white, "--no-audio-expected")
        self.assertEqual((code, status["white-frames"], status["black-frames"]), (1, "FAIL", "PASS"))

    def test_a_long_still_image_warns_but_does_not_fail(self):
        code, status = self.check(self.frozen, "--no-audio-expected", "--max-freeze", "5")
        self.assertEqual((code, status["frozen-frames"]), (0, "WARN"))

    def test_a_long_silence_in_the_middle_warns(self):
        code, status = self.check(self.gap, "--lufs-tolerance", "40")
        self.assertEqual((code, status["silence"]), (0, "WARN"))

    def test_muted_audio_fails_the_loudness_check(self):
        code, status = self.check(self.mute)
        self.assertEqual((code, status["loudness"]), (1, "FAIL"))

    def test_quiet_audio_warns_against_the_loudness_target(self):
        quiet = make(self.dir / "quiet.mp4", af="volume=0.1")
        code, status = self.check(quiet)
        self.assertEqual((code, status["loudness"]), (0, "WARN"))

    def test_wrong_size_or_frame_rate_fails(self):
        code, status = self.check(self.good, "--size", "1080x1920", "--fps", "25", "--lufs-tolerance", "40")
        self.assertEqual((code, status["size"], status["frame-rate"]), (1, "FAIL", "FAIL"))

    def test_duration_outside_the_accepted_range_fails(self):
        code, status = self.check(self.good, "--duration-range", "90-120", "--lufs-tolerance", "40")
        self.assertEqual((code, status["duration"]), (1, "FAIL"))

    def test_missing_audio_fails_unless_it_is_not_expected(self):
        self.assertEqual(self.check(self.silent_file)[1]["audio-stream"], "FAIL")
        self.assertEqual(self.check(self.silent_file, "--no-audio-expected")[1]["audio-stream"], "INFO")

    def test_a_file_that_is_not_there_is_an_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(qa.main([str(self.dir / "missing.mp4")]), 2)

    def test_expectations_come_from_the_handoff_through_the_editorial_loader(self):
        root = self.dir / "editorial"
        (root / "scripts").mkdir(parents=True)
        (root / "scripts" / "build_bundle.py").write_text(
            "class BundleError(Exception):\n    pass\n\n\n"
            "def handoff(root, handoff_id):\n"
            "    return ({'width': 320, 'height': 568, 'fps': 30},\n"
            "            {'duration_range_seconds': '5-7', 'duration_target_seconds': '6', 'frame_rate': '25'})\n")
        code, status = self.check(self.good, "--handoff", "PH-TEST-001", "--editorial-root", str(root),
                                  "--lufs-tolerance", "40")
        self.assertEqual(code, 0, status)
        self.assertEqual((status["size"], status["frame-rate"], status["duration"]), ("PASS", "PASS", "PASS"))
        self.assertEqual(status["handoff-metadata"], "WARN")  # front matter says 25 fps, scenes file says 30


if __name__ == "__main__":
    unittest.main()
