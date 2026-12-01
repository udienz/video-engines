"""Issue and revoke submitter credentials: ``python -m ve_api.submitters``.

    enroll --name video-editorial --token-file /run/secrets/ve_submitter_token
    revoke --name video-editorial

Enrolling writes a new random token to the file (mode 0400), keeping only its SHA-256 in
PostgreSQL. It is safe to repeat: when the file already holds a live token for that name,
nothing changes. A new token revokes the older ones of the same name, which is how a token
is rotated. Only names are printed, never the token.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from sqlalchemy import Connection, text

from ve_api import SERVICE_NAME
from ve_api.auth import TOKEN_PREFIX
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging
from ve_shared.tokens import hash_token, new_token, write_secret

log = logging.getLogger(SERVICE_NAME)
SYSTEM = audit.Actor("system", "submitter-enroll")


def has_live_credential(conn: Connection, name: str, token: str) -> bool:
    return (
        conn.execute(
            text(
                "SELECT 1 FROM submitter_credential "
                "WHERE name = :n AND token_sha256 = :h AND revoked_at IS NULL"
            ),
            {"n": name, "h": hash_token(token)},
        ).first()
        is not None
    )


def revoke_submitter(conn: Connection, name: str) -> int:
    """Revoke every live token of a submitter. Returns how many were revoked."""
    revoked = conn.execute(
        text(
            "UPDATE submitter_credential SET revoked_at = :now "
            "WHERE name = :n AND revoked_at IS NULL"
        ),
        {"n": name, "now": utcnow()},
    ).rowcount
    if revoked:
        audit.record(
            conn,
            actor=SYSTEM,
            action="submitter.credential_revoked",
            entity_type="submitter",
            entity_id=name,
            after={"revoked": revoked},
        )
    return revoked


def enroll_submitter(conn: Connection, name: str) -> str:
    """Issue a fresh token, revoking the older ones of the same name."""
    revoke_submitter(conn, name)
    token = new_token(TOKEN_PREFIX)
    conn.execute(
        text("INSERT INTO submitter_credential (name, token_sha256) VALUES (:n, :h)"),
        {"n": name, "h": hash_token(token)},
    )
    audit.record(
        conn,
        actor=SYSTEM,
        action="submitter.enrolled",
        entity_type="submitter",
        entity_id=name,
    )
    return token


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ve_api.submitters")
    sub = parser.add_subparsers(dest="command", required=True)
    enroll = sub.add_parser("enroll", help="issue a token and write it to a file")
    enroll.add_argument("--name", required=True)
    enroll.add_argument("--token-file", required=True, type=Path)
    enroll.add_argument(
        "--owner-uid", type=int, help="give the token file to this uid (needs root)"
    )
    enroll.add_argument("--rotate", action="store_true", help="issue a new token even if valid")
    revoke = sub.add_parser("revoke", help="revoke every token of a submitter")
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
            count = revoke_submitter(conn, args.name)
            log.info("revoked", extra={"fields": {"submitter": args.name, "revoked": count}})
            return 0
        current = args.token_file.read_text().strip() if args.token_file.is_file() else None
        if not args.rotate and current and has_live_credential(conn, args.name, current):
            log.info("already enrolled", extra={"fields": {"submitter": args.name}})
            return 0
        write_secret(args.token_file, enroll_submitter(conn, args.name), args.owner_uid)
    log.info("enrolled", extra={"fields": {"submitter": args.name}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
