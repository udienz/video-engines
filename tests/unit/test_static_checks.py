"""The runner bundle and the footage worker stay inside the project's static checks.

Both were outside them: ruff skipped the whole runner tree, and mypy listed neither the runner's
packaging code nor the footage worker. A gap that opens again quietly is the failure this guards.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import yaml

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


def test_dell_node_workers_are_read_only() -> None:
    compose = yaml.safe_load(
        (ROOT / "examples" / "deployments" / "owner-homelab" / "compose.dell-node.yaml").read_text(
            encoding="utf-8"
        )
    )
    services = compose["services"]
    expected_tmpfs = {
        "worker-render": {"/tmp", "/opt/remotion/node_modules/.cache"},  # noqa: S108 - tmpfs path
        "worker-tts": {"/tmp"},  # noqa: S108 - tmpfs path, not a temp file
        "worker-footage": {"/tmp"},  # noqa: S108 - tmpfs path, not a temp file
    }
    for name, tmpfs_paths in expected_tmpfs.items():
        service = services[name]
        assert service["read_only"] is True, name
        assert tmpfs_paths <= set(service["tmpfs"]), name
    # Writable scratch stays mounted; only the home/cache paths are tmpfs.
    assert "/var/lib/ve-scratch/render:/var/lib/ve-scratch" in services["worker-render"]["volumes"]
    assert "/var/lib/ve-scratch/tts:/var/lib/ve-scratch" in services["worker-tts"]["volumes"]
    assert (
        "/var/lib/ve-scratch/footage:/var/lib/ve-scratch" in services["worker-footage"]["volumes"]
    )


def test_ci_workers_run_read_only_and_prove_it() -> None:
    overlay = yaml.safe_load(
        (ROOT / "infrastructure" / "compose" / "compose.read-only-render.yaml").read_text(
            encoding="utf-8"
        )
    )
    render = overlay["services"]["worker-render"]
    assert render["read_only"] is True
    expected_tmpfs = {
        "/tmp",  # noqa: S108 - tmpfs path, not a temp file
        "/var/lib/video-engines/scratch",
        "/opt/remotion/node_modules/.cache",
    }
    assert expected_tmpfs <= set(render["tmpfs"])
    tts = overlay["services"]["worker-tts"]
    assert tts["read_only"] is True
    assert {"/tmp", "/var/lib/video-engines/scratch"} <= set(tts["tmpfs"])  # noqa: S108

    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "compose.read-only-render.yaml" in makefile
    assert (
        "$(COMPOSE_READ_ONLY) --profile render up --detach --build --wait worker-render worker-tts"
        in makefile
    )

    workflow = (ROOT / ".github" / "workflows" / "release-validation.yml").read_text(
        encoding="utf-8"
    )
    assert "! touch /probe" in workflow
    assert "VE_RENDER_WITH_HYPERFRAMES=1" in workflow
    assert "--read-only --tmpfs /tmp --tmpfs /opt/remotion/node_modules/.cache" in workflow
    assert "--read-only --tmpfs /tmp --tmpfs /var/lib/ve-scratch" in workflow
    assert "bundle-hyperframes" in workflow
    assert "worker-footage:dev" in workflow
