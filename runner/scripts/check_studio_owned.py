#!/usr/bin/env python3
"""Fail when a change edits the files of a Video that Video Studio owns.

    python3 scripts/check_studio_owned.py --base origin/main

A Video listed in ``config/studio-owned.txt`` (one id per line, ``#`` starts a comment) is edited
in Studio, not in Git: its folder ``videos/<id>/`` is a copy that Studio writes. A change that
touches any path under it is refused, so the two cannot drift apart. CI runs the same check as a
test (``tests/test_studio_owned.py``, on pull requests) because the workflow file is not editable
with the token that publishes this repo; a dedicated job can replace it.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / "config" / "studio-owned.txt"


def owned_ids(text: str) -> set[str]:
    ids = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            ids.add(line)
    return ids


def violations(changed: list[str], owned: set[str]) -> list[str]:
    bad = []
    for path in changed:
        parts = path.split("/")
        if len(parts) >= 3 and parts[0] == "videos" and parts[1] in owned:
            bad.append(path)
    return bad


def git(*args: str, root: Path = ROOT) -> str:
    return subprocess.run(
        ["git", "-c", "core.quotePath=false", *args],
        cwd=root, check=True, capture_output=True, text=True,
    ).stdout


def protected_ids(base: str, root: Path = ROOT) -> set[str]:
    """The ids of the base branch and of this change: the change cannot unlock what it edits."""
    ids = set()
    shown = subprocess.run(
        ["git", "show", f"{base}:config/studio-owned.txt"], cwd=root, capture_output=True, text=True
    )
    if shown.returncode == 0:
        ids |= owned_ids(shown.stdout)
    elif "does not exist" not in shown.stderr and "exists on disk, but not in" not in shown.stderr:
        raise RuntimeError(f"cannot read the list at {base}: {shown.stderr.strip()}")
    head = root / "config" / "studio-owned.txt"
    if head.is_file():
        ids |= owned_ids(head.read_text(encoding="utf-8"))
    return ids


def changed_paths(base: str, root: Path = ROOT) -> list[str]:
    """Every path the change touches: NUL-separated and without rename detection, so a moved
    file reports its old path too."""
    out = git("diff", "-z", "--no-renames", "--name-only", f"{base}...HEAD", root=root)
    return [path for path in out.split("\0") if path]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True, help="the branch the change merges into")
    args = parser.parse_args(argv)
    try:
        owned = protected_ids(args.base)
        diff = changed_paths(args.base) if owned else []
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"cannot check the change: {exc}", file=sys.stderr)
        return 2  # fail closed
    bad = violations(diff, owned)
    for path in bad:
        print(f"{path}: this Video is owned by Studio; edit it there", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
