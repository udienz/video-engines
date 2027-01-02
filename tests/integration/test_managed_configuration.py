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
from execsupport import FakeWorker, at, chain_definition, publish, start_instance, task_ids
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text
from test_owner_api import _settings
from test_publication_gate import CFG, report, running_check

from ve_api import submitters
from ve_api.app import create_app
from ve_contracts.narration import LIBRA_LANGUAGES
from ve_orchestrator import (
    app_settings,
    credential_tool,
    credentials,
    destinations,
    publication,
    switches,
)
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.execution.settings import ExecutionSettings
from ve_orchestrator.notifications import NotificationSettings, resolved_settings
from ve_orchestrator.publication import UPLOAD_PLATFORMS
from ve_orchestrator.vault import Vault, VaultOpenError, VaultUnavailableError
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


@pytest.mark.parametrize(
    ("platform", "enabled", "readiness"),
    [("youtube", False, "disabled"), ("tiktok", True, "credential_missing")],
)
def test_a_destination_is_created_with_its_platform_default_and_audited(
    engine: Engine, platform: str, enabled: bool, readiness: str
) -> None:
    add(engine, "made", platform)
    with engine.connect() as conn:
        (found,) = destinations.list_all(conn)
    assert (found.id, found.enabled, found.readiness) == ("made", enabled, readiness)
    (event,) = audit_rows(engine, "destination.created")
    assert event.entity_id == "made" and event.actor_id == "owner-sub"
    assert event.after["enabled"] is enabled


def test_only_a_disabled_destination_can_be_deleted_and_its_slot_is_freed(engine: Engine) -> None:
    add(engine, "old", "tiktok")
    with engine.begin() as conn:
        raises_code("destination.delete_enabled", destinations.remove, conn, "old", actor=OWNER)
        destinations.change(conn, "old", actor=OWNER, enabled=False)
        raises_code("destination.not_found", destinations.remove, conn, "none", actor=OWNER)
        destinations.remove(conn, "old", actor=OWNER)
    add(engine, "new", "tiktok")  # the platform and brand slot is free again
    with engine.connect() as conn:
        assert [d.id for d in destinations.list_all(conn)] == ["new"]
    assert audit_rows(engine, "destination.deleted")[0].entity_id == "old"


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
    add(engine, "youtube-rest", brand=destinations.EVERY_BRAND)
    with engine.begin() as conn:
        # A destination made for one brand keeps that brand; the other takes the rest.
        assert destinations.resolve(conn, "youtube", "storytelling").id == "youtube-rest"
        assert destinations.resolve(conn, "youtube", "science").id == "youtube-science"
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
        for name, invalid in [
            ("daily", "yes"),
            ("quiet_hours", "24"),
            ("quiet_hours", "1.5"),
            ("daily_at", "24:00"),
            ("weekly_at", "7:60"),
            ("weekday", "Funday"),
            ("timezone", "../UTC"),
        ]:
            raises_code(
                "setting.invalid", app_settings.put, conn, "notify." + name, invalid, actor=OWNER
            )
        # The 3D model limits: a day of shrinking and 500,000 faces are the most a value may be.
        for name, invalid in (
            ("shrink_minutes", "1441"),
            ("shrink_minutes", "4"),
            ("max_source_triangles", "500001"),
            ("max_source_triangles", "49999"),
            ("max_source_triangles", "many"),
            ("max_render_triangles", "500001"),
            ("max_render_triangles", "49999"),
            ("max_render_triangles", "many"),
            ("spin_rpm", "0"),
            ("spin_rpm", "31"),
            ("spin_rpm", "abc"),
        ):
            raises_code(
                "setting.invalid",
                app_settings.put,
                conn,
                "visual.model3d." + name,
                invalid,
                actor=OWNER,
            )
        assert app_settings.model3d(app_settings.stored(conn)).max_source_triangles == 50_000
        assert app_settings.model3d(app_settings.stored(conn)).max_render_triangles == 50_000
        assert app_settings.model3d(app_settings.stored(conn)).spin_rpm == 5.6
        app_settings.put(conn, "visual.model3d.shrink_minutes", "1440", actor=OWNER)
        app_settings.put(conn, "visual.model3d.max_source_triangles", "500000", actor=OWNER)
        app_settings.put(conn, "visual.model3d.max_render_triangles", "500000", actor=OWNER)
        app_settings.put(conn, "visual.model3d.spin_rpm", "8.5", actor=OWNER)
        assert app_settings.model3d(app_settings.stored(conn)).max_source_triangles == 500_000
        assert app_settings.model3d(app_settings.stored(conn)).max_render_triangles == 500_000
        assert app_settings.model3d(app_settings.stored(conn)).spin_rpm == 8.5
        app_settings.put(conn, "visual.model3d.shrink_minutes", None, actor=OWNER)
        app_settings.put(conn, "visual.model3d.max_source_triangles", None, actor=OWNER)
        app_settings.put(conn, "visual.model3d.max_render_triangles", None, actor=OWNER)
        app_settings.put(conn, "visual.model3d.spin_rpm", None, actor=OWNER)
        assert app_settings.model3d(app_settings.stored(conn)).spin_rpm == 5.6
        app_settings.put(conn, "notify.daily", "true", actor=OWNER)
        assert app_settings.stored(conn)["notify.daily"] is True
        app_settings.put(conn, "notify.daily", None, actor=OWNER)
        assert "notify.daily" not in app_settings.stored(conn)
        # Studio's automatic uploads are private only: anything else has its own code.
        for value in ("public", "unlisted"):
            raises_code(
                "studio.publish_privacy_not_allowed",
                app_settings.put,
                conn,
                "studio.publish.privacy",
                value,
                actor=OWNER,
            )
        app_settings.put(conn, "studio.publish.privacy", "private", actor=OWNER)
        # Studio production settings take only their own values.
        for key, value in (
            ("studio.render.renderer", "blender"),
            ("studio.image.strategy", "random"),
            ("studio.image.price_usd", "-1"),
            ("studio.token.price_idr", "-1"),
            ("studio.token.price_idr", "10000001"),
            ("studio.token.price_idr", "murah"),
            ("studio.token.video_million", "-1"),
            ("studio.image.model", "bad model"),
            ("studio.tts.engine", "espeak"),
            ("studio.tts.engine", "f5"),
            ("studio.tts.engine", "piper"),
            ("studio.tts.model", "libra-1"),
            ("studio.tts.voice", "nobody"),
        ):
            raises_code("setting.invalid", app_settings.put, conn, key, value, actor=OWNER)
        app_settings.put(conn, "studio.render.renderer", "remotion", actor=OWNER)
        app_settings.put(conn, "studio.image.model", "openai/gpt-image-1", actor=OWNER)
        # Production settings expose only the deployed Libra worker's profile.
        app_settings.put(conn, "studio.tts.engine", "libra", actor=OWNER)
        for key, value in (("studio.tts.model", "F5-TTS-INDO-FINETUNE-V2"),):
            raises_code("setting.invalid", app_settings.put, conn, key, value, actor=OWNER)
        raises_code(
            "setting.unknown",
            app_settings.put,
            conn,
            "studio.tts.nfe",
            "32",
            actor=OWNER,
        )
        app_settings.put(conn, "studio.tts.voice", "nina", actor=OWNER)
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


def test_approval_records_before_the_destination_is_ready_and_handoff_refuses(
    engine: Engine,
) -> None:
    """A QC override is the owner's decision about the artifact; readiness gates the handoff."""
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

    def handoff() -> Any:
        with engine.begin() as conn:
            return publication.hand_off(
                conn, artifact_id=production.video, destination="youtube-science", actor=OWNER
            )

    def refused(call: Any, code: str) -> None:
        with pytest.raises(ConflictError) as caught:
            call()
        assert caught.value.code == code

    refused(approve, "destination.unknown")
    add(engine, "youtube-science")
    # Recording the decision does not need a ready destination.
    approval = approve()
    refused(handoff, "destination.disabled")
    with engine.begin() as conn:
        destinations.change(conn, "youtube-science", actor=OWNER, enabled=True)
    refused(handoff, "destination.credential_missing")
    with engine.begin() as conn:
        credentials.store(conn, Vault(KEY), "destination:youtube-science", SECRET, actor=OWNER)
    handed = handoff()
    assert handed.approval_id == approval


def test_a_qc_override_is_recorded_while_every_destination_is_disabled(engine: Engine) -> None:
    """RCV-01 R2: the owner's override is an artifact decision, not a publication."""
    production = running_check(engine)
    production.complete(report(production.video, "FAIL", severity="critical"))
    add(engine, "youtube-lab")
    with engine.begin() as conn:
        approval = publication.decide(
            conn,
            artifact_id=production.video,
            destination="youtube-lab",
            decision="APPROVED",
            actor=OWNER,
            reason="QC findings reviewed by the owner",
            qc_override=True,
        )
        row = conn.execute(
            text("SELECT qc_override, reason FROM approval WHERE id = :a"), {"a": approval}
        ).one()
        publications = conn.execute(text("SELECT count(*) FROM publication")).scalar_one()
    assert (row.qc_override, row.reason) == (True, "QC findings reviewed by the owner")
    assert publications == 0
    with pytest.raises(ConflictError) as caught, engine.begin() as conn:
        publication.hand_off(
            conn, artifact_id=production.video, destination="youtube-lab", actor=OWNER
        )
    assert caught.value.code == "destination.disabled"


def _intake(
    engine: Engine,
    instance: Any,
    package: dict[str, Any],
    assets: list[dict[str, Any]] | None = None,
) -> None:
    """Make an instance look like an intake: a package record carrying ``package``."""
    package = {"id": "PH-X-001", "package_revision": "1.0", "title": "t", **package}
    with engine.begin() as conn:
        assert submitters.enroll_submitter(conn, "video-editorial")
        credential_id = conn.execute(
            text("SELECT id FROM submitter_credential WHERE name = 'video-editorial'")
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO intake_record (package_id, package_revision, content_sha256, package, "
                "decision_record, decision_id, assets, warnings, submitter_credential_id, "
                "workflow_instance_id) VALUES ('PH-X-001', '1.0', :h, CAST(:p AS jsonb), "
                "'{}'::jsonb, 'DEC-X', CAST(:a AS jsonb), '[]'::jsonb, :c, :i)"
            ),
            {
                "h": "a" * 64,
                "p": json.dumps(package),
                "a": json.dumps(assets or []),
                "c": credential_id,
                "i": instance,
            },
        )


def _attach_package(engine: Engine, production: Any, brand: str | None) -> None:
    """Make the production look like an intake, with or without a brand."""
    with engine.begin() as conn:
        instance = conn.execute(
            text(
                "SELECT t.workflow_instance_id FROM artifact a "
                "JOIN task_attempt s ON s.id = a.produced_by_attempt_id "
                "JOIN task_instance t ON t.id = s.task_id WHERE a.id = :a"
            ),
            {"a": production.video},
        ).scalar_one()
    _intake(engine, instance, {} if brand is None else {"brand_id": brand})


@pytest.mark.parametrize(
    ("serves", "brand", "expected"),
    [
        ("science", "science", None),
        ("science", "storytelling", "destination.brand_mismatch"),
        ("science", None, "destination.brand_unknown"),
        ("all", "storytelling", None),
        ("all", None, "destination.brand_unknown"),
        # The brand has a channel of its own, so its Videos never go to the one for the rest.
        ("all", "science", "destination.brand_mismatch"),
    ],
)
def test_a_package_may_only_go_to_a_destination_that_serves_its_brand(
    engine: Engine, serves: str, brand: str | None, expected: str | None
) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    add(engine, "youtube-science", brand=serves)
    if serves == destinations.EVERY_BRAND:
        add(engine, "youtube-own", brand="science")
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
    assert made.json()["serves_every_brand"] is False
    single = client.post(
        "/v1/owner/destinations",
        json={"id": "my-channel", "platform": "youtube", "label": "My channel"},
        headers=WRITE,
    )
    assert single.status_code == 201 and single.json()["serves_every_brand"] is True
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
    states = {d["id"]: d["readiness"] for d in listing.json()}
    assert SECRET not in listing.text
    assert states == {"my-channel": "disabled", "youtube-science": "ready"}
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
        "backup.restic_password": False,
        "youtube.client_id": False,
        "youtube.client_secret": False,
        "meta.app_id": False,
        "meta.app_secret": False,
        "meta.login_config_id": False,
        "footage.pexels_api_key": False,
        "footage.pixabay_api_key": False,
        "studio.image_api_key": False,
        "studio.image_fallback_api_key": False,
        "visual.acquire_router_api_key": False,
        "visual.smithsonian_api_key": False,
        "visual.sketchfab_api_token": False,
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


def test_settings_carry_plain_presentation_and_the_login_length_applies_to_the_next_login(
    client: TestClient, engine: Engine
) -> None:
    def rows() -> dict[str, Any]:
        return {r["key"]: r for r in client.get("/v1/owner/managed-settings").json()}

    shown = rows()
    # Every key has a category and a title; an unlisted one is an advanced setting of its group.
    categories = {"ai", "video", "suara", "penerbitan", "notifikasi", "sistem"}
    assert all(r["category"] in categories and r["title"] for r in shown.values())
    assert shown["studio.token.video_million"]["level"] == "basic"
    assert shown["exec.lease_seconds"]["level"] == "advanced"
    assert shown["exec.lease_seconds"]["category"] == "sistem"
    login = shown[app_settings.SESSION_HOURS_KEY]
    assert (login["source"], login["effective"]) == ("environment", "8")
    path = f"/v1/owner/managed-settings/{app_settings.SESSION_HOURS_KEY}"
    assert client.put(path, json={"value": "5"}, headers=WRITE).status_code == 422
    assert client.put(path, json={"value": "24"}, headers=WRITE).status_code == 204
    assert rows()[app_settings.SESSION_HOURS_KEY]["source"] == "ui"
    with engine.connect() as conn:
        assert app_settings.session_seconds(conn, 28800) == 86400
    assert client.put(path, json={"value": None}, headers=WRITE).status_code == 204
    with engine.connect() as conn:
        assert app_settings.session_seconds(conn, 28800) == 28800


def test_the_owner_can_pause_uploads_but_never_turn_on_what_the_host_switched_off(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = app_settings.PUBLISHING_SWITCH_KEY
    path = f"/v1/owner/managed-settings/{key}"

    def row() -> Any:
        return next(r for r in client.get("/v1/owner/managed-settings").json() if r["key"] == key)

    def enabled() -> bool:
        switches._expires = 0.0  # the stored values are cached for a few seconds
        return publication.publishing_enabled()

    assert (row()["source"], enabled()) == ("environment", True)
    assert client.put(path, json={"value": "maybe"}, headers=WRITE).status_code == 422
    assert client.put(path, json={"value": "false"}, headers=WRITE).status_code == 204
    assert (row()["source"], enabled()) == ("ui", False)
    assert client.put(path, json={"value": "true"}, headers=WRITE).status_code == 204
    assert enabled() is True
    # A host that switched uploads off keeps them off, whatever the dashboard says.
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "0")
    assert (row()["environment"], enabled()) == ("false", False)
    monkeypatch.delenv("VE_PUBLISHING_ENABLED")
    assert client.put(path, json={"value": None}, headers=WRITE).status_code == 204
    assert enabled() is True


def test_animation_setting_api_default_update_validate_and_reset(
    client: TestClient, engine: Engine
) -> None:
    key = app_settings.ANIMATION_2D_KEY
    path = f"/v1/owner/managed-settings/{key}"

    def row() -> Any:
        return next(r for r in client.get("/v1/owner/managed-settings").json() if r["key"] == key)

    assert row()["effective"] == "true"
    assert row()["stored"] is None
    assert row()["allowed_values"] == ["true", "false"]
    assert client.put(path, json={"value": "true"}, headers=WRITE).status_code == 204
    assert row()["effective"] == "true"
    with engine.connect() as conn:
        assert app_settings.animation_2d_enabled(conn, False) is True
        assert app_settings.stored(conn)[key] is True
    assert client.put(path, json={"value": "1"}, headers=WRITE).status_code == 422
    assert row()["effective"] == "true"
    assert client.put(path, json={"value": "false"}, headers=WRITE).status_code == 204
    assert row()["stored"] == "false"
    assert client.put(path, json={"value": None}, headers=WRITE).status_code == 204
    assert row()["stored"] is None and row()["effective"] == "true"
    with engine.connect() as conn:
        assert app_settings.animation_2d_enabled(conn, True) is True


def test_the_long_video_limit_has_a_default_and_takes_only_a_listed_value(
    client: TestClient, engine: Engine
) -> None:
    key = app_settings.LONG_LIMIT_KEY
    path = f"/v1/owner/managed-settings/{key}"

    def row() -> Any:
        return next(r for r in client.get("/v1/owner/managed-settings").json() if r["key"] == key)

    def seconds() -> int:
        with engine.connect() as conn:
            return app_settings.long_limit_seconds(conn)

    assert (row()["stored"], row()["effective"], seconds()) == (None, "15", 900)
    assert row()["allowed_values"] == ["10", "15", "20"]
    for bad in ("12", "0", "15.5", "banyak"):
        refused = client.put(path, json={"value": bad}, headers=WRITE)
        assert refused.status_code == 422
        assert refused.json()["error"]["code"] == "setting.invalid"
    assert client.put(path, json={"value": "20"}, headers=WRITE).status_code == 204
    assert (row()["stored"], seconds()) == ("20", 1200)
    assert client.put(path, json={"value": None}, headers=WRITE).status_code == 204
    assert (row()["stored"], seconds()) == (None, 900)


def test_tiktok_settings_api_defaults_validation_update_and_reset(
    client: TestClient, engine: Engine
) -> None:
    keys = (
        app_settings.TIKTOK_ENABLED_KEY,
        app_settings.TIKTOK_MEDIA_ORIGIN_KEY,
        app_settings.TIKTOK_MEDIA_TTL_KEY,
    )

    def rows() -> dict[str, Any]:
        return {
            r["key"]: r for r in client.get("/v1/owner/managed-settings").json() if r["key"] in keys
        }

    def row(key: str) -> Any:
        return rows()[key]

    initial = rows()
    assert initial[app_settings.TIKTOK_ENABLED_KEY]["effective"] == "false"
    assert initial[app_settings.TIKTOK_ENABLED_KEY]["stored"] is None
    assert initial[app_settings.TIKTOK_ENABLED_KEY]["allowed_values"] == ["true", "false"]
    assert initial[app_settings.TIKTOK_MEDIA_ORIGIN_KEY]["effective"] is None
    assert initial[app_settings.TIKTOK_MEDIA_ORIGIN_KEY]["stored"] is None
    assert initial[app_settings.TIKTOK_MEDIA_TTL_KEY]["effective"] == "90"
    assert initial[app_settings.TIKTOK_MEDIA_TTL_KEY]["stored"] is None
    for key in keys:
        assert initial[key]["group"] == "Publikasi"

    enabled_path = f"/v1/owner/managed-settings/{app_settings.TIKTOK_ENABLED_KEY}"
    origin_path = f"/v1/owner/managed-settings/{app_settings.TIKTOK_MEDIA_ORIGIN_KEY}"
    ttl_path = f"/v1/owner/managed-settings/{app_settings.TIKTOK_MEDIA_TTL_KEY}"
    assert client.put(enabled_path, json={"value": "1"}, headers=WRITE).status_code == 422
    assert client.put(enabled_path, json={"value": "true"}, headers=WRITE).status_code == 204
    assert row(app_settings.TIKTOK_ENABLED_KEY)["effective"] == "true"
    for bad in (
        "http://media.example.invalid",
        "https://media.example.invalid/path",
        "https://media.example.invalid?x=1",
        "https://media.example.invalid#frag",
        "https://user:pass@media.example.invalid",
    ):
        refused = client.put(origin_path, json={"value": bad}, headers=WRITE)
        assert refused.status_code == 422, bad
        assert refused.json()["error"]["code"] == "setting.invalid"
    assert (
        client.put(
            origin_path, json={"value": "https://media.example.invalid"}, headers=WRITE
        ).status_code
        == 204
    )
    assert row(app_settings.TIKTOK_MEDIA_ORIGIN_KEY)["effective"] == "https://media.example.invalid"
    for bad in ("29", "1441", "90.5", "banyak", "0"):
        refused = client.put(ttl_path, json={"value": bad}, headers=WRITE)
        assert refused.status_code == 422, bad
        assert refused.json()["error"]["code"] == "setting.invalid"
    assert client.put(ttl_path, json={"value": "30"}, headers=WRITE).status_code == 204
    assert row(app_settings.TIKTOK_MEDIA_TTL_KEY)["effective"] == "30"
    assert "30" in row(app_settings.TIKTOK_MEDIA_TTL_KEY)["hint"]
    assert client.put(ttl_path, json={"value": "1440"}, headers=WRITE).status_code == 204
    assert row(app_settings.TIKTOK_MEDIA_TTL_KEY)["effective"] == "1440"
    with engine.connect() as conn:
        stored = app_settings.stored(conn)
        assert stored[app_settings.TIKTOK_ENABLED_KEY] is True
        assert stored[app_settings.TIKTOK_MEDIA_ORIGIN_KEY] == "https://media.example.invalid"
        assert stored[app_settings.TIKTOK_MEDIA_TTL_KEY] == 1440
    for path, key in (
        (enabled_path, app_settings.TIKTOK_ENABLED_KEY),
        (origin_path, app_settings.TIKTOK_MEDIA_ORIGIN_KEY),
        (ttl_path, app_settings.TIKTOK_MEDIA_TTL_KEY),
    ):
        assert client.put(path, json={"value": None}, headers=WRITE).status_code == 204
        assert row(key)["stored"] is None
    restored = rows()
    assert restored[app_settings.TIKTOK_ENABLED_KEY]["effective"] == "false"
    assert restored[app_settings.TIKTOK_MEDIA_ORIGIN_KEY]["effective"] is None
    assert restored[app_settings.TIKTOK_MEDIA_TTL_KEY]["effective"] == "90"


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


# --- a missing destination holds the production early ---------------------------------------


def _held_reason(engine: Engine, instance: Any) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT state, state_reason_code FROM task_instance WHERE workflow_instance_id = :i"
                ),
                {"i": instance},
            )
        )


def _dispatch(engine: Engine) -> int:
    with engine.begin() as conn:
        return dispatch_ready(conn, CFG, now=at(1))


def _first_task(engine: Engine, instance: Any) -> Any:
    return task_ids(engine, instance)["t0"]


def _ready_production(engine: Engine, package: dict[str, Any] | None) -> Any:
    publish(engine, "pipeline", chain_definition(2, with_artifacts=False))
    instance = start_instance(engine, "pipeline")
    FakeWorker.register(engine, CFG)
    if package is not None:
        _intake(engine, instance, package)
    return instance


def test_a_missing_destination_is_recorded_and_the_work_still_runs(
    engine: Engine, client: TestClient
) -> None:
    """A publishing configuration problem is not a reason to stop drawing the video."""
    platforms = ["instagram", "tiktok"]  # none has a destination yet
    instance = _ready_production(engine, {"brand_id": "science", "target_platforms": platforms})
    assert _dispatch(engine) == 1
    first = _first_task(engine, instance)
    path = f"/v1/owner/tasks/{first}"
    task = client.get(path).json()["task"]
    assert task["state"] == "DISPATCHED" and "retry" not in task["actions"]
    with engine.connect() as conn:
        codes = [
            r.state_reason_code
            for r in conn.execute(text("SELECT state_reason_code FROM task_instance"))
        ]
        assert "destination.unresolved" not in codes
        payload = conn.execute(text("SELECT payload FROM notification")).scalar_one()
        assert payload["platform"] == "instagram" and payload["brand_id"] == "science"
        assert payload["video_id"] == "PH-X-001"
        (event,) = conn.execute(
            text(
                "SELECT reason_code, after FROM audit_event "
                "WHERE action = 'publication.destination_pending'"
            )
        ).all()
        assert (
            event.reason_code == "destination.unresolved" and event.after["platform"] == "instagram"
        )
    # One record per package and reason: a second pass writes nothing more.
    with engine.begin() as conn:
        dispatch_ready(conn, CFG, now=at(2))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM notification")).scalar_one() == 1
    # Publication still needs a ready destination, so nothing can go out because of this.
    with engine.connect() as conn:
        raises_code("destination.unresolved", destinations.resolve, conn, "instagram", "science")


def test_platforms_without_a_destination_are_skipped_when_one_is_ready(engine: Engine) -> None:
    platforms = ["youtube", "instagram", "tiktok"]
    instance = _ready_production(engine, {"brand_id": "science", "target_platforms": platforms})
    add(engine, "youtube-science")
    with engine.begin() as conn:
        destinations.change(conn, "youtube-science", actor=OWNER, enabled=True)
        credentials.store(conn, Vault(KEY), "destination:youtube-science", SECRET, actor=OWNER)
    assert _dispatch(engine) == 1
    with engine.connect() as conn:
        state = conn.execute(
            text("SELECT state FROM task_instance WHERE id = :t"),
            {"t": _first_task(engine, instance)},
        ).scalar_one()
    assert state != "HOLD"


def test_a_disabled_destination_is_recorded_and_the_work_still_runs(engine: Engine) -> None:
    instance = _ready_production(engine, {"brand_id": "science", "target_platforms": ["youtube"]})
    add(engine, "youtube-science")
    assert _dispatch(engine) == 1  # disabled, but the work runs
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM notification")).scalar_one() == 1
        state = conn.execute(
            text("SELECT state FROM task_instance WHERE id = :t"),
            {"t": _first_task(engine, instance)},
        ).scalar_one()
        assert state == "DISPATCHED"


@pytest.mark.parametrize(
    "package",
    [
        None,  # started by hand: nothing says where it goes
        {"brand_id": "science"},  # the owner chooses the platform at approval
        {"brand_id": "science", "target_platforms": []},
    ],
)
def test_a_production_that_names_no_platform_is_never_held_for_a_destination(
    engine: Engine, package: dict[str, Any] | None
) -> None:
    _ready_production(engine, package)
    assert _dispatch(engine) == 1


def test_a_package_without_a_brand_records_the_destination_gap(engine: Engine) -> None:
    instance = _ready_production(engine, {"target_platforms": ["youtube"]})
    assert _dispatch(engine) == 1
    assert "HOLD" not in {r.state for r in _held_reason(engine, instance)}
    with engine.connect() as conn:
        (event,) = conn.execute(
            text(
                "SELECT reason_code FROM audit_event "
                "WHERE action = 'publication.destination_pending'"
            )
        ).all()
        assert event.reason_code == "destination.brand_unknown"


# --- execution settings from the dashboard --------------------------------------------------


def test_stored_execution_values_overlay_the_environment_and_are_checked(engine: Engine) -> None:
    base = ExecutionSettings()
    with engine.begin() as conn:
        app_settings.put(conn, "exec.lease_seconds", "90", actor=OWNER)
        app_settings.put(conn, "exec.max_executions", "5", actor=OWNER)
        app_settings.put(conn, "exec.timeout.render", "7200", actor=OWNER)
        running = app_settings.execution(conn, base)
    assert (running.lease_seconds, running.max_executions) == (90, 5)
    assert running.timeouts_seconds["render"] == 7200
    assert running.timeouts_seconds["echo"] == base.timeouts_seconds["echo"]
    assert base.lease_seconds == 60  # the environment's own settings do not change
    with engine.begin() as conn:
        raises_code(
            "setting.invalid", app_settings.put, conn, "exec.max_executions", "0", actor=OWNER
        )
        raises_code(
            "setting.invalid", app_settings.put, conn, "exec.lease_seconds", "soon", actor=OWNER
        )
        raises_code(
            "setting.invalid", app_settings.put, conn, "exec.max_executions", "2.5", actor=OWNER
        )
        raises_code(
            "setting.invalid", app_settings.put, conn, "exec.timeout.render", "-1", actor=OWNER
        )
        raises_code(
            "setting.unknown", app_settings.put, conn, "exec.priority_levels", "1", actor=OWNER
        )
        app_settings.put(conn, "exec.lease_seconds", None, actor=OWNER)
        assert app_settings.execution(conn, base).lease_seconds == 60


def test_the_view_rereads_the_database_and_keeps_the_last_good_value(engine: Engine) -> None:
    view = app_settings.ExecutionView(ExecutionSettings(), ttl=0)
    assert view.get(engine).lease_seconds == 60
    with engine.begin() as conn:
        app_settings.put(conn, "exec.lease_seconds", "120", actor=OWNER)
    assert view.get(engine).lease_seconds == 120
    broken = create_engine("postgresql+psycopg://nobody:x@127.0.0.1:1/none")
    assert view.get(broken).lease_seconds == 120


def test_an_invalid_stored_set_is_ignored_not_fatal(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app_setting (key, value, updated_by) "
                "VALUES ('exec.max_executions', '0'::jsonb, 'x')"
            )
        )
        assert app_settings.execution(conn, ExecutionSettings()).max_executions == 3


# --- rekey, export, and the copies of a credential -----------------------------------------

OTHER = SecretStr(base64.urlsafe_b64encode(bytes([9]) * 32).decode())


def test_rekey_moves_every_credential_to_the_new_key_and_audits_names_only(engine: Engine) -> None:
    old, new = Vault(KEY), Vault(OTHER)
    with engine.begin() as conn:
        credentials.store(conn, old, "notify.webhook_url", "https://a.example", actor=OWNER)
        credentials.store(conn, old, "destination:youtube-science", SECRET, actor=OWNER)
        names = credentials.rekey(conn, old, new, actor=OWNER)
    assert sorted(names) == ["destination:youtube-science", "notify.webhook_url"]
    with engine.connect() as conn:
        assert credentials.read(conn, new, "destination:youtube-science") == SECRET
        with pytest.raises(VaultOpenError):
            credentials.read(conn, old, "destination:youtube-science")
        assert str(conn.execute(text("SELECT * FROM audit_event")).all()).count(SECRET) == 0
    (event,) = audit_rows(engine, "credential.rekeyed")
    assert event.after == {"key_id": new.key_id, "count": 2}


def test_rekey_changes_nothing_when_one_credential_does_not_open(engine: Engine) -> None:
    old, new = Vault(KEY), Vault(OTHER)
    with engine.begin() as conn:
        credentials.store(conn, old, "notify.webhook_url", "https://a.example", actor=OWNER)
        credentials.store(conn, new, "notify.telegram_bot_token", "x", actor=OWNER)  # another key
    with pytest.raises(VaultOpenError), engine.begin() as conn:
        credentials.rekey(conn, old, new, actor=OWNER)
    with engine.connect() as conn:
        assert credentials.read(conn, old, "notify.webhook_url") == "https://a.example"


def test_the_file_copy_and_the_outside_copy_go_stale_when_the_value_changes(engine: Engine) -> None:
    vault = Vault(KEY)
    name = "backup.restic_password"
    with engine.begin() as conn:
        credentials.store(conn, vault, name, "first", actor=OWNER)
        assert credentials.copies(conn)[name] == credentials.Copies("never", "never")
    with engine.begin() as conn:
        assert credentials.export(conn, vault, name, actor=OWNER) == "first"
        credentials.confirm(conn, name, actor=OWNER)
    with engine.connect() as conn:
        assert credentials.copies(conn)[name] == credentials.Copies("current", "current")
    with engine.begin() as conn:
        credentials.store(conn, vault, name, "second", actor=OWNER)
    with engine.connect() as conn:
        assert credentials.copies(conn)[name] == credentials.Copies("stale", "stale")
    assert len(audit_rows(engine, "credential.exported")) == 1
    assert len(audit_rows(engine, "credential.confirmed")) == 1
    with engine.begin() as conn:
        raises_code("credential.not_found", credentials.export, conn, vault, "nope", actor=OWNER)
        raises_code("credential.not_found", credentials.confirm, conn, "nope", actor=OWNER)


def test_the_command_writes_the_file_and_rekeys(
    fresh_database_url: str, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", fresh_database_url)
    monkeypatch.setenv("VE_CREDENTIAL_KEY", KEY.get_secret_value())
    with engine.begin() as conn:
        credentials.store(conn, Vault(KEY), "backup.restic_password", "pw-1", actor=OWNER)
    target = tmp_path / "restic-password"
    assert credential_tool.main(["export", "backup.restic_password", "--file", str(target)]) == 0
    assert target.read_text() == "pw-1\n" and oct(target.stat().st_mode & 0o777) == "0o400"
    assert credential_tool.main(["export", "nope", "--file", str(tmp_path / "x")]) == 2
    new_key = tmp_path / "new.key"
    new_key.write_text(OTHER.get_secret_value() + "\n")
    assert credential_tool.main(["rekey", "--new-key-file", str(new_key)]) == 0
    with engine.connect() as conn:
        assert credentials.read(conn, Vault(OTHER), "backup.restic_password") == "pw-1"
    monkeypatch.delenv("VE_CREDENTIAL_KEY")
    assert credential_tool.main(["export", "backup.restic_password", "--file", str(target)]) == 2


def test_the_dashboard_shows_the_copies_of_the_restic_password(client: TestClient) -> None:
    client.put("/v1/owner/credentials/backup.restic_password", json={"value": "pw"}, headers=WRITE)
    state = {s["name"]: s for s in client.get("/v1/owner/credentials").json()}
    restic = state["backup.restic_password"]
    assert (restic["file_copy"], restic["outside_copy"]) == ("never", "never")
    assert state["notify.webhook_url"]["file_copy"] is None
    assert (
        client.post(
            "/v1/owner/credentials/backup.restic_password/confirm", headers=WRITE
        ).status_code
        == 204
    )
    state = {s["name"]: s for s in client.get("/v1/owner/credentials").json()}
    assert state["backup.restic_password"]["outside_copy"] == "current"
    assert (
        client.post("/v1/owner/credentials/notify.webhook_url/confirm", headers=WRITE).status_code
        == 404
    )
    assert "pw" not in client.get("/v1/owner/credentials").text.replace("restic_password", "")


def test_execution_values_are_edited_through_the_owner_api(client: TestClient) -> None:
    rows = {r["key"]: r for r in client.get("/v1/owner/managed-settings").json()}
    assert (
        rows["exec.lease_seconds"]["group"] == "Eksekusi"
        and rows["exec.lease_seconds"]["environment"] == "60.0"
    )
    assert rows["exec.timeout.render"]["group"] == "Batas waktu"
    done = client.put(
        "/v1/owner/managed-settings/exec.lease_seconds", json={"value": "90"}, headers=WRITE
    )
    assert done.status_code == 204
    assert client.get("/v1/owner/settings").json()["lease_seconds"] == 90
    refused = client.put(
        "/v1/owner/managed-settings/exec.max_executions", json={"value": "0"}, headers=WRITE
    )
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "setting.invalid"


def test_the_production_options_are_the_values_the_settings_accept(client: TestClient) -> None:
    options = client.get("/v1/owner/production-options").json()
    engines = {e["engine"]: e for e in options["voice_engines"]}
    assert list(engines) == ["libra"]
    assert engines["libra"]["model"] == "Libra-TTS" and "nina" in engines["libra"]["voices"]
    assert engines["libra"]["uses_nfe"] is False
    assert options["renderers"] == ["hyperframes", "remotion", "auto"]
    assert options["image_strategies"] == ["ai_first", "stock_first"]
    # Only a platform with an uploader is offered; the rest stay in the database vocabulary.
    assert options["publishing_platforms"] == list(UPLOAD_PLATFORMS)
    assert options["languages"] == list(LIBRA_LANGUAGES)
    assert (options["nfe_min"], options["nfe_max"]) == (8, 64)  # legacy schema fields
    refused = client.put(
        "/v1/owner/managed-settings/studio.tts.engine", json={"value": "espeak"}, headers=WRITE
    )
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "setting.invalid"
