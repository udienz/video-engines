"""Studio credentials: ``python -m ve_api.studio.credentials``.

    enroll --name studio-runner --scope runner --token-file /run/secrets/vsr_token
    revoke --name studio-runner

Same behavior as ``ve_api.submitters``: a token file holding a live token changes nothing, a new
token revokes the older ones of that name, and only the SHA-256 is stored. A token carries one
scope: ``runner`` (claims and completes tasks), ``request`` (creates requests), or
``editorial_submit`` (sends finished editorial packages; the owner also makes these in Settings).
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy import Connection, text

from ve_api import SERVICE_NAME
from ve_api.auth import UnauthorizedError
from ve_orchestrator.execution.transitions import utcnow
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_persistence.schema import STUDIO_CREDENTIAL_SCOPES
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError, VideoEnginesError
from ve_shared.logging import configure_logging
from ve_shared.tokens import hash_token, new_token, write_secret

log = logging.getLogger(SERVICE_NAME)
TOKEN_PREFIX = "vsr_"  # noqa: S105  a label for humans, not a secret
SYSTEM = audit.Actor("system", "studio-enroll")


class ForbiddenError(VideoEnginesError):
    code = "auth.forbidden"
    http_status = 403


@dataclass(frozen=True)
class StudioCaller:
    name: str
    scope: str

    @property
    def actor(self) -> audit.Actor:
        return audit.Actor("system", f"studio-{self.scope}:{self.name}")


def authenticate(conn: Connection, token: str) -> StudioCaller:
    row = conn.execute(
        text(
            "SELECT name, scopes FROM studio_runner_credential "
            "WHERE token_sha256 = :h AND revoked_at IS NULL"
        ),
        {"h": hash_token(token)},
    ).one_or_none()
    if row is None:
        raise UnauthorizedError("Invalid or revoked Studio credential")
    return StudioCaller(row.name, row.scopes)


def require_scope(scope: str):  # type: ignore[no-untyped-def]
    def dependency(
        request: Request, authorization: Annotated[str | None, Header()] = None
    ) -> StudioCaller:
        kind, _, token = (authorization or "").partition(" ")
        if kind.lower() != "bearer" or not token:
            raise UnauthorizedError("A bearer token is required")
        with request.app.state.engine.connect() as conn:
            caller = authenticate(conn, token.strip())
        if caller.scope != scope:
            raise ForbiddenError(f"This token cannot use the {scope} routes")
        return caller

    return dependency


CurrentStudioAgent = Annotated[StudioCaller, Depends(require_scope("request"))]
CurrentStudioRunner = Annotated[StudioCaller, Depends(require_scope("runner"))]
CurrentEditorialClient = Annotated[StudioCaller, Depends(require_scope("editorial_submit"))]


def revoke(conn: Connection, name: str, actor: audit.Actor = SYSTEM) -> int:
    revoked = conn.execute(
        text(
            "UPDATE studio_runner_credential SET revoked_at = :now "
            "WHERE name = :n AND revoked_at IS NULL"
        ),
        {"n": name, "now": utcnow()},
    ).rowcount
    if revoked:
        audit.record(
            conn,
            actor=actor,
            action="studio.credential_revoked",
            entity_type="studio_credential",
            entity_id=name,
            after={"revoked": revoked},
        )
    return revoked


def enroll(conn: Connection, name: str, scope: str, actor: audit.Actor = SYSTEM) -> str:
    revoke(conn, name, actor)
    token = new_token(TOKEN_PREFIX)
    conn.execute(
        text(
            "INSERT INTO studio_runner_credential (name, token_sha256, scopes) VALUES (:n, :h, :s)"
        ),
        {"n": name, "h": hash_token(token), "s": scope},
    )
    audit.record(
        conn,
        actor=actor,
        action="studio.credential_enrolled",
        entity_type="studio_credential",
        entity_id=name,
        after={"scope": scope},
    )
    return token


def has_live_token(conn: Connection, name: str, scope: str, token: str) -> bool:
    return (
        conn.execute(
            text(
                "SELECT 1 FROM studio_runner_credential WHERE name = :n AND scopes = :s "
                "AND token_sha256 = :h AND revoked_at IS NULL"
            ),
            {"n": name, "s": scope, "h": hash_token(token)},
        ).first()
        is not None
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ve_api.studio.credentials")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("enroll", help="issue a token and write it to a file")
    add.add_argument("--name", required=True)
    add.add_argument("--scope", required=True, choices=STUDIO_CREDENTIAL_SCOPES)
    add.add_argument("--token-file", required=True, type=Path)
    add.add_argument("--owner-uid", type=int, help="give the token file to this uid (needs root)")
    add.add_argument("--rotate", action="store_true", help="issue a new token even if valid")
    rev = sub.add_parser("revoke", help="revoke every token of a name")
    rev.add_argument("--name", required=True)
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
            count = revoke(conn, args.name)
            log.info("revoked", extra={"fields": {"name": args.name, "revoked": count}})
            return 0
        current = args.token_file.read_text().strip() if args.token_file.is_file() else None
        if not args.rotate and current and has_live_token(conn, args.name, args.scope, current):
            log.info("already enrolled", extra={"fields": {"name": args.name}})
            return 0
        write_secret(args.token_file, enroll(conn, args.name, args.scope), args.owner_uid)
    log.info("enrolled", extra={"fields": {"name": args.name, "scope": args.scope}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
