"""This repository stands on its own: no code or configuration reaches into a workspace.

Editorial and engines meet through contracts (schemas, fixtures, HTTP), never through a path to
the other repository's checkout. Prose may name the other repositories; code and configuration
may not point at them.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN = (
    "claude-project",
    "project/video-engines",
    "repos/video-editorial",
    "repos/video-engines",
    "VE_WORKSPACE_ROOT",
    "/home/mahyuddin",
)
CODE = (".py", ".sh", ".yaml", ".yml", ".toml", ".mjs", ".js", ".ts", ".tsx", ".json")
NAMES = ("Makefile", "Dockerfile")
# Tests and docs may quote a path as data; this file lists them.
SKIP = ("tests/unit/test_standalone.py", "uv.lock", "package-lock.json", "pnpm-lock.yaml")


def tracked() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    return [
        ROOT / p
        for p in out
        if p not in SKIP and (p.endswith(CODE) or Path(p).name.endswith(NAMES))
    ]


def test_no_code_or_configuration_names_a_workspace_path() -> None:
    found = []
    for path in tracked():
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        found += [f"{path.relative_to(ROOT)}: {word}" for word in FORBIDDEN if word in text]
    assert not found, "\n".join(found)
