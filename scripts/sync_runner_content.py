#!/usr/bin/env python3
"""Vendor the editorial runtime content the Studio session reads into ``runner/content``.

    python3 scripts/sync_runner_content.py --editorial ../video-editorial [--commit REF]

The runner builds the session workspace from the release bundle, so the skills and agents a
session reads must travel with the bundle. ``scripts/``, ``schemas/``, ``config/`` and
``templates/`` are already vendored; this script brings the rest: ``.claude/skills`` and
``.claude/agents``.

Copies from a git ref of the editorial checkout, so uncommitted edits never leak into a bundle.
Writes the digests into ``runner/provenance.json`` and refreshes ``source_commit`` when every
vendored tree comes from the same commit.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "runner"
CONTENT = BUNDLE / "content"
PROVENANCE = BUNDLE / "provenance.json"
# The parts of the editorial tree that are software or runtime content: what a session reads.
TREES = (".claude/skills", ".claude/agents")


def git(repo: Path, *arguments: str) -> bytes:
    return subprocess.run(  # noqa: S603 - fixed argument list, no shell
        ["git", "-C", str(repo), *arguments],  # noqa: S607
        capture_output=True,
        check=True,
    ).stdout


def files_at(repo: Path, commit: str, tree: str) -> list[str]:
    out = git(repo, "ls-tree", "-r", "--name-only", commit, "--", tree).decode()
    return [line for line in out.splitlines() if line]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editorial", required=True, help="editorial checkout to copy from")
    parser.add_argument(
        "--commit", default="origin/main", help="git ref to copy (default origin/main)"
    )
    parser.add_argument("--keep-stale", action="store_true", help="do not fail on stale files")
    args = parser.parse_args()

    repo = Path(args.editorial).resolve()
    commit = git(repo, "rev-parse", args.commit).decode().strip()
    listed = [name for tree in TREES for name in files_at(repo, commit, tree)]
    if not listed:
        print("no content found; is --editorial an editorial checkout?", file=sys.stderr)
        return 2

    written: dict[str, str] = {}
    for name in listed:
        data = git(repo, "show", f"{commit}:{name}")
        target = CONTENT / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written[f"content/{name}"] = hashlib.sha256(data).hexdigest()

    stale = sorted(
        str(path.relative_to(BUNDLE))
        for path in CONTENT.rglob("*")
        if path.is_file() and f"content/{path.relative_to(CONTENT)}" not in written
    )
    if stale and not args.keep_stale:
        print("these files are not in the commit any more:", *stale, sep="\n  ", file=sys.stderr)
        return 1
    for name in stale:
        (BUNDLE / name).unlink()

    document = json.loads(PROVENANCE.read_text(encoding="utf-8"))
    recorded = {k: v for k, v in document["files"].items() if not k.startswith("content/")}
    recorded.update(written)
    document["files"] = dict(sorted(recorded.items()))
    document["source_commit"] = commit
    upstream = list(document.get("upstream_paths") or [])
    for tree in (".claude/skills", ".claude/agents"):
        if tree not in upstream:
            upstream.append(tree)
    document["upstream_paths"] = upstream
    PROVENANCE.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(f"content {len(written)} files from {commit}")
    print(f"stale   {len(stale)} removed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
