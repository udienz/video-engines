"""Enroll and revoke workers: ``python -m ve_worker_gateway.enroll``.

    enroll --node n1 --name w1 --token-file /run/secrets/worker-w1.token
    revoke --name w1 --node n1

Enrolling creates the node and worker rows if they are missing and writes a new random
token to the file (mode 0400), keeping only its SHA-256 in PostgreSQL. It is safe to run on
every start: when the file already holds a live token for that worker, nothing changes.
A new token revokes the older ones of the same worker, which is how a token is rotated.
Only names are printed, never the token.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from pathlib import Path
from uuid import UUID

from sqlalchemy import Connection, text

from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging
from ve_worker_gateway import SERVICE_NAME
from ve_worker_gateway.auth import hash_token, new_token

log = logging.getLogger(SERVICE_NAME)
SYSTEM = audit.Actor("system", "worker-gateway-enroll")


def _worker_id(conn: Connection, node_name: str, worker_name: str) -> UUID | None:
    return conn.execute(
        text(
            "SELECT w.id FROM worker w JOIN node n ON n.id = w.node_id "
            "WHERE n.name = :n AND w.name = :w"
        ),
        {"n": node_name, "w": worker_name},
    ).scalar_one_or_none()


def has_live_credential(conn: Connection, worker_id: UUID, token: str) -> bool:
    return (
        conn.execute(
            text(
                "SELECT 1 FROM worker_credential "
                "WHERE worker_id = :w AND token_sha256 = :h AND revoked_at IS NULL"
            ),
            {"w": worker_id, "h": hash_token(token)},
        ).first()
        is not None
    )


def enroll_worker(
    conn: Connection, node_name: str, worker_name: str, max_concurrency: int = 1
) -> tuple[UUID, str]:
    """Create the worker if needed and issue a fresh token, revoking the older ones."""
    now = utcnow()
    node_id = conn.execute(
        text(
            "INSERT INTO node (name) VALUES (:n) "
            "ON CONFLICT (name) DO UPDATE SET name = excluded.name RETURNING id"
        ),
        {"n": node_name},
    ).scalar_one()
    worker_id = conn.execute(
        text(
            "INSERT INTO worker (node_id, name, max_concurrency) VALUES (:n, :w, :c) "
            "ON CONFLICT (node_id, name) DO UPDATE SET name = excluded.name RETURNING id"
        ),
        {"n": node_id, "w": worker_name, "c": max_concurrency},
    ).scalar_one()
    conn.execute(
        text(
            "UPDATE worker_credential SET revoked_at = :now "
            "WHERE worker_id = :w AND revoked_at IS NULL"
        ),
        {"w": worker_id, "now": now},
    )
    token = new_token()
    conn.execute(
        text("INSERT INTO worker_credential (worker_id, token_sha256) VALUES (:w, :h)"),
        {"w": worker_id, "h": hash_token(token)},
    )
    audit.record(
        conn,
        actor=SYSTEM,
        action="worker.enrolled",
        entity_type="worker",
        entity_id=worker_id,
        after={"node": node_name, "name": worker_name},
    )
    return worker_id, token


def revoke_worker(conn: Connection, node_name: str, worker_name: str) -> int:
    """Revoke every live token of a worker. Returns how many were revoked."""
    worker_id = _worker_id(conn, node_name, worker_name)
    if worker_id is None:
        return 0
    revoked = conn.execute(
        text(
            "UPDATE worker_credential SET revoked_at = :now "
            "WHERE worker_id = :w AND revoked_at IS NULL"
        ),
        {"w": worker_id, "now": utcnow()},
    ).rowcount
    if revoked:
        audit.record(
            conn,
            actor=SYSTEM,
            action="worker.credential_revoked",
            entity_type="worker",
            entity_id=worker_id,
            after={"revoked": revoked},
        )
    return revoked


def write_secret(path: Path, token: str, owner_uid: int | None = None) -> None:
    """Write atomically with mode 0400, so a reader never sees a partial token."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".token-")
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(token + "\n")
        os.chmod(tmp, 0o400)
        if owner_uid is not None:
            os.chown(tmp, owner_uid, -1)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ve_worker_gateway.enroll")
    sub = parser.add_subparsers(dest="command", required=True)
    enroll = sub.add_parser("enroll", help="create a worker and write its token file")
    enroll.add_argument("--node", required=True)
    enroll.add_argument("--name", required=True)
    enroll.add_argument("--token-file", required=True, type=Path)
    enroll.add_argument("--max-concurrency", type=int, default=1)
    enroll.add_argument(
        "--owner-uid", type=int, help="give the token file to this uid (needs root)"
    )
    enroll.add_argument("--rotate", action="store_true", help="issue a new token even if valid")
    revoke = sub.add_parser("revoke", help="revoke every token of a worker")
    revoke.add_argument("--node", required=True)
    revoke.add_argument("--name", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    configure_logging(SERVICE_NAME)
    try:
        engine = make_engine(load_settings(DatabaseSettings).database_url.get_secret_value())
    except ConfigurationError as exc:
        log.error(exc.message, extra={"fields": {"code": exc.code, **exc.details}})
        return 2
    with engine.begin() as conn:
        if args.command == "revoke":
            count = revoke_worker(conn, args.node, args.name)
            log.info("revoked", extra={"fields": {"worker": args.name, "tokens": count}})
            return 0
        existing = _worker_id(conn, args.node, args.name)
        if existing and not args.rotate and args.token_file.is_file():
            token = args.token_file.read_text().strip()
            if has_live_credential(conn, existing, token):
                log.info("already enrolled", extra={"fields": {"worker": args.name}})
                return 0
        worker_id, token = enroll_worker(conn, args.node, args.name, args.max_concurrency)
        write_secret(args.token_file, token, args.owner_uid)
    log.info(
        "enrolled",
        extra={"fields": {"worker": args.name, "node": args.node, "worker_id": str(worker_id)}},
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
