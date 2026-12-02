"""Destinations, encrypted credentials, and dashboard-managed settings (issue #127)."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text
from test_owner_api import _settings
from test_publication_gate import report, running_check

from ve_api import submitters
from ve_api.app import create_app
from ve_orchestrator import app_settings, credentials, destinations, publication
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.notifications import NotificationSettings, resolved_settings
from ve_orchestrator.vault import Vault, VaultUnavailableError
from ve_persistence.audit import Actor
from ve_persistence.schema import owner_session

pytestmark = pytest.mark.integration

OWNER = Actor("user", "owner-sub")
KEY = SecretStr(base64.urlsafe_b64encode(bytes([7]) * 32).decode())
SECRET = "ya29.refresh-token-that-must-never-leak"
ORIGIN = "https://lan.internal:8443"
SESSION, CSRF = "managed-session", "managed-csrf"


def raises_code(code: str, call: Any, *args: Any, **kwargs: Any) -> None:
    with pytest.raises((ConflictError, NotFoundError, UnprocessableError)) as caught:
        call(*args, **kwargs)
    assert caught.value.code == code


def audit_rows(engine: Engine, action: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(text("SELECT * FROM audit_event WHERE action = :a"), {"a": action})
        )


def add(engine: Engine, id_: str, platform: str = "youtube", brand: str = "science") -> None:
    with engine.begin() as conn:
        destinations.create(
            conn,
            destination_id=id_,
            platform=platform,
            brand_id=brand,
            label=id_,
            actor=OWNER,
        )


# --- destinations ----------------------------------------------------------------------------


def test_a_destination_is_created_disabled_and_audited(engine: Engine) -> None:
    add(engine, "youtube-science")
    with engine.connect() as conn:
        (found,) = destinations.list_all(conn)
    assert (found.id, found.enabled, found.readiness) == ("youtube-science", False, "disabled")
    (event,) = audit_rows(engine, "destination.created")
    assert event.entity_id == "youtube-science" and event.actor_id == "owner-sub"


def test_one_destination_per_platform_and_brand_and_per_id(engine: Engine) -> None:
    add(engine, "youtube-science")
    with engine.begin() as conn:
        raises_code(
            "destination.platform_brand_taken",
            destinations.create,
            conn,
            destination_id="another",
            platform="youtube",
            brand_id="science",
            label="x",
            actor=OWNER,
        )
    with engine.begin() as conn:
        raises_code(
            "destination.exists",
            destinations.create,
            conn,
            destination_id="youtube-science",
            platform="tiktok",
            brand_id="science",
            label="x",
            actor=OWNER,
        )


def test_resolution_has_no_default_and_readiness_follows_the_credential(engine: Engine) -> None:
    vault = Vault(KEY)
    add(engine, "youtube-science")
    with engine.begin() as conn:
        raises_code("destination.unresolved", destinations.resolve, conn, "youtube", "storytelling")
        raises_code("destination.unresolved", destinations.resolve, conn, "tiktok", "science")
        assert destinations.resolve(conn, "youtube", "science").readiness == "disabled"
        raises_code("destination.disabled", destinations.require_ready, conn, "youtube-science")
        destinations.change(conn, "youtube-science", actor=OWNER, enabled=True)
        raises_code(
            "destination.credential_missing", destinations.require_ready, conn, "youtube-science"
        )
        raises_code("destination.unknown", destinations.require_ready, conn, "nope")
        credentials.store(conn, vault, "destination:youtube-science", SECRET, actor=OWNER)
        assert destinations.require_ready(conn, "youtube-science").readiness == "ready"
        credentials.clear(conn, "destination:youtube-science", actor=OWNER)
        assert destinations.get(conn, "youtube-science").readiness == "credential_missing"


def test_a_change_is_audited_with_before_and_after_and_a_no_op_is_not(engine: Engine) -> None:
    add(engine, "youtube-science")
    with engine.begin() as conn:
        destinations.change(conn, "youtube-science", actor=OWNER, label="Science", enabled=True)
        destinations.change(conn, "youtube-science", actor=OWNER, label="Science", enabled=True)
    (event,) = audit_rows(engine, "destination.changed")
    assert event.before["enabled"] is False and event.after["enabled"] is True
    assert event.after["label"] == "Science"


# --- credentials -----------------------------------------------------------------------------


def test_a_credential_is_sealed_at_rest_and_no_audit_event_carries_it(engine: Engine) -> None:
    vault = Vault(KEY)
    with engine.begin() as conn:
        credentials.store(conn, vault, "notify.telegram_bot_token", SECRET, actor=OWNER)
    with engine.connect() as conn:
        stored = bytes(
            conn.execute(
                text("SELECT ciphertext FROM credential WHERE name = 'notify.telegram_bot_token'")
            ).scalar_one()
        )
        assert SECRET.encode() not in stored
        assert credentials.read(conn, vault, "notify.telegram_bot_token") == SECRET
        assert credentials.read(conn, vault, "notify.webhook_url") is None
        dump = str(conn.execute(text("SELECT * FROM audit_event")).all())
    assert SECRET not in dump
    (event,) = audit_rows(engine, "credential.set")
    assert event.after == {"present": True, "key_id": vault.key_id}


def test_replacing_a_credential_keeps_one_row_and_records_both_events(engine: Engine) -> None:
    vault = Vault(KEY)
    with engine.begin() as conn:
        credentials.store(conn, vault, "notify.webhook_url", "https://a.example/h", actor=OWNER)
        credentials.store(conn, vault, "notify.webhook_url", "https://b.example/h", actor=OWNER)
        assert credentials.read(conn, vault, "notify.webhook_url") == "https://b.example/h"
    assert len(audit_rows(engine, "credential.set")) == 2


def test_without_a_key_nothing_is_stored_or_read(engine: Engine) -> None:
    with engine.begin() as conn, pytest.raises(VaultUnavailableError):
        credentials.store(conn, None, "notify.webhook_url", "https://a.example", actor=OWNER)
    with engine.begin() as conn:
        credentials.store(conn, Vault(KEY), "notify.webhook_url", "https://a", actor=OWNER)
    with engine.connect() as conn, pytest.raises(VaultUnavailableError):
        credentials.read(conn, None, "notify.webhook_url")


def test_clearing_a_missing_credential_is_not_found(engine: Engine) -> None:
    with engine.begin() as conn:
        raises_code(
            "credential.not_found", credentials.clear, conn, "notify.webhook_url", actor=OWNER
        )


# --- settings --------------------------------------------------------------------------------


def test_the_database_wins_over_the_environment_and_clearing_returns_to_it(engine: Engine) -> None:
    with engine.begin() as conn:
        assert app_settings.effective(conn, "intake.workflow_key", "from-env") == "from-env"
        app_settings.put(conn, "intake.workflow_key", "from-dashboard", actor=OWNER)
        assert app_settings.effective(conn, "intake.workflow_key", "from-env") == "from-dashboard"
        app_settings.put(conn, "intake.workflow_key", None, actor=OWNER)
        assert app_settings.effective(conn, "intake.workflow_key", "from-env") == "from-env"
    events = audit_rows(engine, "setting.changed")
    assert [(e.before["value"], e.after["value"]) for e in events] == [
        (None, "from-dashboard"),
        ("from-dashboard", None),
    ]


def test_only_known_and_valid_settings_are_stored(engine: Engine) -> None:
    with engine.begin() as conn:
        raises_code(
            "setting.unknown", app_settings.put, conn, "scheduler.enabled", "no", actor=OWNER
        )
        raises_code(
            "setting.invalid", app_settings.put, conn, "intake.workflow_key", "Bad Key", actor=OWNER
        )
        raises_code(
            "setting.invalid", app_settings.put, conn, "notify.telegram_chat_id", "abc", actor=OWNER
        )
        raises_code(
            "setting.invalid",
            app_settings.put,
            conn,
            "notify.dashboard_base_url",
            "ftp://x",
            actor=OWNER,
        )
        app_settings.put(conn, "notify.telegram_chat_id", "-1001234567890", actor=OWNER)
        app_settings.put(
            conn, "notify.dashboard_base_url", "https://lan.internal:8443", actor=OWNER
        )


def test_notifications_use_the_dashboard_values_over_the_environment(engine: Engine) -> None:
    vault = Vault(KEY)
    environment = NotificationSettings(
        telegram_chat_id="111", webhook_url=SecretStr("https://env.example/h")
    )
    with engine.begin() as conn:
        app_settings.put(conn, "notify.telegram_chat_id", "222", actor=OWNER)
        credentials.store(conn, vault, "notify.telegram_bot_token", "bot-token", actor=OWNER)
        resolved = resolved_settings(conn, environment, vault)
        assert resolved.telegram_chat_id == "222"
        assert (
            resolved.telegram_bot_token
            and resolved.telegram_bot_token.get_secret_value() == "bot-token"
        )
        assert (
            resolved.webhook_url
            and resolved.webhook_url.get_secret_value() == "https://env.example/h"
        )
        # Without a key the stored credentials are not used and the environment still works.
        assert resolved_settings(conn, environment, None).telegram_bot_token is None


def test_a_credential_that_does_not_open_is_skipped_not_fatal(engine: Engine) -> None:
    sealed_by_other_key = Vault(SecretStr(base64.urlsafe_b64encode(bytes([9]) * 32).decode()))
    with engine.begin() as conn:
        credentials.store(conn, sealed_by_other_key, "notify.webhook_url", "https://x", actor=OWNER)
        resolved = resolved_settings(conn, NotificationSettings(), Vault(KEY))
    assert resolved.webhook_url is None


# --- the approval gate -----------------------------------------------------------------------


def test_an_approval_needs_an_enabled_destination_with_a_credential(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video))

    def approve() -> int:
        with engine.begin() as conn:
            return publication.decide(
                conn,
                artifact_id=production.video,
                destination="youtube-science",
                decision="APPROVED",
                actor=OWNER,
            )

    def refused(code: str) -> None:
        with pytest.raises(ConflictError) as caught:
            approve()
        assert caught.value.code == code

    refused("destination.unknown")
    add(engine, "youtube-science")
    refused("destination.disabled")
    with engine.begin() as conn:
        destinations.change(conn, "youtube-science", actor=OWNER, enabled=True)
    refused("destination.credential_missing")
    with engine.begin() as conn:
        credentials.store(conn, Vault(KEY), "destination:youtube-science", SECRET, actor=OWNER)
    assert approve()


def _attach_package(engine: Engine, production: Any, brand: str | None) -> None:
    """Make the production look like an intake: a package record, with or without a brand."""
    package: dict[str, Any] = {"id": "PH-X-001", "package_revision": "1.0", "title": "t"}
    if brand is not None:
        package["brand_id"] = brand
    with engine.begin() as conn:
        instance = conn.execute(
            text(
                "SELECT t.workflow_instance_id FROM artifact a "
                "JOIN task_attempt s ON s.id = a.produced_by_attempt_id "
                "JOIN task_instance t ON t.id = s.task_id WHERE a.id = :a"
            ),
            {"a": production.video},
        ).scalar_one()
        token = submitters.enroll_submitter(conn, "video-editorial")
        credential_id = conn.execute(
            text("SELECT id FROM submitter_credential WHERE name = 'video-editorial'")
        ).scalar_one()
        assert token
        conn.execute(
            text(
                "INSERT INTO intake_record (package_id, package_revision, content_sha256, package, "
                "decision_record, decision_id, assets, warnings, submitter_credential_id, "
                "workflow_instance_id) VALUES ('PH-X-001', '1.0', :h, CAST(:p AS jsonb), "
                "'{}'::jsonb, 'DEC-X', '[]'::jsonb, '[]'::jsonb, :c, :i)"
            ),
            {"h": "a" * 64, "p": json.dumps(package), "c": credential_id, "i": instance},
        )


@pytest.mark.parametrize(
    ("brand", "expected"),
    [
        ("science", None),
        ("storytelling", "destination.brand_mismatch"),
        (None, "destination.brand_unknown"),
    ],
)
def test_a_package_may_only_go_to_a_destination_of_its_brand(
    engine: Engine, brand: str | None, expected: str | None
) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    add(engine, "youtube-science")
    with engine.begin() as conn:
        destinations.change(conn, "youtube-science", actor=OWNER, enabled=True)
        credentials.store(conn, Vault(KEY), "destination:youtube-science", SECRET, actor=OWNER)
    _attach_package(engine, production, brand)
    with engine.begin() as conn:
        call = {
            "artifact_id": production.video,
            "destination": "youtube-science",
            "decision": "APPROVED",
            "actor": OWNER,
        }
        if expected is None:
            assert publication.decide(conn, **call)  # type: ignore[arg-type]
        else:
            raises_code(expected, publication.decide, conn, **call)


def test_a_rejection_never_needs_a_ready_destination(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    with engine.begin() as conn:
        assert publication.decide(
            conn,
            artifact_id=production.video,
            destination="not-configured",
            decision="REJECTED",
            actor=OWNER,
        )


# --- the owner API ---------------------------------------------------------------------------


@pytest.fixture
def client(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with engine.begin() as conn:
        conn.execute(
            owner_session.insert().values(
                token_sha256=hashlib.sha256(SESSION.encode()).hexdigest(),
                csrf_sha256=hashlib.sha256(CSRF.encode()).hexdigest(),
                subject="owner-sub",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
    settings = _settings(fresh_database_url).model_copy(update={"credential_key": KEY})
    app = create_app(settings, StorageSettings(dir=tmp_path / "store"))
    with TestClient(app, base_url=ORIGIN) as api:
        api.cookies.set("ve_owner_session", SESSION, domain="lan.internal", path="/")
        api.cookies.set("ve_owner_csrf", CSRF, domain="lan.internal", path="/")
        yield api


WRITE = {"Origin": ORIGIN, "X-CSRF-Token": CSRF}


def test_the_dashboard_can_add_enable_and_connect_a_destination(client: TestClient) -> None:
    made = client.post(
        "/v1/owner/destinations",
        json={
            "id": "youtube-science",
            "platform": "youtube",
            "brand_id": "science",
            "label": "Science",
        },
        headers=WRITE,
    )
    assert made.status_code == 201 and made.json()["readiness"] == "disabled"
    enabled = client.patch(
        "/v1/owner/destinations/youtube-science", json={"enabled": True}, headers=WRITE
    )
    assert enabled.json()["readiness"] == "credential_missing"
    connected = client.put(
        "/v1/owner/destinations/youtube-science/credential", json={"value": SECRET}, headers=WRITE
    )
    assert connected.status_code == 200 and connected.json()["readiness"] == "ready"
    assert SECRET not in connected.text
    listing = client.get("/v1/owner/destinations")
    assert SECRET not in listing.text and listing.json()[0]["readiness"] == "ready"
    cleared = client.delete("/v1/owner/destinations/youtube-science/credential", headers=WRITE)
    assert cleared.json()["readiness"] == "credential_missing"


def test_a_credential_cannot_be_read_back_through_any_route(client: TestClient) -> None:
    client.put(
        "/v1/owner/credentials/notify.telegram_bot_token", json={"value": SECRET}, headers=WRITE
    )
    states = client.get("/v1/owner/credentials")
    assert SECRET not in states.text
    assert {s["name"]: s["present"] for s in states.json()} == {
        "notify.telegram_bot_token": True,
        "notify.webhook_url": False,
    }
    assert client.get("/v1/owner/credentials/notify.telegram_bot_token").status_code == 405


def test_the_configuration_routes_need_the_owner_and_csrf(client: TestClient) -> None:
    body = {"id": "x", "platform": "youtube", "brand_id": "y", "label": "z"}
    assert client.post("/v1/owner/destinations", json=body).status_code in (401, 403)
    client.cookies.clear()
    assert client.get("/v1/owner/destinations").status_code == 401
    assert client.get("/v1/owner/managed-settings").status_code == 401


def test_a_bad_platform_or_unknown_credential_is_refused(client: TestClient) -> None:
    bad = client.post(
        "/v1/owner/destinations",
        json={"id": "x", "platform": "facebook", "brand_id": "y", "label": "z"},
        headers=WRITE,
    )
    assert bad.status_code == 422
    unknown = client.put(
        "/v1/owner/credentials/oidc_client_secret", json={"value": "v"}, headers=WRITE
    )
    assert unknown.status_code == 404


def test_settings_show_the_stored_the_environment_and_the_effective_value(
    client: TestClient,
) -> None:
    client.put(
        "/v1/owner/managed-settings/intake.workflow_key",
        json={"value": "production"},
        headers=WRITE,
    )
    rows = {r["key"]: r for r in client.get("/v1/owner/managed-settings").json()}
    assert rows["intake.workflow_key"]["stored"] == "production"
    assert rows["intake.workflow_key"]["effective"] == "production"
    assert client.get("/v1/owner/settings").json()["intake_workflow_key"] == "production"
    client.put(
        "/v1/owner/managed-settings/intake.workflow_key", json={"value": None}, headers=WRITE
    )
    rows = {r["key"]: r for r in client.get("/v1/owner/managed-settings").json()}
    assert rows["intake.workflow_key"]["effective"] is None


def test_without_a_key_the_vault_is_reported_unavailable_and_credentials_are_refused(
    fresh_database_url: str, engine: Engine, tmp_path: Path
) -> None:
    with engine.begin() as conn:
        conn.execute(
            owner_session.insert().values(
                token_sha256=hashlib.sha256(SESSION.encode()).hexdigest(),
                csrf_sha256=hashlib.sha256(CSRF.encode()).hexdigest(),
                subject="owner-sub",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
    app = create_app(_settings(fresh_database_url), StorageSettings(dir=tmp_path / "store"))
    with TestClient(app, base_url=ORIGIN) as api:
        api.cookies.set("ve_owner_session", SESSION, domain="lan.internal", path="/")
        api.cookies.set("ve_owner_csrf", CSRF, domain="lan.internal", path="/")
        assert api.get("/v1/owner/vault").json() == {"available": False}
        refused = api.put(
            "/v1/owner/credentials/notify.webhook_url", json={"value": "v"}, headers=WRITE
        )
        assert refused.status_code == 503
        assert refused.json()["error"]["code"] == "credential.vault_unavailable"
