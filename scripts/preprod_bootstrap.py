#!/usr/bin/env python3
"""Publish the workflow definitions PREPROD needs, from inside the PREPROD api container.

    make preprod-bootstrap

PREPROD runs without OIDC, so `python -m ve_api.workflows publish` cannot be used: it requires
an owner subject together with a complete OIDC configuration. The definitions still need an
owner, so they are published under a fixed preprod identity. This script runs inside the api
image, where the packages and the database settings already are, and only reads the definition
files mounted read-only from `config/workflows`.

Intake starts `VE_INTAKE_WORKFLOW_KEY`, not the definition's file name, so the render definition
is also published under `production` and `production-render`; the acceptance package carries a
render bundle (docs/runbooks/production-intake.md).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from ve_api import workflows
from ve_api.config import ApiSettings
from ve_persistence.db import make_engine
from ve_shared.config import load_settings

# The fixed identity the definitions are published under. The Visual Lab names itself so its
# workflow history is not mistaken for an ephemeral PREPROD acceptance run.
OWNER = os.environ.get("VE_BOOTSTRAP_OWNER", "preprod-acceptance")
# Intake keys, and the definition each one starts. Every definition is also published under its
# own name, so a Studio handoff finds the keys it names.
INTAKE_KEYS = {
    "production": "production-render.json",
    "production-render": "production-render.json",
}


def main(argv: list[str] | None = None) -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "/workflows")
    definition = {path.name: path for path in sorted(root.glob("*.json"))}
    wanted: dict[str, Path] = {path.stem: path for path in definition.values()}
    for key, name in INTAKE_KEYS.items():
        wanted[key] = definition[name]
    settings = load_settings(ApiSettings)
    engine = make_engine(settings.database_url.get_secret_value())
    for key, path in wanted.items():
        version = workflows.publish(engine, key, json.loads(path.read_text()), OWNER)
        print(f"published {key} from {path.name} version {version}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
