"""``python -m ve_artifacts init``: mark a directory as the artifact store.

Run it once on the real store, after the share is mounted. Services refuse a directory
without the markers, so a missing mount is reported instead of silently filled.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from ve_artifacts.filesystem import FilesystemStore
from ve_artifacts.store import StorageError

DEFAULT_ROOT = "/var/lib/video-engines/artifacts"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ve_artifacts")
    parser.add_argument("command", choices=("init", "check"))
    parser.add_argument(
        "--root", type=Path, default=Path(os.environ.get("VE_STORAGE_DIR", DEFAULT_ROOT))
    )
    args = parser.parse_args(argv)
    store = FilesystemStore(args.root)
    try:
        if args.command == "init":
            store.initialize()
        store.check(writable=("staging", "objects"))
    except StorageError as exc:
        print(f"error: {exc.code}: {exc.message}", file=sys.stderr)
        return 1
    print(f"store ready ({args.command})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
