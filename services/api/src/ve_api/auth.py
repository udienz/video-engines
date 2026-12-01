"""Submitter credentials: the service token a pipeline uses to register assets and submit
packages. It is separate from the owner's login and grants nothing else."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, Request
from sqlalchemy import Engine, text

from ve_persistence import audit
from ve_shared.errors import VideoEnginesError
from ve_shared.tokens import hash_token

TOKEN_PREFIX = "ves_"  # noqa: S105  a label for humans, not a secret


class UnauthorizedError(VideoEnginesError):
    code = "auth.unauthorized"
    http_status = 401


@dataclass(frozen=True)
class Submitter:
    credential_id: UUID
    name: str

    @property
    def actor(self) -> audit.Actor:
        return audit.Actor("system", f"submitter:{self.name}")


def authenticate(engine: Engine, token: str) -> Submitter:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT id, name FROM submitter_credential "
                "WHERE token_sha256 = :h AND revoked_at IS NULL"
            ),
            {"h": hash_token(token)},
        ).one_or_none()
    if row is None:
        raise UnauthorizedError("Invalid or revoked service credential")
    return Submitter(row.id, row.name)


def current_submitter(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> Submitter:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise UnauthorizedError("A bearer token is required")
    return authenticate(request.app.state.engine, token.strip())


CurrentSubmitter = Annotated[Submitter, Depends(current_submitter)]
