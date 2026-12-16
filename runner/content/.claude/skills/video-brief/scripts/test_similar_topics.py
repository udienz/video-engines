"""Run from this folder: python3 -m unittest test_similar_topics"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import similar_topics as st


def item(root, folder, name, title, body="Isi."):
    (root / folder).mkdir(exist_ok=True)
    (root / folder / name).write_text(f'---\ntitle: "{title}"\n---\n\n{body}\n', encoding="utf-8")


class SimilarTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        item(self.root, "topics", "TOP-A-fraktal.md", "Segitiga Sierpinski dan pola yang rumit", "Isi.")
        item(self.root, "topics", "TOP-B-pantai.md", "Mengapa panjang garis pantai bergantung pada ukuran penggaris?")
        item(self.root, "topics", "README.md", "garis pantai penggaris")

    def tearDown(self):
        self._tmp.cleanup()

    def run_cli(self, text):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = st.main([text, "--editorial-root", str(self.root)])
        return code, out.getvalue()

    def test_a_reworded_copy_of_an_old_topic_is_an_overlap(self):
        code, out = self.run_cli("Panjang garis pantai tergantung ukuran penggaris")
        self.assertEqual(code, 1)
        self.assertIn("OVERLAP", out)
        self.assertIn("TOP-B-pantai.md", out)
        self.assertNotIn("README", out)

    def test_a_new_subject_finds_nothing(self):
        code, out = self.run_cli("Bagaimana vaksin mRNA bekerja")
        self.assertEqual(code, 0)
        self.assertIn("no overlap", out)

    def test_a_shared_word_is_only_related(self):
        code, out = self.run_cli("Fraktal Sierpinski dalam jaringan saraf")
        self.assertEqual(code, 0)
        self.assertIn("RELATED", out)

    def test_empty_or_stopword_input_is_an_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(st.main(["yang dan", "--editorial-root", str(self.root)]), 2)


if __name__ == "__main__":
    unittest.main()
