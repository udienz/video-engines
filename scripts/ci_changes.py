"""Decide which CI jobs a change needs.

CI calls this with the two commits to compare and appends the printed lines to
``$GITHUB_OUTPUT``:

    python3 scripts/ci_changes.py --base <sha> --head <sha>

    full=true      something other than documentation changed, or the change
                   could not be determined: run the backend checks
    backend=true   backend code, tests, or an unknown file changed: lint, types,
                   unit/contract/integration tests, migrations
    frontend=true  the dashboard or its toolchain changed: dashboard checks
    api=true       the API or a contract changed: dashboard compatibility checks too
    images=true    something that can change what the images contain or how the
                   topology boots changed: build the images
    compose=true   the Compose topology or an image input changed: validate the
                   Compose configuration
    render=true    every image input that changed belongs to the render family:
                   build the render and TTS images only, not the whole topology
    integration=   the integration tests to run: "all" (a release tag, a run by
                   hand, an unknown change, or a shared fixture), the changed test
                   files, or nothing

The rule is deliberately conservative. A path that matches no known prefix counts
as unknown, and an unknown change turns every job on, so a new directory can never
silently skip its checks.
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
# these and documentation cannot change what the images build.
IMAGE_NEUTRAL_PREFIXES = ("tests/",)
INTEGRATION_PREFIX = "tests/integration/"
INTEGRATION_TEST = re.compile(r"tests/integration/test_\w+\.py")
NULL_SHA = "0" * 40
SHA = re.compile(r"[0-9a-f]{7,64}")

# Prefixes whose changes need the backend checks. "backend" means anything that can change a Python
# service, worker, package, or the toolchain that builds and tests them.
BACKEND_PREFIXES = (
    "services/",
    "packages/",
    "workers/",
    "scripts/",
    "config/",
    "tests/",
    "runner/",
    ".claude/",
    ".github/",
)
BACKEND_FILES = (
    "pyproject.toml",
    "uv.lock",
    "Makefile",
    "Dockerfile",
    ".dockerignore",
)
# The dashboard, its lockfile, and the generated client all need the dashboard checks.
FRONTEND_PREFIXES = ("apps/dashboard/",)
FRONTEND_FILES = ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", ".npmrc")
# A change here can change the OpenAPI schema or the generated client, so the dashboard checks
# must prove the client still compiles against it.
API_PREFIXES = ("services/api/", "packages/contracts/")
# Inputs of the container images: Dockerfiles, the Docker context, lockfiles used at build
# time, the render worker's Node dependencies, and the Compose files that define the images.
IMAGE_PREFIXES = (
    "infrastructure/docker/",
    "workers/render/remotion/",
    "workers/render/local/",
)
IMAGE_FILES = (
    "Dockerfile",
    ".dockerignore",
    "uv.lock",
    "pyproject.toml",
)
COMPOSE_PREFIXES = ("infrastructure/compose/",)
# A change that can only reach the render family of images: its sources, its Node dependencies,
# and its own Dockerfiles. Every other image input (uv.lock, the shared base, Compose) is shared,
# so an image change that touches one of those builds everything.
RENDER_PREFIXES = ("workers/render/",)
RENDER_FILES = (
    "infrastructure/docker/worker-render.Dockerfile",
    "infrastructure/docker/worker-tts.Dockerfile",
)


def is_documentation(path: str) -> bool:
    # fnmatch's "*" also matches "/", so "docs/*" covers every depth below docs/.
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in DOCUMENTATION_PATTERNS)


def _matches(path: str, prefixes: Iterable[str], files: Iterable[str]) -> bool:
    return (
        path in files or path.startswith(tuple(prefixes)) or path.rsplit("/", 1)[-1] == "Dockerfile"
    )


def _known(path: str) -> bool:
    if is_documentation(path):
        return True
    return (
        _matches(path, BACKEND_PREFIXES, BACKEND_FILES)
        or _matches(path, FRONTEND_PREFIXES, FRONTEND_FILES)
        or _matches(path, IMAGE_PREFIXES, IMAGE_FILES)
        or path.startswith(COMPOSE_PREFIXES)
    )


class Classification:
    """What the changed paths need. Unknown paths turn every flag on."""

    __slots__ = ("api", "backend", "compose", "frontend", "images", "integration", "render")

    def __init__(
        self,
        *,
        backend: bool,
        frontend: bool,
        api: bool,
        images: bool,
        compose: bool,
        render: bool = False,
        integration: str = "",
    ) -> None:
        self.backend = backend
        self.frontend = frontend
        self.api = api
        self.images = images
        self.compose = compose
        # images with render=True needs only the render worker and the TTS worker.
        self.render = render
        self.integration = integration

    @property
    def full(self) -> bool:
        """True when the backend checks run."""
        return self.backend

    def as_output(self) -> list[str]:
        return [
            f"full={_flag(self.full)}",
            f"backend={_flag(self.backend)}",
            f"frontend={_flag(self.frontend)}",
            f"api={_flag(self.api)}",
            f"images={_flag(self.images)}",
            f"compose={_flag(self.compose)}",
            f"render={_flag(self.render)}",
            f"integration={self.integration}",
        ]


def _flag(value: bool) -> str:
    return "true" if value else "false"


def _everything() -> Classification:
    return Classification(
        backend=True, frontend=True, api=True, images=True, compose=True, integration="all"
    )


def _integration(changed: Iterable[str]) -> str:
    """The changed test files, or "all" when something they share changed."""
    found = sorted(p for p in changed if p.startswith(INTEGRATION_PREFIX))
    return " ".join(found) if all(INTEGRATION_TEST.fullmatch(p) for p in found) else "all"


def classify(paths: Iterable[str] | None) -> Classification:
    """Classify the changed paths. Unknown or empty means every job runs."""
    if paths is None:
        return _everything()
    changed = [p for p in paths if p]
    if not changed:
        return _everything()
    if all(is_documentation(p) for p in changed):
        return Classification(backend=False, frontend=False, api=False, images=False, compose=False)
    unknown = [p for p in changed if not _known(p)]
    if unknown:
        return _everything()
    images = any(
        _matches(p, IMAGE_PREFIXES, IMAGE_FILES) or p.startswith(COMPOSE_PREFIXES) for p in changed
    )
    return Classification(
        backend=True,
        frontend=any(_matches(p, FRONTEND_PREFIXES, FRONTEND_FILES) for p in changed),
        api=any(_matches(p, API_PREFIXES, ()) for p in changed),
        images=images,
        compose=any(p.startswith(COMPOSE_PREFIXES) for p in changed),
        render=images
        and all(
            is_documentation(p)
            or p.startswith(IMAGE_NEUTRAL_PREFIXES)
            or _matches(p, RENDER_PREFIXES, RENDER_FILES)
            for p in changed
        ),
        integration=_integration(changed),
    )


def needs_full_ci(paths: Iterable[str] | None) -> bool:
    """True for any non-documentation file, for an empty list, and when the list is unknown."""
    return classify(paths).backend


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
    result = classify(files)
    for line in result.as_output():
        print(line)
    reason = "changed files unknown" if files is None else f"{len(files)} changed file(s)"
    jobs = [
        name
        for name in ("backend", "frontend", "api", "images", "compose")
        if getattr(result, name)
    ]
    print(f"{reason}: {', '.join(jobs) if jobs else 'documentation check only'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
