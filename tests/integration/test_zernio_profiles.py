"""Z3.1 integration tests: profiles, checks, explicit creation, binding, owner routes.

Uses a fake HTTPX transport behind the real Z3 adapter and an isolated PostgreSQL database.
Zero real Zernio/TikTok requests are possible: any unexpected route raises AssertionError.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text
from test_owner_api import _settings

from ve_api import auth_state
from ve_api.zernio_profiles import router as zernio_profiles_router
from ve_orchestrator import credentials
from ve_orchestrator import zernio_profiles as profiles
from ve_orchestrator.vault import Vault
from ve_orchestrator.zernio import (
    Account,
    PrivacyOption,
    PublishingLimits,
    ZernioAdapterError,
)
from ve_persistence.audit import Actor
from ve_persistence.schema import owner_session
from ve_shared.service import create_service_app

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "zernio"
OWNER = Actor("user", "owner-sub")
KEY_RAW = base64.urlsafe_b64encode(bytes([7]) * 32).decode()
VAULT = Vault(SecretStr(KEY_RAW))
SECRET = "sk_test_canary-z31-secret"
ORIGIN = "https://video.example"
SESSION, CSRF = "z31-session", "z31-csrf"
WRITE = {"Origin": ORIGIN, "X-CSRF-Token": CSRF}


def load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


PROFILE = {"id": "prof_example_01", "name": "Example Brand", "timezone": "Asia/Jakarta"}
ACCOUNT = copy.deepcopy(load("accounts-list-page1.json")["data"][0])
ACCOUNT_TWO = copy.deepcopy(load("accounts-list-page2.json")["data"][0])
LIMITS = load("publishing-limits.json")


def _error(status: int, code: str = "provider_error") -> httpx.Response:
    return httpx.Response(
        status,
        json={
            "error": {
                "type": "api_error" if status >= 500 else "invalid_request_error",
                "code": code,
                "message": "placeholder",
                "retryable": status >= 500,
                "requestId": "req_test",
            }
        },
    )


class FakeTransport(httpx.BaseTransport):
    def __init__(self) -> None:
        self.profiles: list[dict[str, Any]] = [copy.deepcopy(PROFILE)]
        self.account_pages: list[list[dict[str, Any]]] = [[copy.deepcopy(ACCOUNT)]]
        self.limits: dict[str, dict[str, Any]] = {
            "acc_tiktok_example": copy.deepcopy(LIMITS),
            "acc_tiktok_example_two": copy.deepcopy(LIMITS),
        }
        self.profiles_status: int | None = None
        self.accounts_status: int | None = None
        self.limits_status: int | None = None
        self.pagination_error = False
        self.post_errors: list[int] = []
        self.created: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []
        self.verified_visible = True

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        path = request.url.path
        method = request.method
        if path == "/v2/profiles" and method == "GET":
            if self.profiles_status is not None:
                return _error(self.profiles_status)
            if self.pagination_error:
                return httpx.Response(
                    200,
                    json={
                        "data": self.profiles,
                        "pagination": {"hasMore": True, "nextCursor": "same"},
                    },
                )
            return httpx.Response(
                200,
                json={"data": self.profiles, "pagination": {"hasMore": False, "nextCursor": None}},
            )
        if path == "/v2/profiles" and method == "POST":
            if self.post_errors:
                status = self.post_errors.pop(0)
                if status:
                    return _error(status)
            body = json.loads(request.content)
            created = {
                "id": f"prof_created_{len(self.created) + 1}",
                "name": body["name"],
                "timezone": "Asia/Jakarta",
            }
            self.created.append(created)
            if self.verified_visible:
                self.profiles.append(copy.deepcopy(created))
            return httpx.Response(201, json=created)
        if path == "/v2/accounts" and method == "GET":
            if self.accounts_status is not None:
                return _error(self.accounts_status)
            if self.pagination_error:
                return httpx.Response(
                    200,
                    json={
                        "data": self.account_pages[0],
                        "pagination": {"hasMore": True, "nextCursor": "same"},
                    },
                )
            cursor = request.url.params.get("cursor")
            index = 0
            if cursor is not None:
                index = int(cursor.removeprefix("cursor-page-"))
            page = self.account_pages[index]
            more = index + 1 < len(self.account_pages)
            return httpx.Response(
                200,
                json={
                    "data": page,
                    "pagination": {
                        "hasMore": more,
                        "nextCursor": f"cursor-page-{index + 1}" if more else None,
                    },
                },
            )
        if path.startswith("/v2/accounts/") and path.endswith("/publishing-limits"):
            account_id = path.split("/")[3]
            if self.limits_status is not None:
                return _error(self.limits_status)
            return httpx.Response(200, json=self.limits.get(account_id, copy.deepcopy(LIMITS)))
        raise AssertionError(f"unexpected provider call: {method} {request.url}")

    def post_count(self) -> int:
        return sum(1 for request in self.requests if request.method == "POST")


def _store_key(engine: Engine) -> None:
    with engine.begin() as conn:
        credentials.store_zernio_key(conn, VAULT, SECRET, actor=OWNER)


def _destination(
    engine: Engine, destination_id: str = "tt", platform: str = "tiktok", brand: str = "science"
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publishing_destination (id, platform, brand_id, label) "
                "VALUES (:id, :platform, :brand, :id)"
            ),
            {"id": destination_id, "platform": platform, "brand": brand},
        )


def _binding(engine: Engine, destination_id: str = "tt") -> tuple[str, str, str, str] | None:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT brand_id, profile_id, account_id, connection_id "
                "FROM zernio_binding WHERE destination_id = :d"
            ),
            {"d": destination_id},
        ).one_or_none()
    return (
        None if row is None else (row.brand_id, row.profile_id, row.account_id, row.connection_id)
    )


def test_check_ready_makes_zero_post_calls_and_never_creates_connection(
    engine: Engine,
) -> None:
    _store_key(engine)
    fake = FakeTransport()
    result = profiles.check_profiles(engine, VAULT, transport=fake)
    assert result["key_configured"] is True
    assert result["connection_valid"] is True
    assert result["send_ready"] is True
    assert result["selection_required"] is False
    assert result["problems"] == []
    assert result["profiles"][0]["id"] == "prof_example_01"
    assert result["accounts"][0]["id"] == "acc_tiktok_example"
    assert result["accounts"][0]["send_ready"] is True
    assert result["connection_cost"]["verified"] is False
    assert result["connection_cost"]["requires_owner_verification"] is True
    assert fake.post_count() == 0
    assert {request.method for request in fake.requests} == {"GET"}
    assert not any("connections" in request.url.path for request in fake.requests)


def test_two_create_clicks_use_one_persisted_idempotency_key_and_one_profile(
    engine: Engine,
) -> None:
    _store_key(engine)
    fake = FakeTransport()
    fake.profiles = []
    first = profiles.create_profile(engine, VAULT, name="Owner Choice", transport=fake, actor=OWNER)
    second = profiles.create_profile(
        engine, VAULT, name="Owner Choice", transport=fake, actor=OWNER
    )
    assert first["created"] is True and first["reused"] is False
    assert second["created"] is False and second["reused"] is True
    assert first["idempotency_key"] == second["idempotency_key"]
    assert first["profile"]["id"] == second["profile"]["id"]
    assert fake.post_count() == 1
    assert len(fake.created) == 1
    post_requests = [r for r in fake.requests if r.method == "POST"]
    assert post_requests[0].headers["idempotency-key"] == first["idempotency_key"]
    with engine.connect() as conn:
        state = conn.execute(
            text("SELECT value, updated_by FROM app_setting WHERE key = 'zernio.profile_create'")
        ).one()
    assert state.value["key"] == first["idempotency_key"]
    assert state.value["status"] == "completed"
    assert state.value["profile_id"] == first["profile"]["id"]
    assert state.updated_by == "owner-sub"


def test_create_retry_after_lost_response_reuses_same_stored_key(engine: Engine) -> None:
    _store_key(engine)
    fake = FakeTransport()
    fake.profiles = []
    fake.post_errors = [503]
    with pytest.raises(profiles.ZernioProfilesError) as failed:
        profiles.create_profile(engine, VAULT, name="Retry Profile", transport=fake)
    assert failed.value.http_status == 503
    with engine.connect() as conn:
        pending = conn.execute(
            text("SELECT value FROM app_setting WHERE key = 'zernio.profile_create'")
        ).scalar_one()
    assert pending["status"] == "pending"
    assert pending["profile_id"] is None
    stored_key = pending["key"]
    retried = profiles.create_profile(engine, VAULT, name="Retry Profile", transport=fake)
    assert retried["created"] is True
    assert retried["idempotency_key"] == stored_key
    posts = [request for request in fake.requests if request.method == "POST"]
    assert len(posts) == 2
    assert {request.headers["idempotency-key"] for request in posts} == {stored_key}
    assert len(fake.created) == 1


def test_create_reconciles_pending_verified_id_before_another_post(engine: Engine) -> None:
    _store_key(engine)
    fake = FakeTransport()
    fake.profiles = []
    fake.verified_visible = False
    with pytest.raises(Exception) as unverified:
        profiles.create_profile(engine, VAULT, name="Reconcile Me", transport=fake)
    assert getattr(unverified.value, "code", None) == "zernio.profile_unverified"
    assert fake.post_count() == 1
    with engine.connect() as conn:
        pending = conn.execute(
            text("SELECT value FROM app_setting WHERE key = 'zernio.profile_create'")
        ).scalar_one()
    assert pending["status"] == "pending"
    assert pending["profile_id"] == "prof_created_1"
    # The profile becomes visible before the next explicit owner click.
    fake.profiles.append(copy.deepcopy(fake.created[0]))
    reconciled = profiles.create_profile(
        engine, VAULT, name="Reconcile Me", transport=fake, actor=OWNER
    )
    assert reconciled["created"] is False and reconciled["reused"] is True
    assert reconciled["profile"]["id"] == pending["profile_id"]
    assert fake.post_count() == 1
    with engine.connect() as conn:
        state = conn.execute(
            text("SELECT value FROM app_setting WHERE key = 'zernio.profile_create'")
        ).scalar_one()
    assert state["status"] == "completed"


@pytest.mark.parametrize(
    ("scenario", "expected_status", "expected_code"),
    [
        ("unauthorized_profiles", 403, "zernio.unauthorized"),
        ("forbidden_accounts", 403, "zernio.forbidden"),
        ("payment_profiles", 402, "zernio.payment_required"),
        ("pagination", 422, "zernio.invalid_response"),
        ("workspace_changed", 422, "zernio.profile_not_found"),
        ("duplicate_account", 422, "zernio.account_not_found"),
    ],
)
def test_failed_check_or_binding_never_changes_existing_binding(
    engine: Engine,
    scenario: str,
    expected_status: int,
    expected_code: str,
) -> None:
    _store_key(engine)
    _destination(engine)
    fake = FakeTransport()
    saved = profiles.save_binding(
        engine,
        VAULT,
        "tt",
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=fake,
        actor=OWNER,
    )
    assert saved["binding_changed"] is True
    assert _binding(engine) == ("science", "prof_example_01", "acc_tiktok_example", None)
    # Binding an account never turns a destination back on that the owner left off.
    with engine.connect() as conn:
        assert not conn.execute(
            text("SELECT enabled FROM publishing_destination WHERE id = 'tt'")
        ).scalar_one()

    fake.profiles = [copy.deepcopy(PROFILE)]
    fake.account_pages = [[copy.deepcopy(ACCOUNT)]]
    fake.profiles_status = None
    fake.accounts_status = None
    fake.pagination_error = False
    if scenario == "unauthorized_profiles":
        fake.profiles_status = 401
    elif scenario == "forbidden_accounts":
        fake.accounts_status = 403
    elif scenario == "payment_profiles":
        fake.profiles_status = 402
    elif scenario == "pagination":
        fake.pagination_error = True
    elif scenario == "workspace_changed":
        fake.profiles = [{"id": "prof_other", "name": "Other", "timezone": "UTC"}]
        fake.account_pages = [[{**copy.deepcopy(ACCOUNT), "profileId": "prof_other"}]]
    elif scenario == "duplicate_account":
        fake.account_pages = [[copy.deepcopy(ACCOUNT), copy.deepcopy(ACCOUNT)]]

    with pytest.raises(profiles.ZernioProfilesError) as caught:
        profiles.save_binding(
            engine,
            VAULT,
            "tt",
            profile_id="prof_example_01",
            account_id="acc_tiktok_example",
            transport=fake,
        )
    assert caught.value.http_status == expected_status
    assert caught.value.code == expected_code
    assert _binding(engine) == ("science", "prof_example_01", "acc_tiktok_example", None)
    assert fake.post_count() == 0


def test_ambiguity_waits_for_owner_and_permission_errors_are_not_empty_lists(
    engine: Engine,
) -> None:
    _store_key(engine)
    fake = FakeTransport()
    fake.account_pages = [[copy.deepcopy(ACCOUNT)], [copy.deepcopy(ACCOUNT_TWO)]]
    result = profiles.check_profiles(engine, VAULT, transport=fake)
    assert result["selection_required"] is True
    assert result["connection_valid"] is False
    assert len(result["selection"]["accounts"]) == 2
    assert result["selection"]["action"]
    assert fake.post_count() == 0
    # Pagination was followed to the end (both pages fetched).
    account_requests = [r for r in fake.requests if r.url.path == "/v2/accounts"]
    assert len(account_requests) == 2

    fake.accounts_status = 401
    with pytest.raises(profiles.ZernioProfilesError) as denied:
        profiles.check_profiles(engine, VAULT, transport=fake)
    assert denied.value.code == "zernio.unauthorized"
    assert denied.value.http_status == 403

    fake.accounts_status = 403
    with pytest.raises(profiles.ZernioProfilesError) as forbidden:
        profiles.check_profiles(engine, VAULT, transport=fake)
    assert forbidden.value.code == "zernio.forbidden"
    assert forbidden.value.http_status == 403
    assert forbidden.value.code != denied.value.code

    fake.accounts_status = 402
    with pytest.raises(profiles.ZernioProfilesError) as payment:
        profiles.check_profiles(engine, VAULT, transport=fake)
    assert payment.value.code == "zernio.payment_required"
    assert payment.value.http_status == 402
    assert payment.value.details["retry"] is False


def test_connection_valid_is_separate_from_send_ready_and_limits_402(engine: Engine) -> None:
    _store_key(engine)
    fake = FakeTransport()
    fake.limits["acc_tiktok_example"]["canPostMore"] = False
    limited = profiles.check_profiles(engine, VAULT, transport=fake)
    assert limited["connection_valid"] is True
    assert limited["send_ready"] is False
    assert "zernio.posting_limit_reached" in limited["problems"]

    fake.limits_status = 402
    payment = profiles.check_profiles(engine, VAULT, transport=fake)
    assert payment["connection_valid"] is True
    assert payment["send_ready"] is False
    assert "zernio.payment_required" in payment["problems"]
    assert payment["connection_cost"]["payment_required"] is True
    assert fake.post_count() == 0


def test_duplicate_profile_names_never_change_binding_automatically(engine: Engine) -> None:
    _store_key(engine)
    _destination(engine)
    fake = FakeTransport()
    profiles.save_binding(
        engine,
        VAULT,
        "tt",
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=fake,
    )
    duplicate = {
        "id": "prof_duplicate",
        "name": "Example Brand",
        "timezone": "Asia/Jakarta",
    }
    second_account = {
        **copy.deepcopy(ACCOUNT_TWO),
        "id": "acc_duplicate",
        "profileId": "prof_duplicate",
    }
    fake.profiles = [copy.deepcopy(PROFILE), duplicate]
    fake.account_pages = [[copy.deepcopy(ACCOUNT), second_account]]
    checked = profiles.check_profiles(engine, VAULT, transport=fake, destination_id="tt")
    assert [p["name"] for p in checked["profiles"]] == ["Example Brand", "Example Brand"]
    assert checked["binding"]["profile_id"] == "prof_example_01"
    assert checked["binding"]["account_id"] == "acc_tiktok_example"
    assert checked["selection_required"] is False
    assert _binding(engine) == ("science", "prof_example_01", "acc_tiktok_example", None)
    with pytest.raises(profiles.ZernioProfilesError) as mismatch:
        profiles.save_binding(
            engine,
            VAULT,
            "tt",
            profile_id="prof_duplicate",
            account_id="acc_tiktok_example",
            transport=fake,
        )
    assert mismatch.value.code == "zernio.account_profile_mismatch"
    assert _binding(engine) == ("science", "prof_example_01", "acc_tiktok_example", None)
    assert fake.post_count() == 0


def test_owner_router_enforces_role_csrf_and_supports_profile_and_binding_flow(
    fresh_database_url: str,
    engine: Engine,
) -> None:
    _store_key(engine)
    _destination(engine)
    fake = FakeTransport()
    fake.profiles = []
    settings = _settings(fresh_database_url).model_copy(
        update={"credential_key": SecretStr(KEY_RAW)}
    )
    auth_state.ensure_configured_owner(engine, settings)
    with engine.begin() as conn:
        conn.execute(
            owner_session.insert().values(
                token_sha256=hashlib.sha256(SESSION.encode()).hexdigest(),
                csrf_sha256=hashlib.sha256(CSRF.encode()).hexdigest(),
                subject="owner-sub",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
    app = create_service_app(
        service="test", version="test", checks=[], dependency_timeout_seconds=1
    )
    app.include_router(zernio_profiles_router)
    app.state.settings = settings
    app.state.engine = engine
    app.state.vault = VAULT
    app.state.zernio_transport = fake
    with TestClient(app, base_url=ORIGIN) as api:
        assert api.get("/v1/owner/zernio/status").status_code == 401
        api.cookies.set("ve_owner_session", SESSION, domain="video.example", path="/")
        api.cookies.set("ve_owner_csrf", CSRF, domain="video.example", path="/")

        # Local status: owner only, no provider request, no secret leak, sending stays off.
        status = api.get("/v1/owner/zernio/status")
        assert status.status_code == 200, status.text
        assert SECRET not in status.text
        assert status.json()["key"]["configured"] is True
        assert status.json()["native_enabled"] is False
        assert fake.requests == []

        # Read-only check works as GET with fresh install (empty profiles initially).
        check = api.get("/v1/owner/zernio/profiles/check")
        assert check.status_code == 200, check.text
        assert check.json()["key_configured"] is True
        assert fake.post_count() == 0

        # Missing CSRF is rejected before any provider POST.
        denied = api.post("/v1/owner/zernio/profiles", json={"name": "Owner Choice"})
        assert denied.status_code in (401, 403)
        assert fake.post_count() == 0
        bad_csrf = api.post(
            "/v1/owner/zernio/profiles",
            json={"name": "Owner Choice"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": "wrong"},
        )
        assert bad_csrf.status_code == 401
        assert fake.post_count() == 0

        # Two authorized clicks: one profile creation POST, same persisted key.
        first = api.post("/v1/owner/zernio/profiles", json={"name": "Owner Choice"}, headers=WRITE)
        second = api.post("/v1/owner/zernio/profiles", json={"name": "Owner Choice"}, headers=WRITE)
        assert first.status_code == 201, first.text
        assert second.status_code == 201, second.text
        assert first.json()["created"] is True and second.json()["created"] is False
        assert first.json()["idempotency_key"] == second.json()["idempotency_key"]
        assert fake.post_count() == 1

        # Check now sees the created profile; binding requires verified profile/account ownership.
        fake.profiles.append(copy.deepcopy(PROFILE))
        fake.account_pages = [[copy.deepcopy(ACCOUNT)]]
        invalid = api.post(
            "/v1/owner/zernio/destinations/tt/binding",
            json={"profile_id": "prof_missing", "account_id": "acc_tiktok_example"},
            headers=WRITE,
        )
        assert invalid.status_code == 422, invalid.text
        assert invalid.json()["error"]["code"] == "zernio.profile_not_found"
        assert _binding(engine) is None

        saved = api.post(
            "/v1/owner/zernio/destinations/tt/binding",
            json={"profile_id": "prof_example_01", "account_id": "acc_tiktok_example"},
            headers=WRITE,
        )
        assert saved.status_code == 200, saved.text
        assert _binding(engine) == ("science", "prof_example_01", "acc_tiktok_example", None)
        with engine.connect() as conn:
            enabled = conn.execute(
                text("SELECT count(*) FROM app_setting WHERE key = 'publish.tiktok.zernio.enabled'")
            ).scalar_one()
        assert enabled == 0

        # Provider permission/payment errors are structured errors, never empty lists.
        fake.profiles_status = 401
        unauthorized = api.get("/v1/owner/zernio/profiles/check")
        assert unauthorized.status_code == 403
        assert unauthorized.json()["error"]["code"] == "zernio.unauthorized"
        assert "profiles" not in unauthorized.json()
        fake.profiles_status = 402
        payment = api.get("/v1/owner/zernio/profiles/check")
        assert payment.status_code == 402
        assert payment.json()["error"]["code"] == "zernio.payment_required"
        assert payment.json()["error"]["details"]["retry"] is False
        fake.profiles_status = None

        # Viewer may read nothing through these owner routes and may never write.
        with engine.begin() as conn:
            conn.execute(text("UPDATE app_user SET role = 'viewer' WHERE subject = 'owner-sub'"))
        assert api.get("/v1/owner/zernio/status").status_code == 403
        viewer_write = api.post(
            "/v1/owner/zernio/profiles", json={"name": "Blocked"}, headers=WRITE
        )
        assert viewer_write.status_code == 403
        assert fake.post_count() == 1

    # Binding is TikTok-only.
    _destination(engine, "yt", "youtube", "science")
    with pytest.raises(Exception) as wrong:
        profiles.save_binding(
            engine,
            VAULT,
            "yt",
            profile_id="prof_example_01",
            account_id="acc_tiktok_example",
            transport=fake,
        )
    assert getattr(wrong.value, "code", None) == "zernio.destination_not_tiktok"


def test_adapter_errors_map_permission_payment_and_transient_separately() -> None:
    with pytest.raises(profiles.ZernioProfilesError) as caught:
        profiles._raise_adapter(
            ZernioAdapterError("zernio.payment_required", status=402), action="check"
        )
    assert (caught.value.http_status, caught.value.code) == (402, "zernio.payment_required")
    assert caught.value.details["retry"] is False
    with pytest.raises(profiles.ZernioProfilesError) as unauthorized:
        profiles._raise_adapter(
            ZernioAdapterError("zernio.unauthorized", status=401), action="check"
        )
    assert (unauthorized.value.http_status, unauthorized.value.code) == (403, "zernio.unauthorized")
    with pytest.raises(profiles.ZernioProfilesError) as forbidden:
        profiles._raise_adapter(ZernioAdapterError("zernio.forbidden", status=403), action="check")
    assert (forbidden.value.http_status, forbidden.value.code) == (403, "zernio.forbidden")
    assert forbidden.value.code != unauthorized.value.code
    for code, status in (
        ("zernio.rate_limited", 429),
        ("zernio.timeout", 503),
        ("zernio.unavailable", 503),
        ("zernio.network_error", 503),
    ):
        with pytest.raises(profiles.ZernioProfilesError) as transient:
            profiles._raise_adapter(ZernioAdapterError(code), action="check")
        assert (transient.value.http_status, transient.value.code) == (status, code)


def test_connection_valid_is_separate_from_send_ready_unit() -> None:
    account = Account(
        id="acc",
        platform="tiktok",
        profile_id="prof",
        username="user",
        display_name="User",
        status="connected",
    )
    ready_limits = PublishingLimits(
        platform="tiktok",
        can_post_more=True,
        privacy_levels=(PrivacyOption("PUBLIC_TO_EVERYONE", "Public"),),
    )
    ready = profiles._limit_state(account, ready_limits, None)
    assert (ready.connection_valid, ready.send_ready) == (True, True)
    limited = profiles._limit_state(
        account,
        PublishingLimits(
            platform="tiktok", can_post_more=False, privacy_levels=ready_limits.privacy_levels
        ),
        None,
    )
    assert limited.connection_valid is True and limited.send_ready is False
    assert "zernio.posting_limit_reached" in limited.problems
    no_public = profiles._limit_state(
        account,
        PublishingLimits(
            platform="tiktok",
            can_post_more=True,
            privacy_levels=(PrivacyOption("SELF_ONLY", "Private"),),
        ),
        None,
    )
    assert (no_public.connection_valid, no_public.send_ready) == (True, False)
    assert "zernio.public_mode_unavailable" in no_public.problems
    payment = profiles._limit_state(account, None, "zernio.payment_required")
    assert payment.connection_valid is True and payment.send_ready is False
    assert payment.problems == ("zernio.payment_required",)
    inactive = profiles._limit_state(
        Account(
            id="acc",
            platform="tiktok",
            profile_id="prof",
            username="user",
            display_name="User",
            status="connected",
            is_active=False,
        ),
        ready_limits,
        None,
    )
    assert (inactive.connection_valid, inactive.send_ready) == (True, False)
    assert "zernio.account_inactive" in inactive.problems
    disconnected = profiles._limit_state(
        Account(
            id="acc",
            platform="tiktok",
            profile_id="prof",
            username="user",
            display_name="User",
            status="disconnected",
            needs_reconnection=True,
        ),
        ready_limits,
        None,
    )
    assert (disconnected.connection_valid, disconnected.send_ready) == (False, False)
    assert "zernio.account_disconnected" in disconnected.problems
    cost = profiles._connection_cost(False)
    assert cost["verified"] is False and cost["requires_owner_verification"] is True
    assert "dashboard" in cost["action"].lower()


def test_global_publishing_switch_blocks_zernio_profile_calls_before_provider(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _store_key(engine)
    _destination(engine)
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "false")
    fake = FakeTransport()
    calls = (
        lambda: profiles.check_profiles(engine, VAULT, transport=fake),
        lambda: profiles.check_profiles(engine, VAULT, destination_id="tt", transport=fake),
        lambda: profiles.create_profile(engine, VAULT, transport=fake, actor=OWNER),
        lambda: profiles.save_binding(
            engine,
            VAULT,
            "tt",
            profile_id="prof_example_01",
            account_id="acc_tiktok_example",
            transport=fake,
            actor=OWNER,
        ),
    )
    for call in calls:
        with pytest.raises(profiles.ZernioProfilesError) as caught:
            call()
        assert caught.value.code == "publication.disabled"
        assert caught.value.http_status == 409
    assert fake.requests == []
    assert _binding(engine) is None
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM app_setting WHERE key LIKE 'zernio.%'")
            ).scalar_one()
            == 0
        )
    local = profiles.status(engine, VAULT, destination_id="tt")
    assert local["bindings"] == []


def test_binding_moves_from_disabled_destination_but_not_from_enabled_one(engine: Engine) -> None:
    _store_key(engine)
    _destination(engine, "old")
    _destination(engine, "new", brand="all")
    fake = FakeTransport()
    kwargs: dict[str, Any] = {
        "profile_id": "prof_example_01",
        "account_id": "acc_tiktok_example",
        "transport": fake,
    }
    profiles.save_binding(engine, VAULT, "old", **kwargs)
    profiles.save_binding(engine, VAULT, "new", **kwargs)
    assert _binding(engine, "old") is None
    assert _binding(engine, "new") == ("all", "prof_example_01", "acc_tiktok_example", None)
    with engine.begin() as conn:
        conn.execute(text("UPDATE publishing_destination SET enabled = true WHERE id = 'new'"))
    with pytest.raises(Exception) as blocked:
        profiles.save_binding(engine, VAULT, "old", **kwargs)
    assert getattr(blocked.value, "code", None) == "zernio.binding_already_used"
    assert _binding(engine, "old") is None
