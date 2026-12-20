"""The runner bundle and the footage worker stay inside the project's static checks.

Both were outside them: ruff skipped the whole runner tree, and mypy listed neither the runner's
packaging code nor the footage worker. A gap that opens again quietly is the failure this guards.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_ruff_checks_the_runner_for_defects() -> None:
    assert "runner" not in pyproject()["tool"]["ruff"].get("extend-exclude", [])
    settings = tomllib.loads((ROOT / "runner" / "ruff.toml").read_text(encoding="utf-8"))
    codes = set(settings["lint"]["select"])
    # Undefined names and import mistakes stop a session; those must never pass silently.
    assert {"E9", "F82", "F4"} <= codes


def test_mypy_checks_the_runner_packaging_and_the_footage_worker() -> None:
    files = set(pyproject()["tool"]["mypy"]["files"])
    assert {
        "workers/footage/src",
        "runner/scripts/build_bundle.py",
        "runner/scripts/compose_scene.py",
        "runner/scripts/studio_client.py",
        "runner/scripts/studio_package.py",
    } <= files
