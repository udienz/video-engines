#!/usr/bin/env python3
"""Publish the workflow definitions PREPROD needs, from inside the PREPROD api container.

    make preprod-bootstrap

PREPROD runs without OIDC, so `python -m ve_api.workflows publish` cannot be used: it requires
an owner subject together with a complete OIDC configuration. The definitions still need an
owner, so they are published under a fixed preprod identity. This script runs inside the api
image, where the packages and the database settings already are, and only reads the definition
files mounted read-only from `config/workflows`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from ve_api import workflows
from ve_api.config import ApiSettings
from ve_persistence.db import make_engine
from ve_shared.config import load_settings

OWNER = "preprod-acceptance"


def main(argv: list[str] | None = None) -> int:
    paths = sys.argv[1:] or ["/workflows"]
    settings = load_settings(ApiSettings)
    engine = make_engine(settings.database_url.get_secret_value())
    for root in paths:
        for path in sorted(Path(root).glob("*.json")):
            definition = json.loads(path.read_text())
            key = definition.get("name") or path.stem
            version = workflows.publish(engine, key, definition, OWNER)
            print(f"published {key} version {version}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
