#!/usr/bin/env python3
"""Vendor the editorial files the runner bundle ships, at one editorial commit.

    python3 scripts/sync_runner_content.py --editorial ../video-editorial [--commit REF]

The bundle holds two kinds of vendored file, both byte-identical copies of
``udienz/video-editorial``:

* ``runner/scripts``, ``runner/prompts``, ``runner/schemas``, ``runner/config`` and
  ``runner/templates``: the code, prompts, schemas, defaults and templates the package builder and
  the session use. They sit at the bundle root because that is where the session expects them.
* ``runner/content/.claude/{skills,agents}``: the skills and agents the session reads.

Everything is copied from a git ref of the editorial checkout, so uncommitted edits never leak into
a bundle, and every digest in ``runner/provenance.json`` is rewritten in the same run. Copying only
part of the tree is what made a bundle stop matching its provenance: the prompts changed upstream
and the recorded digests did not.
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
# Trees vendored at the bundle root: software and instructions the runner executes or reads.
VENDORED = ("scripts", "prompts", "schemas", "config", "templates")
# Trees vendored under content/: what a session reads as instructions.
CONTENT_TREES = (".claude/skills", ".claude/agents")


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
    listed = [name for tree in VENDORED for name in files_at(repo, commit, tree)]
    listed += [name for tree in CONTENT_TREES for name in files_at(repo, commit, tree)]
    if not listed:
        print("no content found; is --editorial an editorial checkout?", file=sys.stderr)
        return 2

    document = json.loads(PROVENANCE.read_text(encoding="utf-8"))
    overrides = set(document.get("engine_owned_paths", []))
    written: dict[str, str] = {}
    for name in listed:
        if name in overrides:
            continue
        data = git(repo, "show", f"{commit}:{name}")
        in_content = any(name.startswith(f"{tree}/") for tree in CONTENT_TREES)
        target = (CONTENT / name) if in_content else (BUNDLE / name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        key = f"content/{name}" if in_content else name
        written[key] = hashlib.sha256(data).hexdigest()

    stale: list[str] = []
    for tree in VENDORED:
        stale += [
            str(path.relative_to(BUNDLE))
            for path in (BUNDLE / tree).rglob("*")
            if path.is_file()
            and "__pycache__" not in path.parts
            and str(path.relative_to(BUNDLE)) not in written
            and str(path.relative_to(BUNDLE)) not in overrides
        ]
    stale += [
        str(path.relative_to(BUNDLE))
        for path in CONTENT.rglob("*")
        if path.is_file() and f"content/{path.relative_to(CONTENT)}" not in written
    ]
    stale = sorted(stale)
    if stale and not args.keep_stale:
        print("these files are not in the commit any more:", *stale, sep="\n  ", file=sys.stderr)
        return 1
    for name in stale:
        (BUNDLE / name).unlink()

    recorded = {k: v for k, v in document["files"].items() if k not in written}
    recorded.update(written)
    document["files"] = dict(sorted(recorded.items()))
    document["source_commit"] = commit
    upstream = list(document.get("upstream_paths") or [])
    for tree in (*VENDORED, *CONTENT_TREES):
        if tree not in upstream:
            upstream.append(tree)
    document["upstream_paths"] = upstream
    PROVENANCE.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(f"vendored {len(written)} files from {commit}")
    print(f"stale    {len(stale)} removed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
