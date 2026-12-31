"""Publish a workflow definition from a file: ``python -m ve_api.workflows``.

    publish --key production --file - < config/workflows/production-render.json

The dashboard has no definition editor, so this is how a definition shipped in
``config/workflows`` becomes a published version. The workflow belongs to the owner
(``VE_OWNER_SUBJECT``, or the local owner), who then sees it in the dashboard. Publishing the
active definition again changes nothing, and a draft the owner has open is never overwritten.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, select

from ve_api import SERVICE_NAME, auth_state
from ve_api.config import ApiSettings
from ve_contracts.canonical import sha256_hex
from ve_orchestrator.definitions import authoring
from ve_orchestrator.errors import ConflictError
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_persistence.schema import workflow_definition, workflow_definition_version
from ve_shared.config import load_settings
from ve_shared.errors import VideoEnginesError
from ve_shared.logging import configure_logging

log = logging.getLogger(SERVICE_NAME)


def publish(engine: Engine, key: str, definition: dict[str, Any], owner: str) -> int:
    """Make ``definition`` the active version of ``key``. Returns its version number."""
    actor = audit.Actor("user", owner)
    with engine.begin() as conn:
        found = conn.execute(
            select(workflow_definition).where(workflow_definition.c.key == key).with_for_update()
        ).one_or_none()
        if found is None:
            workflow_id = authoring.create_workflow(conn, key=key, display_name=key, actor=actor)
        elif found.owner_subject != owner:
            raise ConflictError("The key belongs to another owner", code="workflow.key_conflict")
        else:
            workflow_id = found.id
            active = conn.execute(
                select(workflow_definition_version).where(
                    workflow_definition_version.c.id == found.active_version_id
                )
            ).one_or_none()
            if active is not None and active.payload_sha256 == sha256_hex(definition):
                return int(active.version_number)
        revision = authoring.save_draft(
            conn, workflow_id=workflow_id, payload=definition, expected_revision=None, actor=actor
        )
        return authoring.publish_draft(
            conn, workflow_id=workflow_id, expected_revision=revision, actor=actor
        ).version_number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ve_api.workflows")
    sub = parser.add_subparsers(dest="command", required=True)
    command = sub.add_parser("publish", help="publish and activate a definition")
    command.add_argument("--key", required=True)
    command.add_argument("--file", required=True, help="definition JSON, or - for standard input")
    args = parser.parse_args(argv)
    configure_logging(SERVICE_NAME)
    try:
        settings = load_settings(ApiSettings)
        text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text()
        engine = make_engine(settings.database_url.get_secret_value())
        with engine.connect() as conn:
            owner = auth_state.workflow_owner(conn, settings)
        if owner is None:
            log.error("no owner exists yet: run the owner bootstrap or configure OIDC first")
            return 2
        number = publish(engine, args.key, json.loads(text), owner)
    except VideoEnginesError as exc:
        log.error(exc.message, extra={"fields": {"code": exc.code, **(exc.details or {})}})
        return 2
    except (OSError, ValueError) as exc:
        log.error("the definition cannot be read: %s", exc)
        return 2
    log.info("published", extra={"fields": {"workflow": args.key, "version": number}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
