"""Worker credentials: random bearer tokens, stored only as SHA-256 (``ve_shared.tokens``)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, Request
from sqlalchemy import Engine, text

from ve_shared.errors import VideoEnginesError
from ve_shared.tokens import hash_token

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
