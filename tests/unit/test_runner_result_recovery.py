"""A missing editor result is recoverable only through Studio's normal completion checks."""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "runner" / "scripts"


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, argparse.Namespace]:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    client = importlib.import_module("studio_client")
    folder = tmp_path / "work"
    (folder / ".studio").mkdir(parents=True)
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"kind": "develop", "attempt_id": "test", "generation": 1}))
    return client, argparse.Namespace(claim=str(claim), workdir=str(folder), usage_file=None)


@pytest.mark.parametrize("result", [None, b"{", b'{"outcome":"done"}'])
def test_materialized_files_are_not_output(
    work: tuple[Any, argparse.Namespace], monkeypatch: pytest.MonkeyPatch, result: bytes | None
) -> None:
    client, args = work
    folder = Path(args.workdir)
    rel = "videos/demo_id_short_std/VIDEO.md"
    path = folder / rel
    path.parent.mkdir(parents=True)
    path.write_text("materialized by the runner\n")
    Path(args.claim).with_name(client.SNAPSHOT).write_text(
        json.dumps({rel: client.sha256(path.read_bytes())})
    )
    (folder / "README.md").write_text("Unrelated dirty file")
    if result is not None:
        (folder / client.RESULT).write_bytes(result)

    def fail(failure: argparse.Namespace) -> int:
        assert failure.failure_class == ("retryable" if result is None else "input")
        assert (
            failure.reason
            == {
                None: "result.missing",
                b"{": "result.invalid",
                b'{"outcome":"done"}': "studio.output_missing",
            }[result]
        )
        return 0

    monkeypatch.setattr(client, "cmd_fail", fail)
    assert client.cmd_collect(args) == 0


@pytest.mark.parametrize("result", [None, b"{", b'{"outcome":"done"}'])
@pytest.mark.parametrize("server_status", [200, 422, 409])
def test_recovery_submits_candidate_output_for_studio_to_judge(
    work: tuple[Any, argparse.Namespace],
    monkeypatch: pytest.MonkeyPatch,
    result: bytes | None,
    server_status: int,
) -> None:
    client, args = work
    folder = Path(args.workdir)
    rel = "videos/demo_id_short_std/handoff.md"
    path = folder / rel
    path.parent.mkdir(parents=True)
    path.write_text("# candidate\n")
    stray = path.parent / "package" / "decision.json"  # dropped, the rest is still submitted
    stray.parent.mkdir()
    stray.write_text("{}")
    if result is not None:
        (folder / client.RESULT).write_bytes(result)
    Path(args.claim).with_name(client.SNAPSHOT).write_text("{}")
    calls = []

    def post(method: str, url: str, *, body: bytes, **_kwargs: object) -> tuple[int, bytes]:
        calls.append(url)
        assert method == "POST" and url == "/attempts/test/complete"
        payload = json.loads(body)
        assert [file["path"] for file in payload["files"]] == [rel]
        assert (
            payload.get("reports", {}).get("result_recovery")
            == {None: "result.missing", b"{": "result.invalid", b'{"outcome":"done"}': None}[result]
        )
        data = {
            200: b'{"status":"succeeded"}',
            422: b'{"error":{"code":"studio.documents_incomplete","message":"Missing QA"}}',
            409: b'{"error":{"code":"attempt.stale"}}',
        }
        return server_status, data[server_status]

    def fail(failure: argparse.Namespace) -> int:
        assert failure.failure_class == "input"
        assert failure.reason == "studio.documents_incomplete"
        calls.append("fail")
        return 0

    monkeypatch.setattr(client, "call", post)
    monkeypatch.setattr(client, "cmd_fail", fail)
    assert client.cmd_collect(args) == 0
    assert calls == ["/attempts/test/complete"] + (["fail"] if server_status == 422 else [])
    assert (
        (folder / client.RESULT).read_bytes() if (folder / client.RESULT).exists() else None
    ) == result
    assert str(SCRIPTS) in sys.path
