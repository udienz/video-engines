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
    assert (body["locale"], body["default"], body["updated_at"]) == ("en", "en", None)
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
        assert client.get("/v1/owner/preferences").json()["locale"] == "en"


def test_a_write_without_a_csrf_token_is_refused(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    with open_owner(engine, fresh_database_url, tmp_path, "owner-sub", SESSION, CSRF) as client:
        reply = client.put("/v1/owner/preferences", json={"locale": "en"}, headers={"Origin": BASE})
    assert reply.status_code == 401


def test_a_list_view_follows_the_account_and_a_default_one_is_forgotten(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    view = {"hidden_columns": ["mode"], "page_size": 50, "sort": "title", "order": "asc"}
    view["filters"] = {"status": "completed"}
    with open_owner(engine, fresh_database_url, tmp_path, "owner-sub", SESSION, CSRF) as client:
        url = "/v1/owner/views/studio_videos"
        assert client.put(url, json=view, headers=HEADERS).status_code == 200
        # Saving the same view again writes nothing.
        assert client.put(url, json=view, headers=HEADERS).status_code == 200
        for bad in ({"page_size": 1000}, {"filters": {"status": "x" * 101}}, {"unknown": 1}):
            assert client.put(url, json=bad, headers=HEADERS).status_code == 422, bad
        assert client.put("/v1/owner/views/nothing", json={}, headers=HEADERS).status_code == 422
        stored = client.get("/v1/owner/views").json()
        assert stored == {"views": {"studio_videos": view}, "page_sizes": [25, 50, 100]}

    # A new session of the same account reads the same view.
    with open_owner(engine, fresh_database_url, tmp_path, "owner-sub", "s-2", "c-2") as client:
        assert "studio_videos" in client.get("/v1/owner/views").json()["views"]
        headers = {"Origin": BASE, "X-CSRF-Token": "c-2"}
        # All defaults removes the row.
        assert client.put(url, json={}, headers=headers).status_code == 200
        assert client.get("/v1/owner/views").json()["views"] == {}

    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM owner_view")).scalar_one() == 0
        events = conn.execute(
            text("SELECT count(*) FROM audit_event WHERE action = 'owner.view.updated'")
        ).scalar_one()
    assert events == 2


def test_the_frame_choices_change_one_at_a_time_and_settings_cannot_be_hidden(
    fresh_database_url: str, engine: Engine, tmp_path
) -> None:
    with open_owner(engine, fresh_database_url, tmp_path, "owner-sub", SESSION, CSRF) as client:
        url = "/v1/owner/shell"
        first = client.get(url).json()
        assert (first["theme"], first["sidebar"], first["hidden_menu"]) == (None, None, [])
        assert "pengaturan" not in first["hideable"]

        assert client.patch(url, json={"theme": "dark"}, headers=HEADERS).status_code == 200
        reply = client.patch(url, json={"hidden_menu": ["audit"]}, headers=HEADERS).json()
        assert (reply["theme"], reply["hidden_menu"]) == ("dark", ["audit"])
        for bad in ({"hidden_menu": ["pengaturan"]}, {"theme": "pink"}, {"unknown": 1}):
            assert client.patch(url, json=bad, headers=HEADERS).status_code == 422, bad
        assert client.get(url).json()["hidden_menu"] == ["audit"]
        # It is not one of the list views.
        assert client.get("/v1/owner/views").json()["views"] == {}
