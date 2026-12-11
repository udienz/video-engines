"""Inventory producer credentials: the token an official producer uses to register packages.

Two producers exist, ``video_editorial`` and ``git_repository``. A token speaks for exactly
one of them, so the producer always comes from the credential and never from a request body.
It is stored apart from submitter credentials: an intake token does not work here and an
inventory token does not work on intake or asset upload. AI agents have no credential.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import Depends, Header, Request
from sqlalchemy import Engine, text

from ve_api.auth import UnauthorizedError
from ve_persistence import audit
from ve_shared.tokens import hash_token

TOKEN_PREFIX = "vei_"  # noqa: S105  a label for humans, not a secret

ProducerName = Literal["video_editorial", "git_repository", "studio"]


@dataclass(frozen=True)
class InventoryProducer:
    credential_id: UUID
    name: ProducerName

    @property
    def actor(self) -> audit.Actor:
        return audit.Actor("system", f"inventory:{self.name}")


def authenticate_producer(engine: Engine, token: str) -> InventoryProducer:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT id, producer FROM inventory_credential "
                "WHERE token_sha256 = :h AND revoked_at IS NULL"
            ),
            {"h": hash_token(token)},
        ).one_or_none()
    if row is None:
        raise UnauthorizedError("Invalid or revoked inventory credential")
    return InventoryProducer(row.id, cast(ProducerName, row.producer))


def current_producer(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> InventoryProducer:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise UnauthorizedError("A bearer token is required")
    return authenticate_producer(request.app.state.engine, token.strip())


CurrentProducer = Annotated[InventoryProducer, Depends(current_producer)]
