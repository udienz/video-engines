#!/usr/bin/env python3
"""Copy the intake receipts that the non-agent sender wrote into this repository checkout.

The sender (a separate system user with a read-only deploy key) cannot push. After each run it
copies the receipts it wrote, with their paths relative to the repository root, into an output
folder. The scheduler runs this script on that folder, commits what it copied, and merges it
through a pull request.

Only these paths are accepted, as plain files of at most 1 MiB that parse as JSON:
  videos/<video_id>/handoffs/intake/*.json
  videos/<video_id>/artifacts.lock.json
  production-handoffs/intake/*.json
A path that escapes the folder, a symlink, a file of another kind, or a file whose content
differs from the one already in the repository is skipped and reported; nothing is overwritten.

Usage: python3 scripts/import_receipts.py <source folder> [--root <repo root>]
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

MAX_BYTES = 1024 * 1024
ALLOWED = (
    re.compile(r"videos/[a-z0-9][a-z0-9_-]*/handoffs/intake/[A-Za-z0-9._-]+\.json"),
    re.compile(r"videos/[a-z0-9][a-z0-9_-]*/artifacts\.lock\.json"),
    re.compile(r"production-handoffs/intake/[A-Za-z0-9._-]+\.json"),
)


def check(source: Path, path: Path) -> str | None:
    """Why this file cannot be imported, or None."""
    relative = path.relative_to(source).as_posix()
    if not any(p.fullmatch(relative) for p in ALLOWED):
        return "path not allowed"
    if path.is_symlink() or not path.is_file():
        return "not a plain file"
    if path.stat().st_size > MAX_BYTES:
        return "too large"
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return "not valid JSON"
    return None


def import_receipts(source: Path, root: Path) -> tuple[list[str], list[str]]:
    """Copy new receipts; return (copied, skipped with the reason)."""
    copied: list[str] = []
    skipped: list[str] = []
    if not source.is_dir() or source.is_symlink():
        raise SystemExit(f"error: {source} is not a folder")
    for path in sorted(p for p in source.rglob("*") if not p.is_dir()):
        relative = path.relative_to(source).as_posix()
        if (reason := check(source, path)) is not None:
            skipped.append(f"{relative}: {reason}")
            continue
        target = root / relative
        if target.exists():
            if target.read_bytes() != path.read_bytes():
                skipped.append(f"{relative}: differs from the file in the repository")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        copied.append(relative)
    return copied, skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    copied, skipped = import_receipts(args.source, args.root)
    for relative in copied:
        print(f"copied {relative}")
    for line in skipped:
        print(f"skipped {line}", file=sys.stderr)
    print(f"{len(copied)} copied, {len(skipped)} skipped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
