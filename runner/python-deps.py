"""Resolve the host import path and check it under the package user's clean environment."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def import_path(excluded: Path) -> str:
    # Python expands even relative PYTHONPATH entries before exposing sys.path. Do not
    # forward the working directory, script directory or aliases of the session tree.
    blocked = excluded.resolve()
    skip = {Path(__file__).resolve().parent, Path.cwd().resolve()}
    paths = dict.fromkeys(Path(p).resolve() for p in sys.path if os.path.isabs(p))
    return os.pathsep.join(str(p) for p in paths if p not in skip and not p.is_relative_to(blocked))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("path").add_argument("--exclude", type=Path, required=True)
    commands.add_parser("check")
    args = parser.parse_args()
    if args.command == "path":
        print(import_path(args.exclude))
        return 0
    try:
        from jsonschema import Draft202012Validator  # type: ignore[import-untyped]  # noqa: F401
        from yaml import safe_load  # type: ignore[import-untyped]  # noqa: F401
    except ImportError as exc:
        print(f"{sys.executable}: {exc}; install PyYAML and jsonschema for PYTHON", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
