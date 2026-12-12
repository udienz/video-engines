from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_changes.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ci_changes", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["ci_changes"] = module
    spec.loader.exec_module(module)
    return module


ci = load()


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "docs/README.md",
        "docs/architecture/task-execution.md",
        "docs/visualizations/diagram.svg",
        "services/orchestrator/README.md",
        "LICENSE",
        "LICENSE.txt",
        ".editorconfig",
        ".gitignore",
    ],
)
def test_documentation_paths_do_not_need_the_full_ci(path: str) -> None:
    assert ci.needs_full_ci([path]) is False


@pytest.mark.parametrize(
    "path",
    [
        "services/orchestrator/src/ve_orchestrator/app.py",
        "tests/unit/test_scheduling.py",
        "pyproject.toml",
        "uv.lock",
        "Makefile",
        "config/.env.example",
        "infrastructure/docker/python-service.Dockerfile",
        "infrastructure/compose/compose.dev.yaml",
        ".dockerignore",
        ".github/workflows/ci.yml",
        "scripts/check_docs.py",
        "packages/persistence/src/ve_persistence/migrations/versions/0004_x.py",
        "docs.py",  # a file whose name merely starts with docs
        "mydocs/notes.txt",
    ],
)
def test_anything_else_runs_the_full_ci(path: str) -> None:
    assert ci.needs_full_ci([path]) is True


def test_one_code_file_among_documents_runs_the_full_ci() -> None:
    assert ci.needs_full_ci(["README.md", "docs/a.md", "Makefile"]) is True
    assert ci.needs_full_ci(["README.md", "docs/a.md"]) is False


def test_an_unknown_or_empty_change_runs_the_full_ci() -> None:
    assert ci.needs_full_ci(None) is True
    assert ci.needs_full_ci([]) is True
    assert ci.needs_full_ci([""]) is True


@pytest.mark.parametrize(
    ("base", "head"),
    [
        ("", "abcdef1"),
        ("0" * 40, "abcdef1"),
        ("abcdef1", ""),
        ("--output=x", "abcdef1"),
        ("abcdef1", "main; rm -rf"),
    ],
)
def test_missing_commits_mean_unknown(base: str, head: str) -> None:
    assert ci.changed_files(base, head) is None


def git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.strip()


def test_changed_files_reads_a_real_diff_and_survives_a_bad_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text("x = 1\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "one")
    first = git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "n.md").write_text("# n\n")
    (tmp_path / "README.md").write_text("# r\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "two")
    second = git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "a.py").write_text("x = 2\n")
    git(tmp_path, "commit", "-qam", "three")
    third = git(tmp_path, "rev-parse", "HEAD")

    monkeypatch.chdir(tmp_path)
    assert sorted(ci.changed_files(first, second) or []) == ["README.md", "docs/n.md"]
    assert ci.needs_full_ci(ci.changed_files(first, second)) is False
    assert ci.needs_full_ci(ci.changed_files(second, third)) is True
    assert ci.changed_files("deadbeef" * 5, third) is None  # not a commit: unknown, so full CI


def test_the_script_prints_the_output_line(capsys: pytest.CaptureFixture[str]) -> None:
    assert ci.main(["--base", "", "--head", ""]) == 0
    captured = capsys.readouterr()
    assert captured.out.split() == ["full=true", "images=true"]
    assert "unknown" in captured.err


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["tests/integration/test_intake.py"], False),
        (["tests/unit/test_x.py", "README.md"], False),
        (["tests/unit/test_x.py", "services/api/src/ve_api/app.py"], True),
        (["infrastructure/compose/compose.dev.yaml"], True),
        (["testsuite/notes.txt"], True),  # a name that merely starts with "tests"
        ([], True),
        (None, True),
    ],
)
def test_the_images_are_built_unless_only_tests_or_documentation_changed(
    paths: list[str] | None, expected: bool
) -> None:
    assert ci.needs_images(paths) is expected
