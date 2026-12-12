"""Decide whether a change needs the full CI or only the documentation check.

CI calls this with the two commits to compare and appends the printed lines to
``$GITHUB_OUTPUT``:

    python3 scripts/ci_changes.py --base <sha> --head <sha>

    full=true      something other than documentation changed, or the change
                   could not be determined: run everything
    full=false     only documentation-like files changed: run the cheap
                   documentation check and skip the heavy jobs
    images=true    something that can change what the images contain or how the
                   topology boots changed: build the images and boot it. Changes
                   limited to documentation and ``tests/`` do not need it.

The rule is deliberately narrow. Anything not listed below, including workflow
files, scripts, configuration, Dockerfiles, and ``uv.lock``, counts as code.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence

# Files that cannot change what the code does or how the images build.
DOCUMENTATION_PATTERNS = (
    "*.md",
    "docs/*",
    "LICENSE*",
    ".editorconfig",
    ".gitignore",
)
# Test files are not copied into any image (see .dockerignore), so a change that touches only
# these and documentation cannot change what the compose job builds or boots.
IMAGE_NEUTRAL_PREFIXES = ("tests/",)
NULL_SHA = "0" * 40
SHA = re.compile(r"[0-9a-f]{7,64}")


def is_documentation(path: str) -> bool:
    # fnmatch's "*" also matches "/", so "docs/*" covers every depth below docs/.
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in DOCUMENTATION_PATTERNS)


def needs_full_ci(paths: Iterable[str] | None) -> bool:
    """True for any non-documentation file, for an empty list, and when the list is unknown."""
    if paths is None:
        return True
    changed = [p for p in paths if p]
    return not changed or not all(is_documentation(p) for p in changed)


def needs_images(paths: Iterable[str] | None) -> bool:
    """True unless every changed file is documentation or a test; unknown means true."""
    if paths is None:
        return True
    changed = [p for p in paths if p]
    return not changed or not all(
        is_documentation(p) or p.startswith(IMAGE_NEUTRAL_PREFIXES) for p in changed
    )


def changed_files(base: str, head: str) -> list[str] | None:
    """Paths that differ between two commits, or None when git cannot tell."""
    if base == NULL_SHA or not SHA.fullmatch(base) or not SHA.fullmatch(head):
        return None  # also keeps anything that is not a plain SHA out of the git command line
    result = subprocess.run(  # noqa: S603  (both arguments were validated as hex above)
        ["git", "diff", "--name-only", "--no-renames", base, head],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout.splitlines()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="")
    args = parser.parse_args(argv)
    files = changed_files(args.base, args.head)
    full = needs_full_ci(files)
    print(f"full={'true' if full else 'false'}")
    print(f"images={'true' if needs_images(files) else 'false'}")
    reason = "changed files unknown" if files is None else f"{len(files)} changed file(s)"
    print(f"{reason}: {'full CI' if full else 'documentation check only'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
