"""Development smoke test: run one echo task through the whole topology.

    python -m ve_orchestrator.smoke

Publishes a one-task ``test.echo`` workflow, starts an instance, and waits for it to succeed.
It needs a running Orchestrator scheduler, Worker Gateway, dispatch agent, and a worker that
advertises ``test.echo`` (the development worker in Compose). Exit code 0 means the task went
from READY through dispatch, wake-up, claim, run, and result to SUCCEEDED.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
import uuid

from sqlalchemy import Engine, text

from ve_orchestrator.definitions import authoring
from ve_orchestrator.instances import create_instance
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging

log = logging.getLogger("smoke")
OWNER = audit.Actor("system", "smoke")


def run_echo(engine: Engine, timeout_seconds: float) -> str:
    """Start an echo workflow and return its final state, or the last state seen on timeout."""
    key = f"smoke-{uuid.uuid4().hex[:8]}"
    definition = {
        "schema_version": 1,
        "name": key,
        "tasks": [
            {
                "id": "echo",
                "task_type": "test.echo",
                "task_class": "echo",
                "requires": {"capabilities": ["test.echo"]},
                # One output, so the run also proves staging and promotion in the store.
                "outputs": [{"name": "proof", "artifact_type": "test.echo", "contract_version": 1}],
            }
        ],
        "edges": [],
    }
    with engine.begin() as conn:
        workflow_id = authoring.create_workflow(conn, key=key, display_name=key, actor=OWNER)
        revision = authoring.save_draft(
            conn, workflow_id=workflow_id, payload=definition, expected_revision=None, actor=OWNER
        )
        authoring.publish_draft(
            conn,
            workflow_id=workflow_id,
            expected_revision=revision,
            actor=OWNER,
            allow_test_types=True,
        )
        instance = create_instance(conn, key, actor=OWNER)
    deadline = time.monotonic() + timeout_seconds
    state = "PENDING"
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            state = str(
                conn.execute(
                    text("SELECT state FROM workflow_instance WHERE id = :i"), {"i": instance}
                ).scalar_one()
            )
        if state in ("SUCCEEDED", "FAILED", "CANCELLED", "BLOCKED"):
            break
        time.sleep(1)
    return state


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ve_orchestrator.smoke")
    parser.add_argument("--timeout", type=float, default=60)
    args = parser.parse_args(argv)
    configure_logging("smoke")
    try:
        engine = make_engine(load_settings(DatabaseSettings).database_url.get_secret_value())
    except ConfigurationError as exc:
        log.error(exc.message, extra={"fields": {"code": exc.code}})
        return 2
    state = run_echo(engine, args.timeout)
    log.info("smoke finished", extra={"fields": {"workflow_state": state}})
    return 0 if state == "SUCCEEDED" else 1


if __name__ == "__main__":
    sys.exit(main())
