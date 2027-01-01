#!/usr/bin/env python3
"""Write the release manifest of one running production control plane.

    python3 scripts/release_manifest.py --project video-engines-prod \\
        --runner /path/to/runner/current \\
        --db-container video-engines-prod-api-1 --out release-manifest.json

The manifest is the record the deployment is checked against afterwards: which source commit and
which immutable image ID each service ran, which runner bundle served the tasks, which database
migration was applied, a fingerprint of the non-secret configuration, and where to roll back to.
It names no secret value and no host path other than the runner release directory.

`--verify` reads a manifest back and fails when the running control plane no longer matches it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Configuration that changes behaviour but is not a secret. A secret file is hashed by nothing here.
CONFIG_KEYS = (
    "VE_ENVIRONMENT",
    "VE_IMAGE_TAG",
    "VE_PRODUCTION_NODE_NAME",
    "VE_STUDIO_ANIMATION_2D_ENABLED",
    "VE_PUBLISH_MODE",
)


def run(argv: list[str]) -> str:
    return subprocess.run(  # noqa: S603  (fixed argument lists, never a shell)
        argv, capture_output=True, check=True, text=True
    ).stdout


def source_commit() -> str:
    return run(["git", "-C", str(ROOT), "rev-parse", "HEAD"]).strip()


def images(project: str) -> dict[str, dict[str, str]]:
    """Every service of the Compose project with the image ID it is actually running."""
    names = run(
        [
            "docker",
            "ps",
            "--filter",
            f"label=com.docker.compose.project={project}",
            "--format",
            "{{.Names}}",
        ]
    ).split()
    found: dict[str, dict[str, str]] = {}
    for name in sorted(names):
        service = run(
            [
                "docker",
                "inspect",
                "--format",
                '{{index .Config.Labels "com.docker.compose.service"}}',
                name,
            ]
        ).strip()
        image = run(["docker", "inspect", "--format", "{{.Image}}", name]).strip()
        tag = run(["docker", "inspect", "--format", "{{.Config.Image}}", name]).strip()
        if service:
            found[service] = {"container": name, "image": tag, "image_id": image}
    return found


def runner(release_dir: Path) -> dict[str, object]:
    """The runner bundle that served tasks: its version, engine commit, content and digest."""
    doc = json.loads((release_dir / "manifest.json").read_text(encoding="utf-8"))
    return {
        "directory": str(release_dir),
        "bundle_version": doc.get("bundle_version"),
        "engine_commit": doc.get("engine_commit"),
        "content": doc.get("content_source"),
        "manifest_sha256": hashlib.sha256((release_dir / "manifest.json").read_bytes()).hexdigest(),
        "files": len(doc.get("files") or {}),
    }


def migration(container: str) -> str | None:
    """The Alembic revision the production database is on, read through a running container."""
    try:
        out = run(
            [
                "docker",
                "exec",
                container,
                "python",
                "-c",
                # The services read the URL from a secret file, not from the environment.
                "import os, psycopg; "
                "url = os.environ.get('VE_DATABASE_URL') or "
                "open('/run/secrets/ve_database_url', encoding='utf-8').read().strip(); "
                "c = psycopg.connect(url); "
                "print(c.execute('select version_num from alembic_version').fetchone()[0])",
            ]
        )
    except (OSError, subprocess.CalledProcessError, KeyError):
        return None
    return out.strip() or None


def config_fingerprint(env_file: Path) -> str:
    """sha256 over the non-secret configuration, so a value change is visible without the value."""
    lines = []
    for line in env_file.read_text(encoding="utf-8").splitlines():
        key, _, value = line.strip().partition("=")
        if key in CONFIG_KEYS:
            lines.append(f"{key}={value}")
    return hashlib.sha256("\n".join(sorted(lines)).encode()).hexdigest()


def drift(recorded: dict[str, object], current: dict[str, object]) -> list[str]:
    """The recorded parts of a manifest that no longer match the running control plane."""
    return [
        key
        for key in ("source_commit", "images", "runner")
        if recorded.get(key) != current.get(key)
    ]


def manifest(args: argparse.Namespace) -> dict[str, object]:
    return {
        "schema_version": 1,
        "environment": args.environment,
        "source_commit": args.commit or source_commit(),
        "images": images(args.project),
        "runner": runner(Path(args.runner).resolve()),
        "database": {
            "alembic_version": migration(args.db_container) if args.db_container else None
        },
        "config_fingerprint": config_fingerprint(Path(args.env_file)),
        "contract": {"schemas": args.contract},
        "evidence": {"tests": args.tests, "acceptance": args.acceptance},
        "rollback": {"image_tag": args.rollback_tag, "runner": args.rollback_runner},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="video-engines-prod")
    parser.add_argument(
        "--runner",
        default=os.environ.get("VE_RUNNER_CURRENT", "runner"),
        help="the runner release directory (default: $VE_RUNNER_CURRENT, else ./runner)",
    )
    parser.add_argument(
        "--db-container",
        default="video-engines-prod-api-1",
        help="running container with VE_DATABASE_URL, used to read the Alembic revision",
    )
    parser.add_argument("--env-file", default=str(ROOT / ".env"))
    parser.add_argument("--environment", default="prod")
    parser.add_argument("--commit", default=None)
    parser.add_argument("--contract", default=None, help="capability/contract version label")
    parser.add_argument("--tests", default=None, help="test evidence: CI run or command")
    parser.add_argument("--acceptance", default=None, help="acceptance record this release passed")
    parser.add_argument("--rollback-tag", default=None, help="image tag to go back to")
    parser.add_argument("--rollback-runner", default=None, help="runner bundle to go back to")
    parser.add_argument("--out", default=None, help="write the manifest here instead of stdout")
    parser.add_argument("--verify", default=None, help="check a written manifest against this host")
    args = parser.parse_args()

    if args.verify:
        recorded = json.loads(Path(args.verify).read_text(encoding="utf-8"))
        current = manifest(args)
        changed = drift(recorded, current)
        if changed:
            print(f"drift: {changed}", file=sys.stderr)
            return 1
        print("manifest matches the running control plane")
        return 0

    doc = json.dumps(manifest(args), indent=2, sort_keys=True) + "\n"
    if args.out:
        Path(args.out).write_text(doc, encoding="utf-8")
        print(f"manifest {args.out}")
    else:
        print(doc, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
