"""Worker credentials: random bearer tokens, stored only as SHA-256.

A token is 32 random bytes, so a fast hash is enough: there is nothing to guess
or to brute-force from the stored value. The database never holds a usable token.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, Request
from sqlalchemy import Engine, text

from ve_shared.errors import VideoEnginesError

TOKEN_PREFIX = "vew_"  # noqa: S105  a label for humans, not a secret


class UnauthorizedError(VideoEnginesError):
    code = "auth.unauthorized"
    http_status = 401


class ForbiddenError(VideoEnginesError):
    code = "auth.forbidden"
    http_status = 403


@dataclass(frozen=True)
class WorkerIdentity:
    worker_id: UUID
    name: str
    node_id: UUID
    node_name: str
    state: str


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def authenticate(engine: Engine, token: str) -> WorkerIdentity:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT w.id, w.name, w.state, w.node_id, n.name AS node_name "
                "FROM worker_credential c JOIN worker w ON w.id = c.worker_id "
                "JOIN node n ON n.id = w.node_id "
                "WHERE c.token_sha256 = :h AND c.revoked_at IS NULL"
            ),
            {"h": hash_token(token)},
        ).one_or_none()
    if row is None:
        raise UnauthorizedError("Invalid or revoked worker credential")
    if row.state == "DISABLED":
        raise ForbiddenError("This worker is disabled", code="auth.worker_disabled")
    return WorkerIdentity(row.id, row.name, row.node_id, row.node_name, row.state)


def current_worker(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> WorkerIdentity:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise UnauthorizedError("A bearer token is required")
    return authenticate(request.app.state.engine, token.strip())


CurrentWorker = Annotated[WorkerIdentity, Depends(current_worker)]
