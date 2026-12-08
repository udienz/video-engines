"""``python -m ve_artifacts init``: mark a directory or an S3 bucket as the artifact store.

Run it once on the real store, after the share is mounted (or with ``VE_STORAGE_BACKEND=s3`` and
the ``VE_STORAGE_S3_*`` settings, which also creates the bucket). Services refuse a store
without the markers, so a missing mount or an empty bucket is reported instead of silently filled.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from ve_artifacts.filesystem import FilesystemStore
from ve_artifacts.s3 import S3Config, S3Store
from ve_artifacts.store import StorageError

DEFAULT_ROOT = "/var/lib/video-engines/artifacts"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ve_artifacts")
    parser.add_argument("command", choices=("init", "check"))
    parser.add_argument(
        "--root", type=Path, default=Path(os.environ.get("VE_STORAGE_DIR", DEFAULT_ROOT))
    )
    args = parser.parse_args(argv)
    store: FilesystemStore | S3Store
    if os.environ.get("VE_STORAGE_BACKEND", "filesystem") == "s3":
        try:
            store = S3Store(
                S3Config(
                    endpoint=os.environ["VE_STORAGE_S3_ENDPOINT"],
                    bucket=os.environ.get("VE_STORAGE_S3_BUCKET", "video-engines-artifacts"),
                    region=os.environ.get("VE_STORAGE_S3_REGION", "us-east-1"),
                    access_key=os.environ["VE_STORAGE_S3_ACCESS_KEY"],
                    secret_key=os.environ["VE_STORAGE_S3_SECRET_KEY"],
                )
            )
        except KeyError as exc:
            print(f"error: {exc.args[0]} is not set", file=sys.stderr)
            return 1
    else:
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
