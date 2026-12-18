"""The account's dashboard language: stored per subject, read back in another browser (K-E3)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_owner_api import _settings

from ve_api.app import create_app
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence.schema import owner_session

pytestmark = pytest.mark.integration

BASE = "https://lan.internal:8443"
SESSION, CSRF = "preference-session", "preference-csrf"
HEADERS = {"Origin": BASE, "X-CSRF-Token": CSRF}


def open_owner(
    engine: Engine, database_url: str, tmp_path, subject: str, token: str, csrf: str
) -> TestClient:
    """A signed-in dashboard, as the callback leaves it: a session row and two cookies."""
    with engine.begin() as conn:
        conn.execute(
            owner_session.insert().values(
                token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                csrf_sha256=hashlib.sha256(csrf.encode()).hexdigest(),
                subject=subject,
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
    client = TestClient(
        create_app(
            _settings(database_url),
            StorageSettings(dir=tmp_path / "store"),
        ),
        base_url=BASE,
    )
    client.cookies.set("ve_owner_session", token, domain="lan.internal", path="/")
    client.cookies.set("ve_owner_csrf", csrf, domain="lan.internal", path="/")
    return client


def test_an_account_without_a_choice_reads_the_default(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    with open_owner(engine, fresh_database_url, tmp_path, "owner-sub", SESSION, CSRF) as client:
        reply = client.get("/v1/owner/preferences")
    assert reply.status_code == 200
    body = reply.json()
    assert (body["locale"], body["default"], body["updated_at"]) == ("id", "id", None)
    # The options travel with the reply, so the selector offers exactly what the server accepts.
    assert body["options"] == ["en", "id"]


def test_the_choice_follows_the_account_to_another_browser(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    with open_owner(engine, fresh_database_url, tmp_path, "owner-sub", SESSION, CSRF) as client:
        written = client.put("/v1/owner/preferences", json={"locale": "en"}, headers=HEADERS)
        assert written.status_code == 200
        assert written.json()["locale"] == "en"
        assert written.json()["updated_at"] is not None

    # A new session row and new cookies: the same account, a different browser.
    with open_owner(
        engine, fresh_database_url, tmp_path, "owner-sub", "other-session", "other-csrf"
    ) as client:
        assert client.get("/v1/owner/preferences").json()["locale"] == "en"

    with engine.connect() as conn:
        stored = conn.execute(text("SELECT locale FROM owner_preference")).scalars().all()
        events = conn.execute(
            text(
                "SELECT actor_id, after FROM audit_event WHERE action = 'owner.preference.updated'"
            )
        ).all()
    assert stored == ["en"]
    assert [(row.actor_id, row.after) for row in events] == [("owner-sub", {"locale": "en"})]


def test_a_locale_the_catalogs_lack_is_refused_with_the_allowed_values(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    with open_owner(engine, fresh_database_url, tmp_path, "owner-sub", SESSION, CSRF) as client:
        reply = client.put("/v1/owner/preferences", json={"locale": "fr"}, headers=HEADERS)
        assert reply.status_code == 422
        error = reply.json()["error"]
        assert error["code"] == "preference.locale_invalid"
        assert error["details"] == {"field": "locale", "value": "fr", "allowed": ["en", "id"]}
        assert client.get("/v1/owner/preferences").json()["locale"] == "id"


def test_a_write_without_a_csrf_token_is_refused(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    with open_owner(engine, fresh_database_url, tmp_path, "owner-sub", SESSION, CSRF) as client:
        reply = client.put("/v1/owner/preferences", json={"locale": "en"}, headers={"Origin": BASE})
    assert reply.status_code == 401
