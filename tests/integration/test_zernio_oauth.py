"""Z3.2 integration tests: Zernio TikTok OAuth via real SDK and fake transport.

No test can reach Zernio or TikTok: every HTTP call goes through FakeTransport, which rejects
unexpected routes. PostgreSQL is the isolated test database from the shared fixtures.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text
from test_owner_api import _settings

from ve_api import auth_state
from ve_api.zernio_oauth import router as zernio_oauth_router
from ve_orchestrator import credentials
from ve_orchestrator import zernio_oauth as oauth
from ve_orchestrator.vault import Vault
from ve_persistence.audit import Actor
from ve_persistence.schema import owner_session
from ve_shared.service import create_service_app

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "zernio"
OWNER = Actor("user", "owner-sub")
KEY_RAW = base64.urlsafe_b64encode(bytes([7]) * 32).decode()
VAULT = Vault(SecretStr(KEY_RAW))
SECRET = "sk_test_canary_z32_api_key_never_leak"
ORIGIN = "https://video.example"
SESSION_A, CSRF_A = "z32-session-a", "z32-csrf-a"
SESSION_B, CSRF_B = "z32-session-b", "z32-csrf-b"
SESSION_V, CSRF_V = "z32-session-v", "z32-csrf-v"
WRITE = {"Origin": ORIGIN, "X-CSRF-Token": CSRF_A}
CANARY_QUERY_CODE = "CANARY_OAUTH_CODE_MUST_NOT_LEAK"
CANARY_PROVIDER_MSG = "CANARY_PROVIDER_MESSAGE_MUST_NOT_LEAK"
CANARY_PROVIDER_CODE = "canary_provider_code"


def load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


PROFILE = load("profiles-list.json")["data"][0]
ACCOUNT = load("accounts-list-page1.json")["data"][0]
LIMITS = load("publishing-limits.json")
AUTH_URL_CANARY = (
    "https://auth.zernio.invalid/connect/CANARY_AUTH_URL"
    "?code=CANARY_PROVIDER_CODE&state=CANARY_PROVIDER_STATE"
)
AWAITING = {
    **load("connection-awaiting.json"),
    "authUrl": AUTH_URL_CANARY,
}
CONNECTED = load("connection-connected.json")


def _error(status: int) -> httpx.Response:
    return httpx.Response(
        status,
        json={
            "error": {
                "type": "api_error" if status >= 500 else "invalid_request_error",
                "code": CANARY_PROVIDER_CODE,
                "message": CANARY_PROVIDER_MSG,
                "retryable": status in (429, 503),
                "requestId": "req_canary",
            }
        },
    )


def _outcome(value: Any, status: int) -> httpx.Response:
    if value == "timeout":
        raise httpx.ReadTimeout(AUTH_URL_CANARY)
    if isinstance(value, int):
        return _error(value)
    return httpx.Response(status, json=value)


class FakeTransport(httpx.BaseTransport):
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.profiles = [copy.deepcopy(PROFILE)]
        self.accounts = [copy.deepcopy(ACCOUNT)]
        self.limits = copy.deepcopy(LIMITS)
        self.profile_outcomes: list[Any] = []
        self.create_outcomes: list[Any] = [copy.deepcopy(AWAITING)]
        self.get_outcomes: list[Any] = [copy.deepcopy(CONNECTED)]
        self.accounts_outcomes: list[Any] = []
        self.limits_outcomes: list[Any] = []

    @staticmethod
    def _next(outcomes: list[Any], default: Any) -> Any:
        if not outcomes:
            return default
        if len(outcomes) == 1:
            return outcomes[0]
        return outcomes.pop(0)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        method, path = request.method, request.url.path
        if method == "GET" and path == "/v2/profiles":
            return (
                _outcome(
                    self._next(self.profile_outcomes, None),
                    200,
                )
                if self.profile_outcomes
                else httpx.Response(
                    200,
                    json={
                        "data": self.profiles,
                        "pagination": {"hasMore": False, "nextCursor": None},
                    },
                )
            )
        if method == "POST" and path == "/v2/connections":
            return _outcome(self._next(self.create_outcomes, AWAITING), 201)
        if method == "GET" and path.startswith("/v2/connections/"):
            if path.endswith("/complete"):
                raise AssertionError("complete_connection must not be called")
            return _outcome(self._next(self.get_outcomes, CONNECTED), 200)
        if method == "GET" and path == "/v2/accounts":
            if self.accounts_outcomes:
                outcome = self._next(self.accounts_outcomes, None)
                if outcome is not None:
                    return _outcome(outcome, 200)
            return httpx.Response(
                200,
                json={
                    "data": self.accounts,
                    "pagination": {"hasMore": False, "nextCursor": None},
                },
            )
        if (
            method == "GET"
            and path.startswith("/v2/accounts/")
            and path.endswith("/publishing-limits")
        ):
            if self.limits_outcomes:
                outcome = self._next(self.limits_outcomes, None)
                if outcome is not None:
                    return _outcome(outcome, 200)
            return httpx.Response(200, json=self.limits)
        raise AssertionError(f"unexpected provider call: {method} {request.url}")

    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for request in self.requests:
            key = f"{request.method} {request.url.path}"
            result[key] = result.get(key, 0) + 1
        return result

    def post_count(self) -> int:
        return sum(1 for request in self.requests if request.method == "POST")

    def create_body(self) -> dict[str, Any]:
        request = next(
            r for r in self.requests if r.method == "POST" and r.url.path == "/v2/connections"
        )
        return json.loads(request.content)

    def callback_state(self) -> str:
        body = self.create_body()
        url = urlsplit(body["redirectUrl"])
        assert url.scheme == "https"
        assert url.path.endswith("/callback")
        state = parse_qs(url.query).get("state", [""])[0]
        assert state
        return state


def _seed(engine: Engine) -> None:
    with engine.begin() as conn:
        credentials.store_zernio_key(conn, VAULT, SECRET, actor=OWNER)
        conn.execute(
            text(
                "INSERT INTO publishing_destination (id, platform, brand_id, label) "
                "VALUES ('tt', 'tiktok', 'science', 'tt')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO zernio_binding "
                "(destination_id, brand_id, profile_id, account_id) "
                "VALUES ('tt', 'science', 'prof_example_01', 'acc_tiktok_example')"
            )
        )


def _binding(engine: Engine) -> tuple[str, str, str, str | None]:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT brand_id, profile_id, account_id, connection_id "
                "FROM zernio_binding WHERE destination_id = 'tt'"
            )
        ).one()
    return row.brand_id, row.profile_id, row.account_id, row.connection_id


def _flow(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT state_sha256, owner_subject, destination_id, profile_id, "
                "connection_id, redirect_url, expires_at, consumed_at "
                "FROM zernio_oauth_flow ORDER BY created_at DESC LIMIT 1"
            )
        ).one()


def _meta(engine: Engine, state_hash: str) -> dict[str, Any]:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT key, value FROM app_setting WHERE key = :k"),
            {"k": f"zernio.oauth.{state_hash[:40]}"},
        ).one()
    assert len(row.key) <= 63
    assert row.key.startswith("zernio.oauth.")
    return row.value


def _start(
    engine: Engine,
    fake: FakeTransport,
    *,
    action: str = "connect",
    session_ref: str = "sess-ref-a",
    owner_subject: str = "owner-sub",
) -> dict[str, Any]:
    return oauth.start_connect(
        engine,
        VAULT,
        "tt",
        owner_subject=owner_subject,
        session_ref=session_ref,
        environment="test",
        owner_public_origin=ORIGIN,
        action=action,
        transport=fake,
    )


def _callback(
    engine: Engine,
    fake: FakeTransport,
    state: str,
    *,
    connection_id: str = "conn_example_01",
    owner_subject: str = "owner-sub",
    session_ref: str = "sess-ref-a",
) -> dict[str, Any]:
    return oauth.handle_callback(
        engine,
        VAULT,
        owner_subject=owner_subject,
        session_ref=session_ref,
        state=state,
        connection_id=connection_id,
        transport=fake,
    )


def _register_session(engine: Engine, token: str, csrf: str, subject: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            owner_session.insert().values(
                token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                csrf_sha256=hashlib.sha256(csrf.encode()).hexdigest(),
                subject=subject,
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )


def _assert_no_canary_in_db(engine: Engine) -> None:
    canaries = [
        SECRET,
        AUTH_URL_CANARY,
        CANARY_PROVIDER_MSG,
        CANARY_PROVIDER_CODE,
        CANARY_QUERY_CODE,
    ]
    with engine.connect() as conn:
        settings_text = " ".join(
            str(row[0]) for row in conn.execute(text("SELECT value::text FROM app_setting")).all()
        )
        audit_text = " ".join(
            str(row[0])
            for row in conn.execute(text("SELECT coalesce(after::text, '') FROM audit_event")).all()
        )
        flow_text = " ".join(
            str(row[0])
            for row in conn.execute(
                text("SELECT row_to_json(f)::text FROM zernio_oauth_flow f")
            ).all()
        )
        ciphertexts = [
            bytes(row[0]) for row in conn.execute(text("SELECT ciphertext FROM credential")).all()
        ]
    for canary in canaries:
        assert canary not in settings_text
        assert canary not in audit_text
        assert canary not in flow_text
        assert canary.encode() not in b"".join(ciphertexts)


def test_normal_oauth_success_counts_replay_and_zero_canary_leak(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "true")
    caplog.set_level(logging.DEBUG)
    _seed(engine)
    binding_before = _binding(engine)
    fake = FakeTransport()

    started = _start(engine, fake)
    assert started["status"] == "awaiting_authorization"
    assert started["existing"] is False
    assert started["auth_url"] == AUTH_URL_CANARY
    assert started["connection_id"] == "conn_example_01"
    assert started["send_enabled"] is False
    assert started["binding_changed"] is False
    assert fake.counts() == {
        "GET /v2/profiles": 1,
        "POST /v2/connections": 1,
    }
    assert fake.post_count() == 1
    create_body = fake.create_body()
    assert create_body["platform"] == "tiktok"
    assert create_body["profileId"] == "prof_example_01"
    assert create_body["scopes"] == ["posting"]
    assert "reconnectAccountId" not in create_body
    assert create_body.get("redirectUrl", "").startswith(
        ORIGIN + "/api/v1/owner/zernio/oauth/callback?"
    )
    state = fake.callback_state()
    flow = _flow(engine)
    assert flow.connection_id == "conn_example_01"
    assert flow.state_sha256 == hashlib.sha256(state.encode()).hexdigest()
    assert flow.state_sha256 != state
    meta = _meta(engine, flow.state_sha256)
    assert meta["action"] == "connect"
    assert meta["expected_account_id"] == "acc_tiktok_example"
    assert meta["session_ref"] == "sess-ref-a"
    assert meta["environment"] == "test"
    assert meta["credential_updated_at"] == meta["credential_updated_at"]
    assert "auth_url" not in meta
    assert state not in json.dumps(meta)

    done = _callback(engine, fake, state)
    assert done["status"] == "connected"
    assert done["connection_valid"] is True
    assert done["send_ready"] is True
    assert done["usable"] is True
    assert done["problems"] == []
    assert done["binding_changed"] is False
    assert done["send_enabled"] is False
    assert done["replayed"] is False
    assert done["studio_url"] == ORIGIN + "/"
    assert "auth_url" not in done
    assert done["account"]["id"] == "acc_tiktok_example"
    assert done["limits"]["supports_public"] is True
    assert fake.counts() == {
        "GET /v2/profiles": 1,
        "POST /v2/connections": 1,
        "GET /v2/connections/conn_example_01": 1,
        "GET /v2/accounts": 1,
        "GET /v2/accounts/acc_tiktok_example/publishing-limits": 1,
    }
    assert all("/complete" not in path for path in fake.counts())
    assert not any(
        any(part in path for part in ("/media", "/posts", "/jobs")) for path in fake.counts()
    )
    assert _binding(engine) == binding_before
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM zernio_upload")).scalar_one() == 0
        assert (
            conn.execute(
                text("SELECT count(*) FROM app_setting WHERE key = 'publish.tiktok.zernio.enabled'")
            ).scalar_one()
            == 0
        )
    assert _flow(engine).consumed_at is not None

    # Repeated callback is idempotent and makes zero extra provider calls.
    replayed = _callback(
        engine,
        fake,
        state,
        connection_id="conn_example_01",
    )
    assert replayed["status"] == "connected"
    assert replayed["replayed"] is True
    assert fake.counts()["GET /v2/connections/conn_example_01"] == 1
    assert fake.post_count() == 1

    local = oauth.status(engine, owner_subject="owner-sub", destination_id="tt")
    assert local["status"] == "connected"
    assert local["send_enabled"] is False
    assert local["binding_changed"] is False
    response_text = json.dumps([done, replayed, local])
    assert SECRET not in response_text
    assert state not in response_text
    assert AUTH_URL_CANARY not in response_text
    assert CANARY_QUERY_CODE not in response_text
    assert CANARY_PROVIDER_MSG not in response_text
    assert SECRET not in caplog.text
    assert state not in caplog.text
    assert AUTH_URL_CANARY not in caplog.text
    assert CANARY_QUERY_CODE not in caplog.text
    _assert_no_canary_in_db(engine)
    with engine.connect() as conn:
        flows_text = " ".join(
            str(row[0])
            for row in conn.execute(
                text("SELECT row_to_json(f)::text FROM zernio_oauth_flow f")
            ).all()
        )
    assert state not in flows_text


def test_already_connected_without_redirect(engine: Engine) -> None:
    _seed(engine)
    binding_before = _binding(engine)
    fake = FakeTransport()
    fake.create_outcomes = [copy.deepcopy(CONNECTED)]
    fake.get_outcomes = [copy.deepcopy(CONNECTED)]

    result = _start(engine, fake)
    assert result["status"] == "connected"
    assert result["connection_valid"] is True
    assert result["send_ready"] is True
    assert result.get("auth_url") is None
    assert result["existing"] is False
    assert result["binding_changed"] is False
    assert fake.counts() == {
        "GET /v2/profiles": 1,
        "POST /v2/connections": 1,
        "GET /v2/connections/conn_example_01": 1,
        "GET /v2/accounts": 1,
        "GET /v2/accounts/acc_tiktok_example/publishing-limits": 1,
    }
    assert fake.post_count() == 1
    assert _binding(engine) == binding_before
    assert _flow(engine).consumed_at is not None


def test_owner_other_swapped_callback_and_session_mismatch_rejected(engine: Engine) -> None:
    _seed(engine)
    fake = FakeTransport()
    _start(engine, fake)
    state = fake.callback_state()
    before_requests = len(fake.requests)

    with pytest.raises(oauth.ZernioOAuthError) as swapped:
        _callback(engine, fake, state, connection_id="conn_other")
    assert (swapped.value.code, swapped.value.http_status) == (
        "zernio.oauth.connection_mismatch",
        422,
    )
    assert _flow(engine).consumed_at is None
    assert len(fake.requests) == before_requests

    with pytest.raises(oauth.ZernioOAuthError) as other_owner:
        _callback(engine, fake, state, owner_subject="other-owner")
    assert (other_owner.value.code, other_owner.value.http_status) == (
        "zernio.oauth.owner_mismatch",
        403,
    )
    with pytest.raises(oauth.ZernioOAuthError) as other_session:
        _callback(engine, fake, state, session_ref="another-session")
    assert (other_session.value.code, other_session.value.http_status) == (
        "zernio.oauth.session_mismatch",
        403,
    )
    with pytest.raises(oauth.ZernioOAuthError) as wrong_state:
        _callback(engine, fake, "CANARY_STATE_NOT_STORED")
    assert (wrong_state.value.code, wrong_state.value.http_status) == (
        "zernio.oauth.state_invalid",
        404,
    )
    assert _flow(engine).consumed_at is None
    assert len(fake.requests) == before_requests
    assert _binding(engine) == ("science", "prof_example_01", "acc_tiktok_example", None)

    done = _callback(engine, fake, state)
    assert done["status"] == "connected"
    assert done["replayed"] is False
    assert fake.counts()["GET /v2/connections/conn_example_01"] == 1


def test_expired_nonce_and_invalid_provider_statuses_block_without_binding(engine: Engine) -> None:
    _seed(engine)
    binding_before = _binding(engine)
    fake = FakeTransport()
    _start(engine, fake)
    state = fake.callback_state()
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE zernio_oauth_flow SET expires_at = :e WHERE state_sha256 = :h"),
            {
                "e": datetime.now(UTC) - timedelta(seconds=1),
                "h": hashlib.sha256(state.encode()).hexdigest(),
            },
        )
    local_expired = oauth.status(engine, owner_subject="owner-sub", destination_id="tt")
    assert local_expired["status"] == "blocked"
    assert local_expired["code"] == "zernio.oauth.expired"
    assert local_expired["usable"] is False
    assert fake.counts() == {"GET /v2/profiles": 1, "POST /v2/connections": 1}
    expired = _callback(engine, fake, state)
    assert expired["status"] == "blocked"
    assert expired["code"] == "zernio.oauth.expired"
    assert expired["usable"] is False
    assert expired["studio_url"] == ORIGIN + "/"
    assert fake.counts() == {
        "GET /v2/profiles": 1,
        "POST /v2/connections": 1,
    }
    assert _flow(engine).consumed_at is not None
    assert _binding(engine) == binding_before

    for provider_status, expected_code in (
        ("expired", "zernio.oauth.expired"),
        ("failed", "zernio.oauth.failed"),
        ("oauth_denied", "zernio.oauth.oauth_denied"),
        ("missing_tiktok_permissions", "zernio.oauth.missing_tiktok_permissions"),
        ("reconnect_account_mismatch", "zernio.oauth.reconnect_account_mismatch"),
    ):
        fake = FakeTransport()
        _start(engine, fake)
        state = fake.callback_state()
        fake.get_outcomes = [{**copy.deepcopy(CONNECTED), "status": provider_status}]
        blocked = _callback(engine, fake, state)
        assert blocked["status"] == "blocked"
        assert blocked["code"] == expected_code
        assert blocked["usable"] is False
        assert blocked["binding_changed"] is False
        assert "GET /v2/accounts" not in fake.counts()
        assert not any("/complete" in key for key in fake.counts())
        assert _binding(engine) == binding_before
        replay = _callback(engine, fake, state)
        assert replay["replayed"] is True
        assert replay["code"] == expected_code
        assert fake.counts()["GET /v2/connections/conn_example_01"] == 1


def test_credential_version_change_blocks_callback_without_provider_call(
    engine: Engine,
) -> None:
    _seed(engine)
    binding_before = _binding(engine)
    fake = FakeTransport()
    _start(engine, fake)
    state = fake.callback_state()
    with engine.begin() as conn:
        credentials.store_zernio_key(conn, VAULT, "sk_test_replacement_key_never_leak", actor=OWNER)
    requests_before = len(fake.requests)
    blocked = _callback(engine, fake, state)
    assert blocked["status"] == "blocked"
    assert blocked["code"] == "zernio.oauth.credential_changed"
    assert blocked["http_status"] == 409
    assert blocked["usable"] is False
    assert len(fake.requests) == requests_before
    assert "GET /v2/connections/conn_example_01" not in fake.counts()
    assert _flow(engine).consumed_at is not None
    assert _binding(engine) == binding_before


def test_awaiting_selection_is_held_and_never_selects_first(engine: Engine) -> None:
    _seed(engine)
    binding_before = _binding(engine)
    fake = FakeTransport()
    _start(engine, fake)
    state = fake.callback_state()
    fake.get_outcomes = [
        {**copy.deepcopy(CONNECTED), "status": "awaiting_selection", "accountIds": []}
    ]
    result = _callback(engine, fake, state)
    assert result["status"] == "awaiting_selection"
    assert result["code"] == "zernio.oauth.awaiting_selection"
    assert result["usable"] is False
    assert result["send_enabled"] is False
    assert "automatic selection is disabled" in result["message"]
    assert fake.counts() == {
        "GET /v2/profiles": 1,
        "POST /v2/connections": 1,
        "GET /v2/connections/conn_example_01": 1,
    }
    assert all("/complete" not in key for key in fake.counts())
    assert _binding(engine) == binding_before


def test_wrong_account_reconnect_mismatch_and_identity_change_blocked(engine: Engine) -> None:
    _seed(engine)
    binding_before = _binding(engine)
    fake = FakeTransport()
    _start(engine, fake)
    state = fake.callback_state()
    fake.get_outcomes = [{**copy.deepcopy(CONNECTED), "accountIds": ["acc_wrong"]}]
    wrong = _callback(engine, fake, state)
    assert wrong["status"] == "blocked"
    assert wrong["code"] == "zernio.oauth.account_mismatch"
    assert wrong["usable"] is False
    assert "GET /v2/accounts" not in fake.counts()
    assert _binding(engine) == binding_before

    fake = FakeTransport()
    started = _start(engine, fake, action="reconnect")
    assert started["status"] == "awaiting_authorization"
    assert fake.create_body()["reconnectAccountId"] == "acc_tiktok_example"
    state = fake.callback_state()
    fake.get_outcomes = [{**copy.deepcopy(CONNECTED), "accountIds": ["acc_wrong"]}]
    mismatch = _callback(engine, fake, state)
    assert mismatch["status"] == "blocked"
    assert mismatch["code"] == "zernio.oauth.reconnect_account_mismatch"
    assert mismatch["usable"] is False
    assert _binding(engine) == binding_before

    fake = FakeTransport()
    _start(engine, fake)
    state = fake.callback_state()
    fake.get_outcomes = [{**copy.deepcopy(CONNECTED), "profileId": "prof_other"}]
    changed = _callback(engine, fake, state)
    assert changed["status"] == "blocked"
    assert changed["code"] == "zernio.oauth.connection_mismatch"
    assert _binding(engine) == binding_before


def test_access_denied_401_403_and_402_are_distinct(engine: Engine) -> None:
    _seed(engine)
    for provider_status, expected_http, expected_code in (
        (401, 403, "zernio.unauthorized"),
        (403, 403, "zernio.forbidden"),
        (402, 402, "zernio.payment_required"),
    ):
        fake = FakeTransport()
        fake.profile_outcomes = [provider_status]
        with pytest.raises(oauth.ZernioOAuthError) as caught:
            _start(engine, fake)
        assert caught.value.http_status == expected_http
        assert caught.value.code == expected_code
        assert fake.post_count() == 0
        if expected_http == 402:
            assert caught.value.details["retry"] is False

    # Callback provider refusal is stored separately and still never touches binding.
    for provider_status, expected_http, expected_code in (
        (401, 403, "zernio.unauthorized"),
        (403, 403, "zernio.forbidden"),
    ):
        fake = FakeTransport()
        _start(engine, fake)
        state = fake.callback_state()
        fake.get_outcomes = [provider_status]
        refused = _callback(engine, fake, state)
        assert refused["status"] == "blocked"
        assert refused["code"] == expected_code
        assert refused["http_status"] == expected_http
        assert refused["usable"] is False
        assert _binding(engine) == ("science", "prof_example_01", "acc_tiktok_example", None)
        assert fake.post_count() == 1

    fake = FakeTransport()
    _start(engine, fake)
    state = fake.callback_state()
    fake.limits_outcomes = [402]
    payment = _callback(engine, fake, state)
    assert payment["status"] == "blocked"
    assert payment["code"] == "zernio.payment_required"
    assert payment["http_status"] == 402
    assert payment["connection_valid"] is True
    assert payment["send_ready"] is False
    assert payment["usable"] is False
    assert _binding(engine) == ("science", "prof_example_01", "acc_tiktok_example", None)


def test_timeout_and_restart_recovery_uses_stored_transaction_read_only(
    engine: Engine,
) -> None:
    _seed(engine)
    binding_before = _binding(engine)
    fake = FakeTransport()
    _start(engine, fake)
    state = fake.callback_state()
    fake.get_outcomes = ["timeout"]
    timed_out = _callback(engine, fake, state)
    assert timed_out["status"] == "uncertain"
    assert timed_out["code"] == "zernio.timeout"
    assert timed_out["http_status"] == 503
    assert timed_out["usable"] is False
    assert fake.post_count() == 1
    assert fake.counts()["GET /v2/connections/conn_example_01"] == 1
    assert _flow(engine).consumed_at is not None
    assert _binding(engine) == binding_before

    # A fresh transport simulates a process restart: state comes from PostgreSQL, and recheck
    # performs only GET verification (no new create_connection or redirect).
    restarted = FakeTransport()
    recovered = oauth.recheck(
        engine,
        VAULT,
        owner_subject="owner-sub",
        destination_id="tt",
        transport=restarted,
    )
    assert recovered["status"] == "connected"
    assert recovered["connection_valid"] is True
    assert recovered["send_ready"] is True
    assert recovered["usable"] is True
    assert restarted.counts() == {
        "GET /v2/connections/conn_example_01": 1,
        "GET /v2/accounts": 1,
        "GET /v2/accounts/acc_tiktok_example/publishing-limits": 1,
    }
    assert restarted.post_count() == 0
    assert fake.post_count() == 1
    assert _binding(engine) == binding_before

    again = oauth.recheck(
        engine,
        VAULT,
        owner_subject="owner-sub",
        destination_id="tt",
        transport=restarted,
    )
    assert again["status"] == "connected"
    assert again["replayed"] is False
    assert restarted.counts()["GET /v2/connections/conn_example_01"] == 1


def test_create_timeout_blocks_duplicate_start_until_expiry(engine: Engine) -> None:
    _seed(engine)
    fake = FakeTransport()
    fake.create_outcomes = ["timeout"]
    with pytest.raises(oauth.ZernioOAuthError) as caught:
        _start(engine, fake)
    assert caught.value.code == "zernio.timeout"
    assert caught.value.http_status == 503
    assert fake.post_count() == 1
    flow = _flow(engine)
    assert flow.consumed_at is None
    meta = _meta(engine, flow.state_sha256)
    assert meta["status"] == "uncertain"

    # Explicit second click returns the active transaction; no second provider POST.
    existing = _start(engine, fake)
    assert existing["existing"] is True
    assert existing["status"] == "uncertain"
    assert existing.get("auth_url") is None
    assert fake.post_count() == 1
    assert fake.counts()["POST /v2/connections"] == 1

    rechecked = oauth.recheck(
        engine,
        VAULT,
        owner_subject="owner-sub",
        destination_id="tt",
        transport=fake,
    )
    assert rechecked["status"] == "uncertain"
    assert fake.post_count() == 1
    assert fake.counts() == {
        "GET /v2/profiles": 1,
        "POST /v2/connections": 1,
    }


def test_global_publishing_breaker_blocks_provider_and_callback_activation(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(engine)
    binding_before = _binding(engine)
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "false")
    fake = FakeTransport()
    with pytest.raises(oauth.ZernioOAuthError) as disabled:
        _start(engine, fake)
    assert (disabled.value.code, disabled.value.http_status) == (
        "publication.disabled",
        409,
    )
    assert fake.requests == []
    assert oauth.status(engine, owner_subject="owner-sub", destination_id="tt")["status"] == "none"
    assert fake.requests == []

    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "true")
    _start(engine, fake)
    state = fake.callback_state()
    calls_before = fake.counts()
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "false")
    blocked = _callback(engine, fake, state)
    assert blocked["status"] == "blocked"
    assert blocked["code"] == "publication.disabled"
    assert blocked["http_status"] == 409
    assert blocked["usable"] is False
    assert blocked["send_enabled"] is False
    assert fake.counts() == calls_before
    assert "GET /v2/connections/conn_example_01" not in fake.counts()
    assert _binding(engine) == binding_before
    stored = oauth.status(engine, owner_subject="owner-sub", destination_id="tt")
    assert stored["code"] == "publication.disabled"
    assert stored["usable"] is False
    with pytest.raises(oauth.ZernioOAuthError) as recheck_disabled:
        oauth.recheck(
            engine,
            VAULT,
            owner_subject="owner-sub",
            destination_id="tt",
            transport=fake,
        )
    assert recheck_disabled.value.code == "publication.disabled"
    assert fake.counts() == calls_before


def test_owner_router_enforces_auth_csrf_clean_redirect_and_local_status(
    engine: Engine,
    fresh_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "true")
    caplog.set_level(logging.DEBUG)
    # Production configure_logging silences httpx/httpcore INFO request lines.
    monkeypatch.setattr(logging.getLogger("httpx"), "level", logging.WARNING)
    monkeypatch.setattr(logging.getLogger("httpcore"), "level", logging.WARNING)
    _seed(engine)
    settings = _settings(fresh_database_url).model_copy(
        update={"credential_key": SecretStr(KEY_RAW)}
    )
    auth_state.ensure_configured_owner(engine, settings)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app_user "
                "(subject, kind, issuer, display_name, role, status, created_by) "
                "VALUES ('other-owner', 'oidc', :issuer, 'Other', 'owner', 'active', 'test'), "
                "('viewer-user', 'oidc', :issuer, 'Viewer', 'viewer', 'active', 'test')"
            ),
            {"issuer": settings.oidc_issuer},
        )
    _register_session(engine, SESSION_A, CSRF_A, "owner-sub")
    _register_session(engine, SESSION_B, CSRF_B, "other-owner")
    _register_session(engine, SESSION_V, CSRF_V, "viewer-user")
    fake = FakeTransport()
    app = create_service_app(
        service="test", version="test", checks=[], dependency_timeout_seconds=1
    )
    app.include_router(zernio_oauth_router)
    app.state.settings = settings
    app.state.engine = engine
    app.state.vault = VAULT
    app.state.zernio_transport = fake

    with TestClient(app, base_url=ORIGIN) as api:
        assert api.get("/v1/owner/zernio/oauth/status").status_code == 401
        assert api.post("/v1/owner/zernio/destinations/tt/connect", json={}).status_code == 401
        assert fake.requests == []

        api.cookies.set("ve_owner_session", SESSION_A, domain="video.example", path="/")
        api.cookies.set("ve_owner_csrf", CSRF_A, domain="video.example", path="/")
        no_csrf = api.post("/v1/owner/zernio/destinations/tt/connect", json={})
        assert no_csrf.status_code == 401
        bad_csrf = api.post(
            "/v1/owner/zernio/destinations/tt/connect",
            json={},
            headers={"Origin": ORIGIN, "X-CSRF-Token": "wrong"},
        )
        assert bad_csrf.status_code == 401
        assert fake.requests == []

        started = api.post(
            "/v1/owner/zernio/destinations/tt/connect",
            json={"action": "connect"},
            headers=WRITE,
        )
        assert started.status_code == 200, started.text
        assert started.json()["status"] == "awaiting_authorization"
        assert started.json()["auth_url"] == AUTH_URL_CANARY
        assert fake.post_count() == 1
        state = fake.callback_state()

        # Read-only status is local, no-store, owner-only, and never exposes the API key.
        status = api.get("/v1/owner/zernio/oauth/status", params={"destination_id": "tt"})
        assert status.status_code == 200, status.text
        assert status.headers["cache-control"] == "no-store"
        assert status.json()["status"] == "awaiting_authorization"
        assert SECRET not in status.text
        assert state not in status.text
        assert "GET /v2/connections/conn_example_01" not in fake.counts()

        # Other owner cannot replay or steal the callback; viewer cannot read/write.
        other = TestClient(app, base_url=ORIGIN)
        other.cookies.set("ve_owner_session", SESSION_B, domain="video.example", path="/")
        other.cookies.set("ve_owner_csrf", CSRF_B, domain="video.example", path="/")
        stolen = other.get(
            "/v1/owner/zernio/oauth/callback",
            params={"state": state, "connectionId": "conn_example_01"},
            follow_redirects=False,
        )
        assert stolen.status_code == 403
        assert stolen.json()["error"]["code"] == "zernio.oauth.owner_mismatch"
        assert state not in stolen.text
        assert "GET /v2/connections/conn_example_01" not in fake.counts()

        viewer = TestClient(app, base_url=ORIGIN)
        viewer.cookies.set("ve_owner_session", SESSION_V, domain="video.example", path="/")
        viewer.cookies.set("ve_owner_csrf", CSRF_V, domain="video.example", path="/")
        assert viewer.get("/v1/owner/zernio/oauth/status").status_code == 403
        viewer_write = viewer.post(
            "/v1/owner/zernio/destinations/tt/connect",
            json={},
            headers={"Origin": ORIGIN, "X-CSRF-Token": CSRF_V},
        )
        assert viewer_write.status_code == 403
        viewer_recheck = viewer.post(
            "/v1/owner/zernio/oauth/recheck",
            json={"destination_id": "tt"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": CSRF_V},
        )
        assert viewer_recheck.status_code == 403
        assert fake.post_count() == 1
        assert "GET /v2/connections/conn_example_01" not in fake.counts()

        # Callback ignores query claims, consumes once, redirects to a clean Studio URL.
        callback = api.get(
            "/v1/owner/zernio/oauth/callback",
            params={
                "state": state,
                "connectionId": "conn_example_01",
                "code": CANARY_QUERY_CODE,
                "status": "connected",
                "platform": "tiktok",
                "accountId": "acc_evil",
            },
            follow_redirects=False,
        )
        assert callback.status_code == 303, callback.text
        assert callback.headers["location"] == ORIGIN + "/"
        assert "?" not in callback.headers["location"]
        assert callback.headers["cache-control"] == "no-store"
        assert state not in callback.headers["location"]
        assert CANARY_QUERY_CODE not in callback.headers["location"]
        assert CANARY_QUERY_CODE not in callback.text
        assert fake.counts()["GET /v2/connections/conn_example_01"] == 1
        assert fake.counts()["GET /v2/accounts"] == 1
        assert fake.counts()["GET /v2/accounts/acc_tiktok_example/publishing-limits"] == 1
        assert fake.post_count() == 1

        verified = api.get("/v1/owner/zernio/oauth/status", params={"destination_id": "tt"})
        assert verified.status_code == 200
        assert verified.headers["cache-control"] == "no-store"
        assert verified.json()["status"] == "connected"
        assert verified.json()["connection_valid"] is True
        assert verified.json()["send_ready"] is True
        assert verified.json()["binding_changed"] is False
        assert verified.json()["send_enabled"] is False
        assert verified.json()["account"]["id"] == "acc_tiktok_example"
        assert state not in verified.text
        assert AUTH_URL_CANARY not in verified.text
        assert CANARY_QUERY_CODE not in verified.text
        assert SECRET not in verified.text

        # Repeated callback redirects cleanly with zero new provider calls.
        replay = api.get(
            "/v1/owner/zernio/oauth/callback",
            params={"state": state, "connectionId": "conn_example_01"},
            follow_redirects=False,
        )
        assert replay.status_code == 303
        assert replay.headers["location"] == ORIGIN + "/"
        assert fake.counts()["GET /v2/connections/conn_example_01"] == 1

        # Recheck reads stored result for a verified flow and never creates a connection.
        rechecked = api.post(
            "/v1/owner/zernio/oauth/recheck",
            json={"destination_id": "tt"},
            headers=WRITE,
        )
        assert rechecked.status_code == 200, rechecked.text
        assert rechecked.json()["status"] == "connected"
        assert fake.counts()["GET /v2/connections/conn_example_01"] == 1
        assert fake.post_count() == 1
        assert _binding(engine) == ("science", "prof_example_01", "acc_tiktok_example", None)
        with engine.connect() as conn:
            assert (
                conn.execute(
                    text(
                        "SELECT count(*) FROM app_setting "
                        "WHERE key = 'publish.tiktok.zernio.enabled'"
                    )
                ).scalar_one()
                == 0
            )
    assert state not in caplog.text
    assert AUTH_URL_CANARY not in caplog.text
    assert CANARY_QUERY_CODE not in caplog.text
    assert SECRET not in caplog.text
    _assert_no_canary_in_db(engine)


def _seed_unbound(engine: Engine) -> None:
    with engine.begin() as conn:
        credentials.store_zernio_key(conn, VAULT, SECRET, actor=OWNER)
        conn.execute(
            text(
                "INSERT INTO publishing_destination (id, platform, brand_id, label) "
                "VALUES ('tt', 'tiktok', 'science', 'tt')"
            )
        )


def test_first_connection_requires_explicit_profile_and_uses_public_callback_path(
    engine: Engine,
) -> None:
    _seed_unbound(engine)
    fake = FakeTransport()
    common = {
        "owner_subject": "owner-sub",
        "session_ref": "sess-ref-a",
        "environment": "test",
        "owner_public_origin": ORIGIN,
        "transport": fake,
    }
    with pytest.raises(oauth.ZernioOAuthError) as caught:
        oauth.start_connect(engine, VAULT, "tt", action="connect", **common)  # type: ignore[arg-type]
    assert caught.value.code == "zernio.profile_selection_required"
    with pytest.raises(oauth.ZernioOAuthError) as caught:
        oauth.start_connect(
            engine,
            VAULT,
            "tt",
            action="reconnect",
            profile_id="prof_example_01",
            **common,  # type: ignore[arg-type]
        )
    assert caught.value.code == "zernio.binding_missing"
    with pytest.raises(oauth.ZernioOAuthError) as caught:
        oauth.start_connect(
            engine,
            VAULT,
            "tt",
            action="connect",
            profile_id="prof_missing",
            **common,  # type: ignore[arg-type]
        )
    assert caught.value.code == "zernio.profile_not_found"
    assert fake.post_count() == 0

    started = oauth.start_connect(
        engine,
        VAULT,
        "tt",
        action="connect",
        profile_id="prof_example_01",
        **common,  # type: ignore[arg-type]
    )
    assert started["status"] == "awaiting_authorization"
    assert started["auth_url"].startswith("https://auth.zernio.invalid/")
    body = fake.create_body()
    assert body["profileId"] == "prof_example_01"
    redirect = urlsplit(body["redirectUrl"])
    assert (redirect.scheme, redirect.netloc) == ("https", "video.example")
    assert redirect.path == "/api/v1/owner/zernio/oauth/callback"
    state = parse_qs(redirect.query)["state"][0]

    result = _callback(engine, fake, state)
    assert result["status"] == "connected"
    assert result["connection_valid"] is True
    assert result["send_ready"] is True
    assert result["usable"] is True
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM zernio_binding")).scalar_one() == 0

    from ve_orchestrator import zernio_profiles as profiles

    saved = profiles.save_binding(
        engine,
        VAULT,
        "tt",
        profile_id="prof_example_01",
        account_id="acc_tiktok_example",
        transport=FakeTransport(),
        actor=OWNER,
    )
    assert saved["binding_changed"] is True
    assert _binding(engine) == ("science", "prof_example_01", "acc_tiktok_example", None)


def test_recheck_retrieves_connection_again_after_awaiting_selection(engine: Engine) -> None:
    _seed(engine)
    fake = FakeTransport()
    _start(engine, fake)
    state = fake.callback_state()
    fake.get_outcomes = [
        {**copy.deepcopy(CONNECTED), "status": "awaiting_selection", "accountIds": []}
    ]
    held = _callback(engine, fake, state)
    assert held["status"] == "awaiting_selection"
    assert fake.counts()["GET /v2/connections/conn_example_01"] == 1

    still_fake = FakeTransport()
    still_fake.get_outcomes = [
        {**copy.deepcopy(CONNECTED), "status": "awaiting_selection", "accountIds": []}
    ]
    still = oauth.recheck(
        engine, VAULT, owner_subject="owner-sub", destination_id="tt", transport=still_fake
    )
    assert still["status"] == "awaiting_selection"
    assert still["code"] == "zernio.oauth.awaiting_selection"
    assert still_fake.post_count() == 0
    assert still_fake.counts() == {"GET /v2/connections/conn_example_01": 1}

    recovered_fake = FakeTransport()
    recovered = oauth.recheck(
        engine, VAULT, owner_subject="owner-sub", destination_id="tt", transport=recovered_fake
    )
    assert recovered["status"] == "connected"
    assert recovered["connection_valid"] is True
    assert recovered["send_ready"] is True
    assert recovered["usable"] is True
    assert recovered_fake.post_count() == 0
    assert recovered_fake.counts() == {
        "GET /v2/connections/conn_example_01": 1,
        "GET /v2/accounts": 1,
        "GET /v2/accounts/acc_tiktok_example/publishing-limits": 1,
    }
    stored = oauth.status(
        engine, owner_subject="owner-sub", destination_id="tt", environment="test"
    )
    assert stored["status"] == "connected"
    assert stored["usable"] is True


def test_oauth_status_is_scoped_to_the_selected_destination(engine: Engine) -> None:
    _seed(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publishing_destination (id, platform, brand_id, label) "
                "VALUES ('tt-other', 'tiktok', 'storytelling', 'tt-other')"
            )
        )
    fake = FakeTransport()
    assert (
        oauth.status(engine, owner_subject="owner-sub", destination_id="tt", environment="test")[
            "status"
        ]
        == "none"
    )
    _start(engine, fake)
    assert (
        oauth.status(engine, owner_subject="owner-sub", destination_id="tt", environment="test")[
            "status"
        ]
        == "awaiting_authorization"
    )
    other = oauth.status(
        engine, owner_subject="owner-sub", destination_id="tt-other", environment="test"
    )
    assert other["status"] == "none"
    assert other["destination_id"] is None
    by_environment = oauth.status(
        engine, owner_subject="owner-sub", destination_id=None, environment="test"
    )
    assert by_environment["destination_id"] == "tt"
