"""Z2 integration tests for the TikTok/Zernio data layer, owner API, and native shutdown.

Everything here runs against an isolated PostgreSQL database created by the shared fixtures.
No test reaches TikTok or Zernio: external transports are not called, and API tests only write the
local vault.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command as alembic_command
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from test_owner_api import _settings

from ve_api.app import create_app
from ve_orchestrator import app_settings, credentials, tiktok_accounts
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_orchestrator.vault import Vault
from ve_persistence.audit import Actor
from ve_persistence.db import make_engine
from ve_persistence.migrate import alembic_config
from ve_persistence.schema import owner_session
from ve_shared.logging import ConsoleFormatter, JsonFormatter, redact, scrub_text

pytestmark = pytest.mark.integration

OWNER = Actor("user", "owner-sub")
KEY = SecretStr(base64.urlsafe_b64encode(bytes([7]) * 32).decode())
SECRET = "sk_test_canary-that-must-never-leak"
ORIGIN = "https://lan.internal:8443"
SESSION, CSRF = "zernio-session", "zernio-csrf"
WRITE = {"Origin": ORIGIN, "X-CSRF-Token": CSRF}


def raises_code(code: str, call: Any, *args: Any, **kwargs: Any) -> None:
    with pytest.raises((ConflictError, UnprocessableError)) as caught:
        call(*args, **kwargs)
    assert caught.value.code == code


def _integrity(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> None:
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text(sql), params or {})


def _insert_destination(
    engine: Engine, destination_id: str, platform: str = "tiktok", brand: str = "science"
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publishing_destination (id, platform, brand_id, label) "
                "VALUES (:id, :platform, :brand, :id)"
            ),
            {"id": destination_id, "platform": platform, "brand": brand},
        )


def _legacy_tiktok_rows(engine: Engine) -> None:
    """Insert minimal 0045-era native rows; replica role skips unrelated parent tables only."""
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text(
                "INSERT INTO tiktok_snapshot "
                "(publication_id, account_id, account_remote_id, mode, artifact_id, sha256, "
                " caption, dedupe_key) VALUES "
                "(:pub, 'legacy', 'legacy-remote', 'public', :art, :sha, 'old caption', 'legacy')"
            ),
            {"pub": uuid.uuid4(), "art": uuid.uuid4(), "sha": "a" * 64},
        )
        conn.execute(
            text(
                "INSERT INTO tiktok_attempt "
                "(publication_id, generation, account_remote_id, state, mode, payload_version) "
                "VALUES (:pub, 1, 'legacy-remote', 'PROCESSING', 'public', 1)"
            ),
            {"pub": uuid.uuid4()},
        )


# --- migration and native legacy fixture -----------------------------------------------------


def test_0046_upgrade_keeps_old_native_rows_native_and_downgrade_is_symmetric(
    empty_database_url: str,
) -> None:
    config = alembic_config(empty_database_url)
    alembic_command.upgrade(config, "0045")
    engine = make_engine(empty_database_url)
    try:
        _legacy_tiktok_rows(engine)
        alembic_command.upgrade(config, "head")
        with engine.connect() as conn:
            snapshot = conn.execute(
                text("SELECT provider FROM tiktok_snapshot WHERE dedupe_key = 'legacy'")
            ).scalar_one()
            attempt = conn.execute(
                text("SELECT provider, idempotency_key, status_uncertain FROM tiktok_attempt")
            ).one()
            assert snapshot == "native"
            assert (attempt.provider, attempt.idempotency_key, attempt.status_uncertain) == (
                "native",
                None,
                False,
            )
            assert conn.execute(text("SELECT to_regclass('zernio_binding')")).scalar_one()
            assert conn.execute(text("SELECT to_regclass('zernio_upload')")).scalar_one()
        alembic_command.downgrade(config, "0045")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('zernio_binding')")).scalar_one() is None
            columns = {
                row.column_name
                for row in conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'tiktok_attempt' AND table_schema = 'public'"
                    )
                )
            }
            assert "provider" not in columns and "idempotency_key" not in columns
        alembic_command.upgrade(config, "head")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT provider FROM tiktok_attempt")).scalar_one() == "native"
    finally:
        engine.dispose()


def test_0046_downgrade_refuses_when_zernio_binding_exists(empty_database_url: str) -> None:
    config = alembic_config(empty_database_url)
    alembic_command.upgrade(config, "head")
    engine = make_engine(empty_database_url)
    try:
        _insert_destination(engine, "tt")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO zernio_binding "
                    "(destination_id, brand_id, profile_id, account_id) "
                    "VALUES ('tt', 'science', 'prof-1', 'acct-1')"
                )
            )
        with pytest.raises(RuntimeError, match="Zernio TikTok data exists"):
            alembic_command.downgrade(config, "0045")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM zernio_binding")).scalar_one() == 1
    finally:
        engine.dispose()


# --- schema constraints, uniqueness, trigger, manual-export race ----------------------------


def test_zernio_binding_is_tiktok_only_and_unique_per_profile_account(engine: Engine) -> None:
    _insert_destination(engine, "tt", "tiktok", "science")
    _insert_destination(engine, "tt-general", "tiktok", "general")
    _insert_destination(engine, "yt", "youtube", "science")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO zernio_binding (destination_id, brand_id, profile_id, account_id) "
                "VALUES ('tt', 'science', 'prof-1', 'acct-1')"
            )
        )
    _integrity(
        engine,
        "INSERT INTO zernio_binding (destination_id, brand_id, profile_id, account_id) "
        "VALUES ('tt-general', 'general', 'prof-1', 'acct-1')",
    )
    _integrity(
        engine,
        "INSERT INTO zernio_binding (destination_id, brand_id, profile_id, account_id) "
        "VALUES ('yt', 'science', 'prof-2', 'acct-2')",
    )


def test_attempt_provider_constraints_and_immutability(engine: Engine) -> None:
    base = (
        "INSERT INTO tiktok_attempt "
        "(publication_id, generation, provider, idempotency_key, payload_digest, "
        " account_remote_id, state, mode, payload_version) VALUES "
    )
    pub = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text(
                base
                + "(:p, 1, 'zernio', 'idem-1', :d, 'remote', 'RETRY_WAIT', 'public', 1)"
            ),
            {"p": pub, "d": "b" * 64},
        )
    _integrity(
        engine,
        base + "(:p, 2, 'zernio', 'idem-1', :d, 'remote', 'RETRY_WAIT', 'public', 1)",
        {"p": str(uuid.uuid4()), "d": "b" * 64},
    )
    _integrity(
        engine,
        base + "(:p, 2, 'zernio', NULL, :d, 'remote', 'RETRY_WAIT', 'public', 1)",
        {"p": str(uuid.uuid4()), "d": "b" * 64},
    )
    _integrity(
        engine,
        base + "(:p, 2, 'native', 'idem-2', :d, 'remote', 'RETRY_WAIT', 'public', 1)",
        {"p": str(uuid.uuid4()), "d": "b" * 64},
    )
    _integrity(
        engine,
        base + "(:p, 2, 'other', NULL, NULL, 'remote', 'RETRY_WAIT', 'public', 1)",
        {"p": str(uuid.uuid4())},
    )
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text(base + "(:p, 1, 'native', NULL, NULL, 'remote', 'RETRY_WAIT', 'public', 1)"),
            {"p": str(uuid.uuid4())},
        )
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE tiktok_attempt SET provider = 'zernio' WHERE provider = 'native'")
            )
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE tiktok_attempt SET idempotency_key = 'late' WHERE provider = 'native'")
            )
    shared = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text(
                "INSERT INTO tiktok_snapshot "
                "(publication_id, provider, account_id, account_remote_id, mode, artifact_id, "
                " sha256, caption, dedupe_key) VALUES "
                "(:p, 'zernio', 'acc', 'remote', 'public', :a, :h, 'caption', 'zernio-snap')"
            ),
            {"p": shared, "a": str(uuid.uuid4()), "h": "a" * 64},
        )
    # A legacy binary inserts a native attempt without a provider value; the snapshot guard stops it.
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    base
                    + "(:p, 1, 'native', NULL, NULL, 'remote', 'UPLOADING', 'public', 1)"
                ),
                {"p": shared},
            )


def test_upload_and_oauth_checks(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text(
                "INSERT INTO zernio_upload "
                "(id, publication_id, generation, artifact_id, state, bytes_sent) "
                "VALUES ('upload-1', :p, 1, :a, 'UPLOAD_REQUESTED', 0)"
            ),
            {"p": uuid.uuid4(), "a": uuid.uuid4()},
        )
    _integrity(
        engine,
        "UPDATE zernio_upload SET state = 'UPLOAD_CONFIRMED' WHERE id = 'upload-1'",
    )
    _integrity(
        engine,
        "UPDATE zernio_upload SET state = 'BOGUS' WHERE id = 'upload-1'",
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE zernio_upload SET state = 'UPLOAD_CONFIRMED', bytes_sent = 10, "
                "sha256 = :h WHERE id = 'upload-1'"
            ),
            {"h": "c" * 64},
        )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO zernio_oauth_flow "
                "(state_sha256, owner_subject, profile_id, redirect_url, expires_at) "
                "VALUES (:s, 'owner-sub', 'prof-1', 'https://app.example.invalid/cb', now())"
            ),
            {"s": "d" * 64},
        )
    _integrity(
        engine,
        "INSERT INTO zernio_oauth_flow "
        "(state_sha256, owner_subject, profile_id, redirect_url, expires_at) "
        "VALUES (:s, 'owner-sub', 'prof-1', 'http://app.example.invalid/cb', now())",
        {"s": "e" * 64},
    )


def test_manual_export_active_race_is_serialized(engine: Engine) -> None:
    _insert_destination(engine, "tt-export")
    artifact = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO artifact (id, artifact_type, storage_provider, object_key) "
                "VALUES (:a, 'video', 'test', :k)"
            ),
            {"a": artifact, "k": f"zernio-test/{artifact}"},
        )
    insert = (
        "INSERT INTO tiktok_manual_export "
        "(artifact_id, destination_id, sha256, created_by) "
        "VALUES (:a, 'tt-export', :h, 'owner-sub') RETURNING id"
    )
    with engine.begin() as conn:
        first = conn.execute(text(insert), {"a": artifact, "h": "f" * 64}).scalar_one()
    _integrity(engine, insert, {"a": artifact, "h": "f" * 64})
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE tiktok_manual_export SET state = 'CANCELLED' WHERE id = :id"),
            {"id": first},
        )
        second = conn.execute(text(insert), {"a": artifact, "h": "f" * 64}).scalar_one()
    _integrity(engine, insert, {"a": artifact, "h": "f" * 64})
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE tiktok_manual_export SET state = 'CANCELLED' WHERE id = :id"),
            {"id": second},
        )
        conn.execute(
            text(
                "UPDATE tiktok_manual_export SET state = 'CONFIRMED', confirmed_at = now() "
                "WHERE id = :id"
            ),
            {"id": second},
        )


# --- RCV-01 managed setting ------------------------------------------------------------------


def test_zernio_setting_definition_default_update_validate_and_reset(
    engine: Engine,
) -> None:
    definition = app_settings.DEFINITIONS[app_settings.TIKTOK_ZERNIO_ENABLED_KEY]
    assert definition.kind == "boolean"
    assert definition.default is False
    assert definition.allowed_values == ("true", "false")
    assert definition.nullable is True and definition.required is False
    assert definition.scope == ("read", "write", "reset")
    assert definition.recovery
    with engine.connect() as conn:
        assert app_settings.tiktok_zernio_enabled(conn) is False
    with engine.begin() as conn:
        app_settings.put(conn, app_settings.TIKTOK_ZERNIO_ENABLED_KEY, "true", actor=OWNER)
    with engine.connect() as conn:
        assert app_settings.tiktok_zernio_enabled(conn) is True
    with engine.begin() as conn:
        with pytest.raises(UnprocessableError) as caught:
            app_settings.put(conn, app_settings.TIKTOK_ZERNIO_ENABLED_KEY, "1", actor=OWNER)
        assert caught.value.code == "setting.invalid"
        assert caught.value.details["key"] == app_settings.TIKTOK_ZERNIO_ENABLED_KEY
    with engine.begin() as conn:
        app_settings.put(conn, app_settings.TIKTOK_ZERNIO_ENABLED_KEY, None, actor=OWNER)
    with engine.connect() as conn:
        assert app_settings.tiktok_zernio_enabled(conn) is False


def test_native_setting_cannot_enable_native_or_zernio(engine: Engine) -> None:
    with engine.begin() as conn:
        app_settings.put(conn, app_settings.TIKTOK_ENABLED_KEY, "true", actor=OWNER)
    with engine.connect() as conn:
        assert app_settings.stored(conn)[app_settings.TIKTOK_ENABLED_KEY] is True
        assert tiktok_accounts.sending_enabled(conn) is False
        assert app_settings.tiktok_zernio_enabled(conn) is False
        raises_code("tiktok.native_disabled", tiktok_accounts.reject_native)


# --- native local block before vault and network ---------------------------------------------


def test_native_entry_points_reject_before_credentials_or_http(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publishing_account (id, platform, label) "
                "VALUES ('tt-main', 'tiktok', 'TikTok')"
            )
        )

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("native path read a credential or touched HTTP")

    monkeypatch.setattr(credentials, "read", forbidden)
    monkeypatch.setattr(credentials, "store", forbidden)
    http = httpx.Client()
    try:
        calls = (
            lambda: tiktok_accounts.ensure_access(engine, None, "tt-main", http),
            lambda: tiktok_accounts.check_account(
                engine, None, "tt-main", http, actor=OWNER
            ),
            lambda: tiktok_accounts.disconnect(
                engine, None, "tt-main", http, actor=OWNER
            ),
            lambda: tiktok_accounts.store_new_token(
                None,
                None,
                "tt-main",
                type("T", (), {"refresh_token": "r", "access_token": "a"})(),
                actor=OWNER,
            ),
        )
        for call in calls:
            raises_code("tiktok.native_disabled", call)
    finally:
        http.close()


# --- owner API: setting, write-only key, CSRF, viewer, audit, env ignored -------------------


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


def test_owner_setting_api_exposes_rcv01_metadata_and_reset(
    client: TestClient,
) -> None:
    path = f"/v1/owner/managed-settings/{app_settings.TIKTOK_ZERNIO_ENABLED_KEY}"
    rows = {
        row["key"]: row
        for row in client.get("/v1/owner/managed-settings").json()
        if row["key"] == app_settings.TIKTOK_ZERNIO_ENABLED_KEY
    }
    row = rows[app_settings.TIKTOK_ZERNIO_ENABLED_KEY]
    assert row["stored"] is None and row["effective"] == "false"
    assert row["default"] == "false"
    assert row["kind"] == "boolean"
    assert row["allowed_values"] == ["true", "false"]
    assert row["scope"] == ["read", "write", "reset"]
    assert row["recovery"]
    assert client.put(path, json={"value": "true"}, headers=WRITE).status_code == 204
    assert next(
        r for r in client.get("/v1/owner/managed-settings").json()
        if r["key"] == app_settings.TIKTOK_ZERNIO_ENABLED_KEY
    )["effective"] == "true"
    bad = client.put(path, json={"value": "1"}, headers=WRITE)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "setting.invalid"
    assert client.put(path, json={"value": None}, headers=WRITE).status_code == 204
    assert next(
        r for r in client.get("/v1/owner/managed-settings").json()
        if r["key"] == app_settings.TIKTOK_ZERNIO_ENABLED_KEY
    )["effective"] == "false"


def test_owner_zernio_key_is_write_only_replaced_audited_and_env_ignored(
    client: TestClient,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZERNIO_API_KEY", "env-canary-must-be-ignored")
    monkeypatch.setenv("LATE_API_KEY", "late-canary-must-be-ignored")
    path = "/v1/owner/zernio/credential"
    assert client.get(path).json()["configured"] is False
    assert client.put(path, json={"value": SECRET}).status_code in (401, 403)
    denied = client.put(path, json={"value": SECRET}, headers={"Origin": ORIGIN})
    assert denied.status_code in (401, 403)
    with engine.begin() as conn:
        conn.execute(text("UPDATE app_user SET role = 'viewer' WHERE subject = 'owner-sub'"))
    assert client.put(path, json={"value": SECRET}, headers=WRITE).status_code == 403
    with engine.begin() as conn:
        conn.execute(text("UPDATE app_user SET role = 'owner' WHERE subject = 'owner-sub'"))

    def no_external(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("saving or opening Zernio settings called an external transport")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_external)
    assert client.put(path, json={"value": SECRET}, headers=WRITE).status_code == 204
    state = client.get(path)
    assert state.json()["configured"] is True and state.json()["updated_at"] is not None
    assert SECRET not in state.text
    listing = client.get("/v1/owner/credentials")
    assert SECRET not in listing.text
    assert client.get("/v1/owner/managed-settings").status_code == 200
    with engine.connect() as conn:
        dump = str(conn.execute(text("SELECT * FROM audit_event")).all())
        ciphertext = bytes(
            conn.execute(
                text("SELECT ciphertext FROM credential WHERE name = 'zernio.api_key'")
            ).scalar_one()
        )
        assert credentials.read_zernio_api_key(conn, Vault(KEY)) == SECRET
        assert SECRET.encode() not in ciphertext
        assert conn.execute(
            text("SELECT count(*) FROM zernio_credential WHERE credential_name = 'zernio.api_key'")
        ).scalar_one() == 1
    assert SECRET not in dump
    replacement = "sk_test_replacement-canary"
    assert client.put(path, json={"value": replacement}, headers=WRITE).status_code == 204
    with engine.connect() as conn:
        assert credentials.read_zernio_api_key(conn, Vault(KEY)) == replacement
        events = conn.execute(
            text("SELECT after FROM audit_event WHERE action = 'credential.set'")
        ).all()
        assert len(events) == 2
    assert SECRET not in str(events) and replacement not in str(events)
    assert client.delete(path, headers=WRITE).status_code == 204
    assert client.get(path).json() == {"configured": False, "updated_at": None}
    with engine.connect() as conn:
        assert credentials.read_zernio_api_key(conn, Vault(KEY)) is None


def test_native_owner_routes_reject_without_vault_reads(
    client: TestClient,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publishing_account (id, platform, label) "
                "VALUES ('tt-main', 'tiktok', 'TikTok')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO publishing_destination "
                "(id, platform, brand_id, label, enabled) "
                "VALUES ('yt-ok', 'youtube', 'science', 'YouTube', false)"
            )
        )
    monkeypatch.setattr(
        credentials,
        "read",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("vault read")),
    )
    public_write = {"Origin": "https://video.example", "X-CSRF-Token": CSRF}
    for method, path, body, headers in (
        ("post", "/v1/owner/publishing-accounts/tt-main/connect", None, public_write),
        ("post", "/v1/owner/publishing-accounts/tt-main/check", {}, WRITE),
        ("post", "/v1/owner/publishing-accounts/tt-main/disconnect", None, WRITE),
    ):
        response = getattr(client, method)(path, json=body, headers=headers)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "tiktok.native_disabled"
    listing = client.get("/v1/owner/destinations")
    assert listing.status_code == 200
    assert {d["id"] for d in listing.json()} == {"yt-ok"}


# --- log redaction canaries ------------------------------------------------------------------


def test_logging_redacts_sdk_http_oauth_headers_query_and_api_keys() -> None:
    key = "sk_" + "0123456789abcdef" * 4
    test_key = "sk_test_oauth_canary_1234567890"
    token = "bearer-canary-value-123"
    signed = (
        "https://storage.zernio.invalid/upload/abc?X-Amz-Signature=sig-canary&"
        "X-Amz-Credential=cred-canary"
    )
    oauth = "https://auth.example.invalid/callback?code=code-canary&state=state-canary"
    header = "Authorization: Bearer " + token
    text = f"{key} {test_key} {signed} {oauth} {header} X-Api-Key: header-canary"
    scrubbed = scrub_text(text)
    for canary in (
        key,
        test_key,
        token,
        "sig-canary",
        "cred-canary",
        "code-canary",
        "state-canary",
        "header-canary",
    ):
        assert canary not in scrubbed
    assert redact({"Authorization": token, "upload_url": signed, "ok": "x"}) == {
        "Authorization": "[REDACTED]",
        "upload_url": "[REDACTED]",
        "ok": "x",
    }
    record = logging.LogRecord(
        "zernio.sdk", logging.ERROR, __file__, 1, "request failed: %s", (text,), None
    )
    record.fields = {"headers": {"Authorization": token}, "message": oauth}
    record.exc_info = (
        RuntimeError,
        RuntimeError("ZERNIO_API_KEY=" + test_key),
        None,
    )
    for formatter in (JsonFormatter("api"), ConsoleFormatter("api")):
        output = formatter.format(record)
        assert "canary" not in output
        assert "sig-canary" not in output
    assert json.loads(JsonFormatter("api").format(record))["msg"].startswith("request failed")
