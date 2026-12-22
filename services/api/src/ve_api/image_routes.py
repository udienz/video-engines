"""The image connections of Studio: an address, a model and a key that change together.

The values stay where they always were (``studio.image.*`` settings and two service credentials),
so claims, rollback and stored configuration are unchanged. This module only makes one save atomic
and never lets a stored key follow the owner to a different address.
"""

from __future__ import annotations

from typing import Literal, NamedTuple

from pydantic import BaseModel
from sqlalchemy.engine import Connection

from ve_api import chat_routes
from ve_api.studio import production
from ve_api.visual_assets.router_client import SAFE_MODEL
from ve_orchestrator import app_settings, credentials
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.vault import Vault
from ve_persistence import audit

Source = Literal["primary", "fallback"]


class Names(NamedTuple):
    base_url: str
    model: str
    credential: str


NAMES: dict[Source, Names] = {
    "primary": Names("studio.image.base_url", "studio.image.model", production.IMAGE_KEY),
    "fallback": Names(
        app_settings.FALLBACK_URL_KEY, app_settings.FALLBACK_MODEL_KEY, production.FALLBACK_KEY
    ),
}


class ImageRoute(BaseModel):
    # Plain text on purpose: a value saved before the /v1 rule must still be shown.
    base_url: str
    model: str
    key_present: bool


class ImageSettings(BaseModel):
    primary: ImageRoute
    fallback: ImageRoute
    url_limit: int
    model_pattern: str
    key_limit: int


def _stored(conn: Connection, source: Source) -> tuple[str, str]:
    values = app_settings.stored(conn)
    names = NAMES[source]
    return str(values.get(names.base_url) or ""), str(values.get(names.model) or "")


def view(conn: Connection) -> ImageSettings:
    """Nothing is decrypted here: a key is only reported as present."""
    present = credentials.present(conn)

    def route(source: Source) -> ImageRoute:
        base_url, model = _stored(conn, source)
        return ImageRoute(
            base_url=base_url, model=model, key_present=NAMES[source].credential in present
        )

    return ImageSettings(
        primary=route("primary"),
        fallback=route("fallback"),
        url_limit=chat_routes.URL_LIMIT,
        model_pattern=SAFE_MODEL.pattern,
        key_limit=credentials.MAX_VALUE_BYTES,
    )


def same_address(conn: Connection, source: Source, base_url: str) -> bool:
    """True when the stored key was entered for this address."""
    return _stored(conn, source)[0].rstrip("/") == base_url.rstrip("/")


def save(
    conn: Connection,
    vault: Vault | None,
    source: Source,
    body: chat_routes.RouteInput,
    actor: audit.Actor,
) -> None:
    names = NAMES[source]
    if body.api_key is not None:
        credentials.store(
            conn, vault, names.credential, body.api_key.get_secret_value(), actor=actor
        )
    elif names.credential not in credentials.present(conn) or not same_address(
        conn, source, body.base_url
    ):
        raise UnprocessableError("Enter the key for this address", code="image.key_missing")
    app_settings.put(conn, names.base_url, body.base_url, actor=actor)
    app_settings.put(conn, names.model, body.model, actor=actor)


def clear(conn: Connection, source: Source, actor: audit.Actor) -> None:
    names = NAMES[source]
    app_settings.put(conn, names.base_url, None, actor=actor)
    app_settings.put(conn, names.model, None, actor=actor)
    if names.credential in credentials.present(conn):
        credentials.clear(conn, names.credential, actor=actor)
