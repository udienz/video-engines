"""Run from this folder with a Python that has requirements.txt: python -m unittest test_audio
The real-voice tests need the models from ../setup.sh and are skipped without them."""
import contextlib
import hashlib
import io
import json
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from unittest import mock

import audio

SCENES = {"fps": 30, "scenes": [
    {"id": "S1", "narration": "Halo, ini uji suara untuk video pendek tentang fraktal."},
    {"id": "S2", "narration": "Pola kecil terulang di dalam pola yang lebih besar."}]}


class PureTest(unittest.TestCase):
    def test_pronunciation_replaces_whole_words_only(self):
        self.assertEqual(audio.pronounce("REM dan REMAJA", {"REM": "rem"}), "rem dan REMAJA")

    def test_missing_words_are_interpolated_inside_the_gap(self):
        heard = [{"word": "a", "start": 0.0, "end": 1.0}, {"word": "d", "start": 3.0, "end": 4.0}]
        out = audio.match_words(["a", "b", "c", "d"], heard, 4.0)
        self.assertEqual([w["matched"] for w in out], [True, False, False, True])
        self.assertAlmostEqual(out[1]["start"], 1.0)
        self.assertAlmostEqual(out[2]["end"], 3.0)
        self.assertTrue(all(a["end"] <= b["start"] + 1e-9 for a, b in zip(out, out[1:])))

    def test_digits_and_hyphenated_words_from_whisper_still_match(self):
        heard = [{"word": " rata", "start": 0.0, "end": 0.2}, {"word": "-rata,", "start": 0.2, "end": 0.5},
                 {"word": " 8", "start": 0.5, "end": 0.9}, {"word": " menit", "start": 0.9, "end": 1.3},
                 {"word": " 19", "start": 1.3, "end": 1.8}]
        out = audio.match_words(["rata-rata", "delapan", "menit", "sembilan", "belas"], heard, 2.0)
        self.assertTrue(all(w["matched"] for w in out))
        self.assertEqual((out[0]["start"], out[0]["end"]), (0.0, 0.5))
        self.assertEqual((out[3]["start"], out[4]["end"]), (1.3, 1.8))

    def test_spell_numbers(self):
        self.assertEqual(audio.spell(19), ["sembilan", "belas"])
        self.assertEqual(audio.spell(8), ["delapan"])
        self.assertEqual(audio.spell(120), ["seratus", "dua", "puluh"])

    def test_a_cue_is_never_shorter_than_the_minimum(self):
        self.assertGreaterEqual(audio.cues([{"word": "ya.", "start": 1.0, "end": 1.05}])[0][1] - 1.0, audio.MIN_CUE)

    def test_f5_is_the_default_engine_of_the_voice_command(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(audio, "synthesize_f5") as f5, \
                mock.patch.object(audio, "synthesize_piper") as piper:
            f5.side_effect = lambda scenes, table, out, nfe: [
                (out / f"{s['id']}.wav").write_bytes(self._silence()) for s in scenes]
            scenes = Path(folder) / "x.scenes.json"
            scenes.write_text(json.dumps(SCENES), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                audio.main(["voice", str(scenes), "--out", str(Path(folder) / "o"), "--local-draft"])
            self.assertEqual(f5.call_count, 1)
            piper.assert_not_called()
            self.assertEqual(json.loads((Path(folder) / "o/voice.json").read_text())["engine"], "f5")

    def test_voice_refuses_to_speak_without_local_draft(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(audio, "synthesize_f5") as f5, \
                mock.patch.object(audio, "synthesize_piper") as piper:
            scenes = Path(folder) / "x.scenes.json"
            scenes.write_text(json.dumps(SCENES), encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()) as err:
                code = audio.main(["voice", str(scenes), "--out", str(Path(folder) / "o")])
            self.assertEqual(code, 2)
            self.assertIn("Video Engines", err.getvalue())
            f5.assert_not_called()
            piper.assert_not_called()

    def test_a_draft_voice_says_so_in_voice_json(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(audio, "synthesize_f5") as f5:
            f5.side_effect = lambda scenes, table, out, nfe: [
                (out / f"{s['id']}.wav").write_bytes(self._silence()) for s in scenes]
            scenes = Path(folder) / "x.scenes.json"
            scenes.write_text(json.dumps(SCENES), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                audio.main(["voice", str(scenes), "--out", str(Path(folder) / "o"), "--local-draft"])
            manifest = json.loads((Path(folder) / "o/voice.json").read_text())
            self.assertEqual(manifest["origin"], "local-draft")
            self.assertEqual(manifest["scenes"][0]["text_sha256"], audio.text_sha256(SCENES["scenes"][0]["narration"]))

    @staticmethod
    def _silence() -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"\0\0" * 24000)
        return buf.getvalue()

    def test_f5_names_the_missing_vocoder_and_the_missing_venv(self):
        with tempfile.TemporaryDirectory() as folder:
            tts = Path(folder) / "tts"
            tts.mkdir()
            for name in ("f5_tts_indo_v2.pt", "vocab.txt", audio.F5_REF_AUDIO):
                (tts / name).write_bytes(b"x")
            with mock.patch.dict("os.environ", {"TTS_INDO_V2_DIR": str(tts)}), \
                    mock.patch.object(audio, "vocoder_dir", return_value=Path(folder) / "none"):
                self.assertIn("config.yaml is missing", audio.f5_missing())
                (Path(folder) / "none").mkdir()
                for name in ("config.yaml", "pytorch_model.bin"):
                    (Path(folder) / "none" / name).write_bytes(b"x")
                with mock.patch.object(audio, "f5_python", return_value=Path(folder) / "no-venv/bin/python"):
                    self.assertIn("no-venv/bin/python is missing", audio.f5_missing())

    def test_f5_stops_with_a_clear_message_when_the_model_folder_is_wrong(self):
        with tempfile.TemporaryDirectory() as empty, mock.patch.dict("os.environ", {"TTS_INDO_V2_DIR": empty}):
            self.assertIn("f5_tts_indo_v2.pt is missing", audio.f5_missing())
            with self.assertRaises(SystemExit) as stop:
                audio.synthesize_f5(SCENES["scenes"], {}, Path(empty) / "out", 32)
            self.assertIn("F5-TTS is not ready", str(stop.exception))


def narration_zip(path: Path, texts: list[str], seconds: float = 1.0, rate: int = 24000) -> Path:
    """An audio.narration archive as Video Engines writes it: narration.json and one wav per scene."""
    scenes = []
    with zipfile.ZipFile(path, "w") as archive:
        for index, text in enumerate(texts):
            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(b"\x01\x00" * round(rate * seconds))
            archive.writestr(f"scene{index}.wav", buf.getvalue())
            scenes.append({"id": f"S{index + 1}", "file": f"scene{index}.wav", "text_sha256": audio.text_sha256(text),
                           "seconds": seconds, "sentence_seconds": None})
        archive.writestr("narration.json", json.dumps({"schema_version": 1, "engine": "f5", "model": audio.F5_VOICE,
                                                      "nfe": 32, "reuse_key": "k", "scenes": scenes}))
    return path


class ImportNarrationTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.dir = Path(self._dir.name)
        self.scenes = self.dir / "x.scenes.json"
        self.scenes.write_text(json.dumps(SCENES), encoding="utf-8")
        self.texts = [s["narration"] for s in SCENES["scenes"]]

    def tearDown(self):
        self._dir.cleanup()

    def run_import(self, texts):
        zipped = narration_zip(self.dir / "n.zip", texts)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return audio.main(["import-narration", str(zipped), str(self.scenes), "--out", str(self.dir / "audio")]), zipped

    def test_the_artifact_is_unpacked_without_speaking(self):
        with mock.patch.object(audio, "synthesize_f5") as f5, mock.patch.object(audio, "synthesize_piper") as piper:
            code, zipped = self.run_import(self.texts)
        self.assertEqual(code, 0)
        f5.assert_not_called()
        piper.assert_not_called()
        manifest = json.loads((self.dir / "audio/voice.json").read_text())
        self.assertEqual((manifest["origin"], manifest["engine"], manifest["reuse_key"]), ("engines", "f5", "k"))
        first, second = manifest["scenes"]
        self.assertAlmostEqual(first["seconds"], 1.0 + audio.ENGINES_LEAD + audio.ENGINES_TAIL, places=3)
        self.assertEqual(second["start_frame"], first["frames"])
        with zipfile.ZipFile(zipped) as archive:  # the canonical wav is the artifact's, byte for byte
            self.assertEqual((self.dir / "audio" / first["canonical"]).read_bytes(), archive.read("scene0.wav"))
        self.assertEqual(first["canonical_sha256"], hashlib.sha256(archive_bytes(zipped, "scene0.wav")).hexdigest())

    def test_audio_spoken_from_other_text_is_refused(self):
        code, _ = self.run_import(["teks lain", self.texts[1]])
        self.assertEqual(code, 1)
        self.assertFalse((self.dir / "audio/voice.json").exists())


def archive_bytes(path: Path, name: str) -> bytes:
    with zipfile.ZipFile(path) as archive:
        return archive.read(name)


class RealVoiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (audio.models_dir() / "piper" / f"{audio.VOICE}.onnx").exists():
            raise unittest.SkipTest("models missing; run setup.sh")
        cls._dir = tempfile.TemporaryDirectory()
        cls.dir = Path(cls._dir.name)
        cls.scenes = cls.dir / "x.scenes.json"
        cls.scenes.write_text(json.dumps(SCENES), encoding="utf-8")
        cls.out = cls.dir / "audio"
        with contextlib.redirect_stdout(io.StringIO()):
            cls.voice_code = audio.main(["voice", str(cls.scenes), "--out", str(cls.out), "--engine", "piper", "--local-draft"])
            cls.align_code = audio.main(["align", str(cls.scenes), "--voice-dir", str(cls.out)])

    @classmethod
    def tearDownClass(cls):
        cls._dir.cleanup()

    def test_voice_pads_each_line_and_counts_frames(self):
        self.assertEqual(self.voice_code, 0)
        manifest = json.loads((self.out / "voice.json").read_text())
        first, second = manifest["scenes"]
        with wave.open(str(self.out / "S1.wav")) as w:
            self.assertAlmostEqual(w.getnframes() / w.getframerate(), first["seconds"], places=2)
        self.assertGreater(first["seconds"], audio.LEAD + audio.TAIL + 1)
        self.assertEqual(second["start_frame"], first["frames"])

    def test_a_line_over_the_limit_fails(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(audio.main(["voice", str(self.scenes), "--out", str(self.dir / "o2"),
                                         "--engine", "piper", "--max-seconds", "1", "--local-draft"]), 1)

    def test_align_keeps_the_script_spelling_and_orders_words_in_time(self):
        words = json.loads((self.out / "words.json").read_text())[0]["words"]
        self.assertIn("fraktal.", [w["word"] for w in words])  # whisper writes "fractal"
        starts = [w["start"] for w in words]
        self.assertEqual(starts, sorted(starts))
        srt = (self.out / "captions.srt").read_text()
        self.assertIn("-->", srt)
        self.assertIn("fraktal.", srt)


if __name__ == "__main__":
    unittest.main()
