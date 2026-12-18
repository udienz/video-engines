"""The runner writes the result file a session forgot, so its work is not thrown away."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "runner" / "run-session.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_session_result", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_session_result"] = module
    spec.loader.exec_module(module)
    return module


session = load()


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """A workspace like the one the runner prepares: a git checkout of the bundle."""
    folder = tmp_path / "work"
    (folder / "videos" / "demo_id_short_std").mkdir(parents=True)
    (folder / "README.md").write_text("bundle content\n")
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "add", "-A"],
        cwd=folder,
        check=True,
    )
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "base"],
        cwd=folder,
        check=True,
    )
    return folder


def test_a_written_result_is_left_alone(work: Path) -> None:
    (work / ".studio").mkdir()
    (work / ".studio" / "result.json").write_text('{"outcome": "done", "reason": "written"}')
    assert session.recover_result(work) is None
    assert json.loads((work / ".studio" / "result.json").read_text())["reason"] == "written"


def test_work_without_a_result_finishes_as_done(work: Path) -> None:
    (work / "videos" / "demo_id_short_std" / "handoff.md").write_text("# handoff\n")
    assert session.recover_result(work) == "done"
    result = json.loads((work / ".studio" / "result.json").read_text())
    assert result["outcome"] == "done"
    assert "without a result file" in result["reason"]


def test_a_session_that_changed_nothing_asks_for_a_person(work: Path) -> None:
    (work / ".studio").mkdir()
    (work / ".studio" / "image-costs.jsonl").write_text("{}\n")
    assert session.recover_result(work) == "needs_human"
    result = json.loads((work / ".studio" / "result.json").read_text())
    assert result["outcome"] == "needs_human"
