"""Issue and revoke inventory producer credentials: ``python -m ve_api.inventory_producers``.

    enroll --producer video_editorial --token-file /run/secrets/ve_inventory_token
    revoke --producer video_editorial

Same behavior as ``ve_api.submitters``: enrolling writes a new random token to the file
(mode 0400) and keeps only its SHA-256 in PostgreSQL; repeating it changes nothing while the
file holds a live token; a new token revokes the older ones of that producer. Only producer
names are printed, never the token. The producer must be one of the two official ones.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from sqlalchemy import Connection, text

from ve_api import SERVICE_NAME
from ve_api.inventory_auth import TOKEN_PREFIX
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_persistence.schema import INVENTORY_PRODUCERS
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging
from ve_shared.tokens import hash_token, new_token, write_secret

log = logging.getLogger(SERVICE_NAME)
SYSTEM = audit.Actor("system", "inventory-enroll")


def _check(producer: str) -> None:
    if producer not in INVENTORY_PRODUCERS:
        raise ValueError(
            f"Unknown inventory producer {producer!r}; use one of {INVENTORY_PRODUCERS}"
        )


def has_live_credential(conn: Connection, producer: str, token: str) -> bool:
    return (
        conn.execute(
            text(
                "SELECT 1 FROM inventory_credential "
                "WHERE producer = :p AND token_sha256 = :h AND revoked_at IS NULL"
            ),
            {"p": producer, "h": hash_token(token)},
        ).first()
        is not None
    )


def revoke_producer(conn: Connection, producer: str) -> int:
    """Revoke every live token of a producer. Returns how many were revoked."""
    _check(producer)
    revoked = conn.execute(
        text(
            "UPDATE inventory_credential SET revoked_at = :now "
            "WHERE producer = :p AND revoked_at IS NULL"
        ),
        {"p": producer, "now": utcnow()},
    ).rowcount
    if revoked:
        audit.record(
            conn,
            actor=SYSTEM,
            action="inventory.credential_revoked",
            entity_type="inventory_producer",
            entity_id=producer,
            after={"revoked": revoked},
        )
    return revoked


def enroll_producer(conn: Connection, producer: str) -> str:
    """Issue a fresh token, revoking the older ones of the same producer."""
    _check(producer)
    revoke_producer(conn, producer)
    token = new_token(TOKEN_PREFIX)
    conn.execute(
        text("INSERT INTO inventory_credential (producer, token_sha256) VALUES (:p, :h)"),
        {"p": producer, "h": hash_token(token)},
    )
    audit.record(
        conn,
        actor=SYSTEM,
        action="inventory.credential_enrolled",
        entity_type="inventory_producer",
        entity_id=producer,
    )
    return token


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ve_api.inventory_producers")
    sub = parser.add_subparsers(dest="command", required=True)
    enroll = sub.add_parser("enroll", help="issue a token and write it to a file")
    enroll.add_argument("--producer", required=True, choices=INVENTORY_PRODUCERS)
    enroll.add_argument("--token-file", required=True, type=Path)
    enroll.add_argument(
        "--owner-uid", type=int, help="give the token file to this uid (needs root)"
    )
    enroll.add_argument("--rotate", action="store_true", help="issue a new token even if valid")
    revoke = sub.add_parser("revoke", help="revoke every token of a producer")
    revoke.add_argument("--producer", required=True, choices=INVENTORY_PRODUCERS)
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
            count = revoke_producer(conn, args.producer)
            log.info("revoked", extra={"fields": {"producer": args.producer, "revoked": count}})
            return 0
        current = args.token_file.read_text().strip() if args.token_file.is_file() else None
        if not args.rotate and current and has_live_credential(conn, args.producer, current):
            log.info("already enrolled", extra={"fields": {"producer": args.producer}})
            return 0
        write_secret(args.token_file, enroll_producer(conn, args.producer), args.owner_uid)
    log.info("enrolled", extra={"fields": {"producer": args.producer}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
