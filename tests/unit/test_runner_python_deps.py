"""Exercise the package interpreter with and without host-provisioned dependencies."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import jsonschema
import yaml

RUNNER = Path(__file__).resolve().parents[2] / "runner"


def test_sanitized_package_imports(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(runs)
    (runs / "yaml.py").write_text("raise RuntimeError('session import')")
    # -S makes the real packages available only via the host's explicit path.
    host = [alias, runs, Path(yaml.__file__).parents[1], Path(jsonschema.__file__).parents[1]]
    command = [sys.executable, "-S", str(RUNNER / "python-deps.py")]
    path = subprocess.check_output(
        [*command, "path", "--exclude", str(runs)],
        env={"PYTHONPATH": os.pathsep.join(map(str, host))},
        text=True,
    ).strip()
    entries = path.split(os.pathsep)
    assert not {str(alias), str(runs), str(RUNNER)}.intersection(entries)
    assert entries == list(dict.fromkeys(entries))
    clean = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "PYTHONPATH": path}
    subprocess.run([*command, "check"], env=clean, check=True)
    subprocess.run(
        [sys.executable, "-S", str(RUNNER / "scripts/studio_package.py"), "--help"],
        env=clean,
        check=True,
    )


def test_missing_dependencies_stop_before_claim(tmp_path: Path) -> None:
    python = tmp_path / "python"
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "$@"\n')
    python.chmod(0o755)
    runs = tmp_path / "runs"
    result = subprocess.run(
        ["bash", str(RUNNER / "run-runner.sh")],
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            "ALLOW_SAME_USER": "1",
            "PYTHON": str(python),
            "RUN_ROOT": str(runs),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "install PyYAML and jsonschema" in result.stderr
    assert not runs.exists()
