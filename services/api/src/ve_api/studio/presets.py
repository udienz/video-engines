"""Sync format presets from ``runner/config/presets`` into Studio.

    python -m ve_api.studio.presets sync --from <dir of *.json> --sha <engine commit>

Every file must satisfy ``studio-preset.v1``. Repeating the sync with the same files changes
nothing. A preset whose file is gone becomes inactive; it is never deleted.

This module owns only the presets that come from Git. Owner-created editorial profiles live in
``studio_profile`` (see ``ve_api.studio.profiles``) and are never read, rewritten, deactivated or
deleted here; a profile that refers to a preset the sync deactivates stays as it is and refuses
new work until the owner picks another preset or the preset comes back.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from ve_api import SERVICE_NAME
from ve_contracts.models import StudioPresetV1
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging

log = logging.getLogger(SERVICE_NAME)
SYSTEM = audit.Actor("system", "studio-presets")


def load_presets(directory: Path) -> list[StudioPresetV1]:
    return [
        StudioPresetV1.model_validate(json.loads(path.read_text()))
        for path in sorted(directory.glob("*.json"))
    ]


def sync_presets(
    conn: Connection, directory: Path, source_sha: str, *, only_missing: bool = False
) -> dict[str, list[str]]:
    """Returns the keys that were added, changed, and deactivated.

    ``only_missing`` leaves every preset the database already holds as it is.
    """
    presets = load_presets(directory)
    result: dict[str, list[str]] = {"added": [], "changed": [], "deactivated": []}
    for preset in presets:
        wanted: dict[str, Any] = {
            "title": preset.title,
            "brand_id": preset.brand_id,
            "format": preset.format,
            "defaults": preset.defaults.model_dump(exclude_none=True),
            "active": True,
        }
        row = conn.execute(
            text(
                "SELECT title, brand_id, format, defaults, active "
                "FROM studio_preset WHERE preset_key = :k"
            ),
            {"k": preset.preset_key},
        ).one_or_none()
        if row is not None and (only_missing or dict(row._mapping) == wanted):
            continue
        conn.execute(
            text(
                "INSERT INTO studio_preset "
                "(preset_key, title, brand_id, format, defaults, source_sha, active) "
                "VALUES (:k, :title, :brand_id, :format, CAST(:defaults AS jsonb), :sha, true) "
                "ON CONFLICT (preset_key) DO UPDATE SET title = :title, brand_id = :brand_id, "
                "format = :format, defaults = CAST(:defaults AS jsonb), source_sha = :sha, "
                "active = true, updated_at = :now"
            ),
            {
                "k": preset.preset_key,
                **{k: v for k, v in wanted.items() if k != "defaults" and k != "active"},
                "defaults": json.dumps(wanted["defaults"]),
                "sha": source_sha,
                "now": utcnow(),
            },
        )
        result["added" if row is None else "changed"].append(preset.preset_key)
        audit.record(
            conn,
            actor=SYSTEM,
            action="studio.preset.synced",
            entity_type="studio_preset",
            entity_id=preset.preset_key,
            after={"source_sha": source_sha},
        )
    if only_missing:
        return result
    keep = [p.preset_key for p in presets]
    # Only synced presets are deactivated. Profiles, requests and schedules keep their own rows.
    gone = conn.execute(
        text(
            "UPDATE studio_preset SET active = false, updated_at = :now "
            "WHERE active AND NOT (preset_key = ANY(:keep)) RETURNING preset_key"
        ),
        {"keep": keep, "now": utcnow()},
    ).scalars()
    result["deactivated"] = list(gone)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ve_api.studio.presets")
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser("sync", help="load presets from a directory")
    sync.add_argument("--from", dest="source", required=True, type=Path)
    sync.add_argument("--sha", required=True, help="the engine commit of the files")
    args = parser.parse_args(argv)
    configure_logging(SERVICE_NAME)
    try:
        engine = make_engine(load_settings(DatabaseSettings).database_url.get_secret_value())
    except ConfigurationError as exc:
        log.error(exc.message, extra={"fields": {"code": exc.code, **exc.details}})
        return 2
    with engine.begin() as conn:
        result = sync_presets(conn, args.source, args.sha)
    log.info("synced", extra={"fields": result})
    return 0


if __name__ == "__main__":
    sys.exit(main())
