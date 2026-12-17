"""Enroll, revoke and retire workers: ``python -m ve_worker_gateway.enroll``.

    enroll --node n1 --name w1 --token-file /run/secrets/worker-w1.token
    revoke --name w1 --node n1
    retire --name w1 --node n1

Enrolling creates the node and worker rows if they are missing and writes a new random
token to the file (mode 0400), keeping only its SHA-256 in PostgreSQL. It is safe to run on
every start: when the file already holds a live token for that worker, nothing changes.
A new token revokes the older ones of the same worker, which is how a token is rotated.

``retire`` is permanent: it sets ``state = 'DISABLED'`` and revokes every live token, keeping
the worker row, its attempts, its artifacts and its audit trail. The gateway rejects a
disabled worker, the scheduler never places work on it, and ``enroll`` refuses to issue a
token for it again, so a restart of an old node cannot bring it back. Reactivation is the
deliberate ``enroll --reactivate``. Only names are printed, never the token.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from uuid import UUID

from sqlalchemy import Connection, text

from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging
from ve_shared.tokens import hash_token, new_token, write_secret
from ve_worker_gateway import SERVICE_NAME
from ve_worker_gateway.auth import TOKEN_PREFIX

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
    conn: Connection,
    node_name: str,
    worker_name: str,
    max_concurrency: int = 1,
    reactivate: bool = False,
) -> tuple[UUID, str]:
    """Create the worker if needed and issue a fresh token, revoking the older ones.

    A retired (``DISABLED``) worker is not enrolled again unless ``reactivate`` is set: a node
    that restarts with an old token file must not undo a retirement.
    """
    now = utcnow()
    node_id = conn.execute(
        text(
            "INSERT INTO node (name) VALUES (:n) "
            "ON CONFLICT (name) DO UPDATE SET name = excluded.name RETURNING id"
        ),
        {"n": node_name},
    ).scalar_one()
    existing = _worker_id(conn, node_name, worker_name)
    if existing is not None:
        state = conn.execute(
            text("SELECT state FROM worker WHERE id = :w"), {"w": existing}
        ).scalar_one()
        if state == "DISABLED":
            if not reactivate:
                raise ConfigurationError(
                    f"worker {worker_name!r} on node {node_name!r} is retired",
                    code="worker.retired",
                    details={"node": node_name, "name": worker_name},
                )
            conn.execute(
                text("UPDATE worker SET state = 'REGISTERED' WHERE id = :w"), {"w": existing}
            )
            audit.record(
                conn,
                actor=SYSTEM,
                action="worker.reactivated",
                entity_type="worker",
                entity_id=existing,
                after={"node": node_name, "name": worker_name},
            )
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
    token = new_token(TOKEN_PREFIX)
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


def _revoke_live_credentials(conn: Connection, worker_id: UUID) -> int:
    return conn.execute(
        text(
            "UPDATE worker_credential SET revoked_at = :now "
            "WHERE worker_id = :w AND revoked_at IS NULL"
        ),
        {"w": worker_id, "now": utcnow()},
    ).rowcount


def revoke_worker(conn: Connection, node_name: str, worker_name: str) -> int:
    """Revoke every live token of a worker. Returns how many were revoked."""
    worker_id = _worker_id(conn, node_name, worker_name)
    if worker_id is None:
        return 0
    revoked = _revoke_live_credentials(conn, worker_id)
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


def retire_worker(conn: Connection, node_name: str, worker_name: str) -> int:
    """Retire a worker for good: disable it and revoke every live token.

    The row, its attempts and its audit trail stay; nothing is deleted. Returns how many
    tokens were revoked. Retiring an already retired worker is a no-op.
    """
    worker_id = _worker_id(conn, node_name, worker_name)
    if worker_id is None:
        return 0
    state = conn.execute(
        text("SELECT state FROM worker WHERE id = :w"), {"w": worker_id}
    ).scalar_one()
    revoked = _revoke_live_credentials(conn, worker_id)
    if state != "DISABLED":
        conn.execute(text("UPDATE worker SET state = 'DISABLED' WHERE id = :w"), {"w": worker_id})
        audit.record(
            conn,
            actor=SYSTEM,
            action="worker.retired",
            entity_type="worker",
            entity_id=worker_id,
            after={"node": node_name, "name": worker_name, "from": state, "tokens": revoked},
        )
    return revoked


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
    enroll.add_argument(
        "--reactivate", action="store_true", help="enroll a worker that was retired before"
    )
    revoke = sub.add_parser("revoke", help="revoke every token of a worker")
    revoke.add_argument("--node", required=True)
    revoke.add_argument("--name", required=True)
    retire = sub.add_parser("retire", help="disable a worker and revoke every token")
    retire.add_argument("--node", required=True)
    retire.add_argument("--name", required=True)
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
        if args.command == "retire":
            count = retire_worker(conn, args.node, args.name)
            log.info("retired", extra={"fields": {"worker": args.name, "tokens": count}})
            return 0
        if args.command == "revoke":
            count = revoke_worker(conn, args.node, args.name)
            log.info("revoked", extra={"fields": {"worker": args.name, "tokens": count}})
            return 0
        existing = _worker_id(conn, args.node, args.name)
        if existing and not args.rotate and not args.reactivate and args.token_file.is_file():
            token = args.token_file.read_text().strip()
            if has_live_credential(conn, existing, token):
                log.info("already enrolled", extra={"fields": {"worker": args.name}})
                return 0
        worker_id, token = enroll_worker(
            conn, args.node, args.name, args.max_concurrency, reactivate=args.reactivate
        )
        write_secret(args.token_file, token, args.owner_uid)
    log.info(
        "enrolled",
        extra={"fields": {"worker": args.name, "node": args.node, "worker_id": str(worker_id)}},
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
