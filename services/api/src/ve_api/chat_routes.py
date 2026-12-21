"""Shared chat configuration. Keep endpoint and key together across updates and reordering."""

from __future__ import annotations

import json
from contextlib import suppress
from typing import Annotated, Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy.engine import Connection

from ve_api.visual_assets.router_client import SAFE_MODEL, RouterTarget
from ve_orchestrator import app_settings, credentials
from ve_orchestrator.errors import UnprocessableError
from ve_orchestrator.vault import Vault
from ve_persistence import audit

NAME = "studio.chat_routes"
MAX_ROUTES = 3
URL_LIMIT = 200


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(max_length=URL_LIMIT)
    model: str = Field(pattern=SAFE_MODEL.pattern)

    @field_validator("base_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if (
            parts.scheme not in ("https", "http")
            or not parts.hostname
            or parts.port == 0
            or parts.username is not None
            or not parts.path.rstrip("/").endswith("/v1")
            or not value.isascii()
            or any(c in value for c in "?#\\{}")
            or not value.isprintable()
            or " " in value
            or ".." in parts.path.split("/")
        ):
            raise ValueError("Use an HTTP(S) URL ending in /v1 without credentials or query")
        return value.rstrip("/")


class RouteInput(Endpoint):
    api_key: SecretStr | None = None

    @field_validator("api_key")
    @classmethod
    def check_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        key = value.get_secret_value().strip()
        if (
            not key
            or not key.isascii()
            or not key.isprintable()
            or len(key) > credentials.MAX_VALUE_BYTES
        ):
            raise ValueError("Provide a valid bearer key")
        return SecretStr(key)


class RouteProbe(RouteInput):
    # GET /models needs no model selection. This request is never used for inference.
    model: str = ""


class ChatSettings(BaseModel):
    routes: list[Endpoint]
    legacy: Endpoint | None
    max_routes: int
    url_limit: int
    model_pattern: str
    key_limit: int


Routes = Annotated[list[RouteInput], Field(max_length=MAX_ROUTES)]


def configured(conn: Connection, vault: Vault | None) -> list[dict[str, str]]:
    raw = credentials.read(conn, vault, NAME)
    return json.loads(raw) if raw else []


def legacy(conn: Connection, vault: Vault | None, settings: Any) -> RouterTarget:
    stored = app_settings.stored(conn)
    return RouterTarget(
        base_url=stored.get("visual.acquire.router_base_url")
        or getattr(settings, "acquire_router_base_url", None)
        or "",
        model=stored.get("visual.acquire.router_model")
        or getattr(settings, "acquire_router_model", None)
        or "",
        api_key=credentials.read(conn, vault, "visual.acquire_router_api_key") or "",
    )


def resolve(conn: Connection, vault: Vault | None, settings: Any) -> RouterTarget:
    routes = [
        RouterTarget(item["base_url"], item["model"], item["api_key"])
        for item in configured(conn, vault)
    ]
    if not routes:
        return legacy(conn, vault, settings)
    first = routes[0]
    return RouterTarget(first.base_url, first.model, first.api_key, tuple(routes[1:]))


def view(conn: Connection, vault: Vault | None, settings: Any) -> ChatSettings:
    routes = configured(conn, vault)
    previous = None
    if not routes:
        target = legacy(conn, vault, settings)
        if target.api_key:
            # An incomplete legacy URL must not prevent configuring a replacement.
            with suppress(ValueError):
                previous = Endpoint(base_url=target.base_url, model=target.model)
    return ChatSettings(
        routes=[Endpoint(base_url=r["base_url"], model=r["model"]) for r in routes],
        legacy=previous,
        max_routes=MAX_ROUTES,
        url_limit=URL_LIMIT,
        model_pattern=SAFE_MODEL.pattern,
        key_limit=credentials.MAX_VALUE_BYTES,
    )


def materialize(
    conn: Connection, vault: Vault | None, settings: Any, inputs: list[RouteInput]
) -> list[dict[str, str]]:
    existing = {r["base_url"]: r["api_key"] for r in configured(conn, vault)}
    if not existing and any(row.api_key is None for row in inputs):
        old = legacy(conn, vault, settings)
        existing[old.base_url.rstrip("/")] = old.api_key
    rows = []
    seen = set()
    for i, row in enumerate(inputs):
        parts = urlsplit(row.base_url)
        identity = (
            parts.scheme,
            parts.hostname,
            parts.port or (443 if parts.scheme == "https" else 80),
            parts.path,
        )
        if identity in seen:
            raise UnprocessableError(
                "Remove duplicate chat endpoints", code="chat.duplicate", details={"index": i}
            )
        seen.add(identity)
        key = row.api_key.get_secret_value() if row.api_key else existing.get(row.base_url)
        if not key:
            raise UnprocessableError(
                "Enter the key for this endpoint", code="chat.key_missing", details={"index": i}
            )
        rows.append({"base_url": row.base_url, "model": row.model, "api_key": key})
    return rows


def save(
    conn: Connection,
    vault: Vault | None,
    settings: Any,
    inputs: list[RouteInput],
    actor: audit.Actor,
) -> None:
    if not inputs:
        if NAME in credentials.present(conn):
            credentials.clear(conn, NAME, actor=actor)
        return
    rows = materialize(conn, vault, settings, inputs)
    credentials.store(conn, vault, NAME, json.dumps(rows), actor=actor)
