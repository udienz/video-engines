"""Shared fixtures for the inventory tests: an API with both producers enrolled."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from ve_api.app import create_app
from ve_api.config import ApiSettings
from ve_api.inventory_producers import enroll_producer
from ve_orchestrator.artifacts import StorageSettings

PRODUCERS = ("video_editorial", "git_repository")
OBSERVED = "2026-12-01T08:00:00Z"


class InventoryApi:
    def __init__(self, client: TestClient, engine: Engine) -> None:
        self.client, self.engine = client, engine
        with engine.begin() as conn:
            self.tokens = {name: enroll_producer(conn, name) for name in PRODUCERS}

    def headers(self, producer: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[producer]}"}

    def post(self, producer: str, body: dict[str, Any] | bytes, **kwargs: Any) -> Any:
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return self.client.post(
            "/v1/inventory",
            content=content,
            headers={**self.headers(producer), "content-type": "application/json"},
            **kwargs,
        )

    def rows(self, sql: str, **params: Any) -> list[Any]:
        with self.engine.connect() as conn:
            return list(conn.execute(text(sql), params))


def request(**changes: Any) -> dict[str, Any]:
    """A minimal registration body for one package revision."""
    body = {"schema_version": 1, "package_id": "PH-1", "package_revision": "1", **changes}
    if ("title" in changes or "repository" in changes) and "observed_at" not in changes:
        body["observed_at"] = OBSERVED
    return body


def status_event(event_id: str, status: str, occurred_at: str, **changes: Any) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "kind": "editorial.status_changed",
        "occurred_at": occurred_at,
        "to_status": status,
        **changes,
    }


@pytest.fixture
def inventory_api(
    fresh_database_url: str, engine: Engine, tmp_path: Path
) -> Iterator[InventoryApi]:
    app = create_app(
        ApiSettings(database_url=fresh_database_url),  # type: ignore[arg-type]
        StorageSettings(dir=tmp_path / "store"),
    )
    with TestClient(app) as client:
        yield InventoryApi(client, engine)
