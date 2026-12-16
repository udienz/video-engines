"""Run from this folder: python3 -m unittest test_package"""
import contextlib
import io
import json
import tempfile
from pathlib import Path
import unittest
from unittest import mock

import package as pk


class PackageTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.master = self.tmp / "master.mp4"
        self.master.write_bytes(b"not really a video")

    def tearDown(self):
        self._tmp.cleanup()

    def test_the_master_replaces_the_bundle_asset(self):
        old = {"id": "PH-X", "assets": [{"asset_id": "AST-RENDER-BUNDLE", "role": "render-bundle"}]}
        new, asset_id = pk.master_package(old, "DEL-X-001", self.master)
        self.assertEqual(asset_id, "AST-DEL-X-001-MASTER")
        self.assertEqual([(a["role"], a["asset_id"]) for a in new["assets"]], [("master", asset_id)])
        self.assertEqual(len(new["assets"][0]["sha256"]), 64)
        self.assertEqual(old["assets"][0]["role"], "render-bundle")  # the input is not changed

    def test_only_fail_rows_block_packaging(self):
        report = {"checks": [{"check": "loudness", "status": "WARN", "detail": "a"},
                             {"check": "black-frames", "status": "FAIL", "detail": "b"}]}
        self.assertEqual(pk.qa_failures(report), ["black-frames: b"])

    def test_a_qa_report_with_a_failure_stops_before_anything_is_built(self):
        (self.tmp / "qa").mkdir()
        (self.tmp / "qa/report.json").write_text(json.dumps({"checks": [{"check": "size", "status": "FAIL", "detail": "x"}]}))
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = pk.main([str(self.master), "--handoff", "PH-X", "--editorial-root", str(self.tmp)])
        self.assertEqual(code, 3)
        self.assertIn("size: x", err.getvalue())
        self.assertFalse((self.tmp / "package").exists())

    def test_a_missing_qa_report_stops_packaging(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pk.main([str(self.master), "--handoff", "PH-X", "--editorial-root", str(self.tmp)]), 3)

    def test_master_send_delegates_to_canonical_sender_and_uses_intake_ledger(self):
        (self.tmp / "qa").mkdir()
        (self.tmp / "qa/report.json").write_text(json.dumps({"checks": []}))
        token = self.tmp / "token"
        token.write_text("test-token")
        built = {
            "front": {"handoff_id": "PH-X", "revision": "1.0"},
            "scenes": {"deliverable_id": "DEL-X-001"},
            "review": {"decision_id": "r1", "date": "2026-12-06"},
        }
        evaluator = mock.Mock()
        builder = mock.Mock()
        builder.build.return_value = built
        sender = mock.Mock()
        sender.documents.return_value = (
            {"id": "PH-X", "package_revision": "1.0"},
            {"outcome": "AUTO_ACCEPT"},
        )
        receipt = self.tmp / "PH-X-r1.0.json"
        sender.record_path.return_value = receipt

        def accepted(args):
            receipt.write_text(json.dumps({"intake": {"http_status": 201}}))
            return 0

        sender.main.side_effect = accepted

        with mock.patch.object(pk, "load", side_effect=[evaluator, builder, sender]):
            code = pk.main([
                str(self.master), "--handoff", "PH-X", "--editorial-root", str(self.tmp),
                "--url", "https://engine.example/api", "--token-file", str(token),
            ])

        self.assertEqual(code, 0)
        self.assertEqual(json.loads((self.tmp / "package/intake-response.json").read_text()), {"http_status": 201})
        with mock.patch.object(pk, "load", side_effect=[evaluator, builder, sender]):
            self.assertEqual(pk.main([
                str(self.master), "--handoff", "PH-X", "--editorial-root", str(self.tmp),
                "--url", "https://engine.example/api", "--token-file", str(token),
            ]), 3)
        sender.main.assert_called_once()
        args = sender.main.call_args.args[0]
        self.assertEqual(args[0], "PH-X")
        self.assertIn("--master", args)
        self.assertIn(str(self.master), args)
        self.assertIn("--url", args)
        self.assertIn("https://engine.example/api", args)
        self.assertIn("--token-file", args)
        self.assertIn(str(token), args)
        self.assertIn("--root", args)
        self.assertIn(str(self.tmp), args)


    def test_failed_send_does_not_copy_an_old_intake_response(self):
        (self.tmp / "qa").mkdir()
        (self.tmp / "qa/report.json").write_text(json.dumps({"checks": []}))
        token = self.tmp / "token"
        token.write_text("test-token")
        intake_dir = self.tmp / "production-handoffs" / "intake"
        intake_dir.mkdir(parents=True)
        old_record = intake_dir / "PH-X-r1.0-20261205T000000Z.json"
        old_record.write_text(json.dumps({"intake": {"http_status": 422, "response": "old"}}))
        built = {
            "front": {"handoff_id": "PH-X", "revision": "1.0"},
            "scenes": {"deliverable_id": "DEL-X-001"},
            "review": {"decision_id": "r1", "date": "2026-12-06"},
        }
        evaluator = mock.Mock()
        builder = mock.Mock()
        builder.build.return_value = built
        sender = mock.Mock()
        sender.documents.return_value = (
            {"id": "PH-X", "package_revision": "1.0"},
            {"outcome": "AUTO_ACCEPT"},
        )
        sender.main.return_value = 1
        sender.record_path.return_value = intake_dir / "PH-X-r1.0.json"

        with mock.patch.object(pk, "load", side_effect=[evaluator, builder, sender]):
            code = pk.main([
                str(self.master), "--handoff", "PH-X", "--editorial-root", str(self.tmp),
                "--url", "https://engine.example/api", "--token-file", str(token),
            ])

        self.assertEqual(code, 1)
        self.assertFalse((self.tmp / "package" / "intake-response.json").exists())

if __name__ == "__main__":
    unittest.main()
