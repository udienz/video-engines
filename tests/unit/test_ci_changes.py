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


def test_the_script_prints_every_output_line(capsys: pytest.CaptureFixture[str]) -> None:
    assert ci.main(["--base", "", "--head", ""]) == 0
    captured = capsys.readouterr()
    assert captured.out.split() == [
        "full=true",
        "backend=true",
        "frontend=true",
        "api=true",
        "images=true",
        "compose=true",
        "render=false",
        "integration=all",
    ]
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


# The job-level classification: which of the five PR jobs a change turns on.
@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        # Documentation only: no job beyond the documentation check.
        (["README.md", "docs/testing/README.md"], (False, False, False, False, False)),
        # Backend only: lint, types, tests, migrations; no dashboard, no images, no compose.
        (
            ["services/orchestrator/src/ve_orchestrator/publication.py"],
            (True, False, False, False, False),
        ),
        (
            ["packages/persistence/src/ve_persistence/migrations/versions/0002_x.py"],
            (True, False, False, False, False),
        ),
        # Tests only still run the backend suite; they cannot change an image.
        (["tests/integration/test_intake.py"], (True, False, False, False, False)),
        # Frontend only: dashboard checks and the backend suite for its fixtures and API export.
        (["apps/dashboard/src/ui/App.tsx"], (True, True, False, False, False)),
        (["pnpm-lock.yaml"], (True, True, False, False, False)),
        # The API or a contract: the dashboard client must still compile.
        (["services/api/src/ve_api/owner.py"], (True, False, True, False, False)),
        (["packages/contracts/src/ve_contracts/narration.py"], (True, False, True, False, False)),
        # Image inputs: build the images; a Dockerfile anywhere counts.
        (["uv.lock"], (True, False, False, True, False)),
        (["infrastructure/docker/python-service.Dockerfile"], (True, False, False, True, False)),
        (["workers/render/remotion/package-lock.json"], (True, False, False, True, False)),
        # Compose topology: validate the configuration and build the images it names.
        (["infrastructure/compose/compose.dev.yaml"], (True, False, False, True, True)),
        # A change nothing knows about turns every job on, so no new directory skips its checks.
        (["newtopdir/thing.txt"], (True, True, True, True, True)),
    ],
)
def test_the_classification_selects_the_jobs(paths: list[str], expected: tuple[bool, ...]) -> None:
    result = ci.classify(paths)
    assert (result.backend, result.frontend, result.api, result.images, result.compose) == expected


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        # Only render-family image inputs: the render and TTS images alone.
        (
            ["infrastructure/docker/worker-render.Dockerfile"],
            (True, False, False, True, False, True),
        ),
        (["workers/render/remotion/package-lock.json"], (True, False, False, True, False, True)),
        # A shared input reaches every image, so everything is built.
        (["uv.lock"], (True, False, False, True, False, False)),
        (["infrastructure/compose/compose.dev.yaml"], (True, False, False, True, True, False)),
        (["services/api/src/ve_api/app.py"], (True, False, True, False, False, False)),
    ],
)
def test_the_render_images_are_built_alone_only_when_nothing_else_can_change(
    paths: list[str], expected: tuple[bool, ...]
) -> None:
    result = ci.classify(paths)
    assert (
        result.backend,
        result.frontend,
        result.api,
        result.images,
        result.compose,
        result.render,
    ) == expected


# A pull request runs the integration tests it changes; the whole suite runs on a release tag.
@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["services/api/src/ve_api/owner.py"], ""),
        (
            ["tests/integration/test_b.py", "README.md", "tests/integration/test_a.py"],
            "tests/integration/test_a.py tests/integration/test_b.py",
        ),
        # A shared fixture can break any of them.
        (["tests/integration/conftest.py", "tests/integration/test_a.py"], "all"),
        (["tests/integration/test_a.py;id.py"], "all"),  # reaches a shell: never passed through
        (["newtopdir/thing.txt"], "all"),
        (None, "all"),
    ],
)
def test_a_pull_request_runs_only_the_integration_tests_it_changes(
    paths: list[str] | None, expected: str
) -> None:
    assert ci.classify(paths).integration == expected


def test_an_unknown_change_turns_every_job_on() -> None:
    for paths in (None, [], [""]):
        result = ci.classify(paths)
        assert (
            result.backend and result.frontend and result.api and result.images and result.compose
        )
