"""Z5: Zernio TikTok publishing orchestrator, real SDK, fake transports, isolated DB."""
# ruff: noqa: F811

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import httpx
import pytest
from execsupport import OWNER
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_managed_configuration import KEY
from test_publishing import VAULT, WRITE, api  # noqa: F401
from test_tiktok_publishing import mp4_bytes, storage  # noqa: F401
from test_tiktok_zernio_binding import bind_zernio, review_transport, zernio_setup  # noqa: F401

from ve_orchestrator import (
    credentials,
    tiktok,
    tiktok_export,
    zernio_publishing,
)

pytestmark = pytest.mark.integration
FIX = Path(__file__).resolve().parents[1] / "fixtures" / "zernio"
SECRET = "sk_test_canary_z5_secret"
T0 = datetime(2026, 12, 30, 8, 0, tzinfo=UTC)
REAL_PROBE = tiktok.probe_file
ROOT = Path(__file__).resolve().parents[2]
CHILD = Path(__file__).resolve().parent / "zernio_standalone_child.py"


def load(name: str) -> dict[str, Any]:
    return json.loads((FIX / name).read_text())


PROBE = tiktok.MediaProbe(
    width=1080,
    height=1920,
    fps=Fraction(30),
    duration_ms=Decimal(4000),
    size_bytes=47910,
    has_audio=True,
    format_name="mov,mp4,m4a,3gp,3g2,mj2",
    audio_codec="aac",
)


@pytest.fixture(autouse=True)
def fake_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub ffprobe for the orchestrator proofs; the static fixture is checked under ffmpeg."""
    monkeypatch.setattr(tiktok_export.tiktok, "probe_file", lambda path: PROBE)


class FakeZernio:
    """Fake Zernio v2 + presigned PUT counters; no network."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.puts: list[bytes] = []
        self.checkpoint_failures = 0
        self.complete_failures = 0
        self.complete_override: Any = None
        self.upload_create_override: Any = None
        self.validation_override: Any = None
        self.create_override: Any = None
        self.validation_ok = True
        self.post: dict[str, Any] = load("post-published.json")
        self.job: dict[str, Any] = load("job-status.json")
        self.put_failure = False
        self.put_status: int | None = None
        self.create_raise = False
        self.crash: dict[tuple[str, str], str] = {}
        self.on_get_post: Any = None
        self.on_create: Any = None
        self.create_headers: list[dict[str, str]] = []
        self.post_bodies: list[bytes] = []

    def counts(self, method: str, path: str) -> int:
        return sum(1 for m, p in self.calls if (m, p) == (method, path))

    @staticmethod
    def _key(method: str, path: str) -> tuple[str, str]:
        return ("PUT", "*") if method == "PUT" else (method, path)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.read()
        key = self._key(request.method, request.url.path)
        mode = self.crash.pop(key, None)
        if mode == "before":
            if request.method != "PUT":
                self.calls.append(key)
            raise KeyboardInterrupt(f"crash before {key}")
        if request.method == "PUT":
            response = self.put(request)
            if mode == "after":
                raise KeyboardInterrupt(f"crash after {key}")
            return response
        response = self._dispatch(request, key)
        if mode == "after":
            raise KeyboardInterrupt(f"crash after {key}")
        return response

    def _dispatch(self, request: httpx.Request, key: tuple[str, str]) -> httpx.Response:
        path = request.url.path
        self.calls.append(key)
        if path == "/v2/accounts":
            data = load("accounts-list-page1.json")
            data["pagination"] = {"hasMore": False}
            return httpx.Response(200, json=data)
        if path == "/v2/accounts/acc_tiktok_example/publishing-limits":
            return httpx.Response(200, json=load("publishing-limits.json"))
        if path == "/v2/media/uploads" and request.method == "POST":
            if self.upload_create_override is not None:
                status, body = self.upload_create_override
                return httpx.Response(status, json=body)
            return httpx.Response(201, json=load("media-upload-create.json"))
        if path == "/v2/media/uploads/upload_example_01/complete":
            if self.complete_override is not None:
                status, body = self.complete_override
                return httpx.Response(status, json=body)
            if self.complete_failures > 0:
                self.complete_failures -= 1
                return httpx.Response(404, json={"error": {"code": "not_found", "message": "x"}})
            return httpx.Response(200, json=load("media-upload-complete.json"))
        if path == "/v2/posts/validations" and request.method == "POST":
            if self.validation_override is not None:
                status, body = self.validation_override
                return httpx.Response(status, json=body)
            body = load("post-validation-ok.json")
            if not self.validation_ok:
                body["valid"] = False
                body["destinations"][0]["tiktokDirectPost"]["canPublish"] = False
            return httpx.Response(200, json=body)
        if path == "/v2/posts" and request.method == "POST":
            self.post_bodies.append(request.content)
            self.create_headers.append(dict(request.headers))
            if self.create_raise:
                raise KeyboardInterrupt("crash after intent")
            if self.create_override is not None:
                status, body, *headers = self.create_override
                return httpx.Response(status, json=body, headers=headers[0] if headers else None)
            if self.on_create is not None:
                self.on_create()
            return httpx.Response(202, json=load("post-create-202.json"))
        if path == "/v2/jobs/job_post_post_example_01":
            return httpx.Response(200, json=self.job)
        if path == "/v2/posts/post_example_01":
            if self.on_get_post is not None:
                self.on_get_post()
            return httpx.Response(200, json=self.post)
        raise AssertionError(f"unexpected {request.method} {request.url}")

    def put(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        self.puts.append(body)
        if self.put_status is not None:
            return httpx.Response(self.put_status)
        if self.put_failure:
            return httpx.Response(500)
        return httpx.Response(200)

    def close(self) -> None:
        return None

    def __enter__(self) -> FakeZernio:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def setup(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
) -> Any:
    production, sha = zernio_setup(api, engine, storage, mp4_bytes)
    bind_zernio(engine)
    preview = api.post(
        "/v1/owner/publication-plan/preview",
        json={
            "artifact_id": str(production.video),
            "target_plans": {"tiktok": {"mode": "public", "ai_generated": False}},
        },
        headers=WRITE,
    )
    assert preview.status_code == 200, preview.text
    view = preview.json()["target_plans"]["tiktok"]
    approved = api.post(
        "/v1/owner/publication-approvals",
        json={
            "artifact_id": str(production.video),
            "sha256": sha,
            "destinations": ["tiktok"],
            "target_plans": {
                "tiktok": {
                    "mode": "public",
                    "ai_generated": False,
                    "allow_comment": False,
                    "allow_duet": False,
                    "allow_stitch": False,
                    "snapshot_version": view["snapshot_version"],
                }
            },
        },
        headers=WRITE,
    )
    assert approved.status_code == 201, approved.text
    publication_id = approved.json()["publication_ids"][0]
    with engine.begin() as conn:
        credentials.store_zernio_key(conn, VAULT, SECRET, actor=OWNER)
    return publication_id


def run(engine: Engine, storage: Any, fake: FakeZernio, now: datetime) -> int:
    return zernio_publishing.run_pass(
        engine,
        VAULT,
        storage.store(),
        now=now,
        transport=fake,
        transfer_transport=fake,
    )


def one(engine: Engine, sql: str, **params: Any) -> Any:
    with engine.connect() as conn:
        return conn.execute(text(sql), params).one()


def many(engine: Engine, sql: str, **params: Any) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(text(sql), params))


def test_happy_path_single_upload_single_create_single_published(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    assert run(engine, storage, fake, T0) == 1
    assert fake.counts("POST", "/v2/posts") == 1
    assert fake.counts("POST", "/v2/media/uploads") == 1
    assert fake.counts("POST", "/v2/media/uploads/upload_example_01/complete") == 1
    assert len(fake.puts) == 1 and fake.puts[0] == mp4_bytes
    attempt = one(engine, "SELECT * FROM publication_attempt WHERE publication_id=:p", p=pub)
    assert attempt.state == "UPLOADING"
    assert (
        one(engine, "SELECT state FROM zernio_upload WHERE publication_id=:p", p=pub).state
        == "UPLOAD_CONFIRMED"
    )
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.provider == "zernio" and gen.state == "PROCESSING"
    assert gen.share_id == "post_example_01" and gen.idempotency_key
    assert gen.intent_at is not None and gen.payload_digest

    assert run(engine, storage, fake, T0 + timedelta(seconds=20)) == 1
    assert fake.counts("POST", "/v2/posts") == 1
    assert fake.counts("GET", "/v2/jobs/job_post_post_example_01") == 1
    assert fake.counts("GET", "/v2/posts/post_example_01") == 1
    attempt = one(engine, "SELECT * FROM publication_attempt WHERE publication_id=:p", p=pub)
    assert (attempt.state, attempt.remote_id) == ("PUBLISHED", "tiktok_platform_post_placeholder")
    published_events = many(
        engine,
        "SELECT id FROM audit_event WHERE action='publication.published' AND entity_id=:e",
        e=str(pub),
    )
    assert len(published_events) == 1
    # Poll again later: no new create, still exactly one published event.
    run(engine, storage, fake, T0 + timedelta(seconds=100))
    assert fake.counts("POST", "/v2/posts") == 1
    assert (
        len(
            many(
                engine,
                "SELECT id FROM audit_event WHERE action='publication.published' AND entity_id=:e",
                e=str(pub),
            )
        )
        == 1
    )


def test_create_timeout_is_uncertain_and_never_creates_again(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.create_override = (503, {"error": {"code": "temporarily_unavailable", "message": "x"}})
    run(engine, storage, fake, T0)
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "UNCERTAIN" and gen.intent_at is not None
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "UNCERTAIN"
    )
    for offset in (20, 500, 5000):
        run(engine, storage, fake, T0 + timedelta(seconds=offset))
    assert fake.counts("POST", "/v2/posts") == 1
    assert fake.counts("POST", "/v2/media/uploads") == 1
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")


def test_duplicate_content_with_existing_post_requires_reconciliation_without_second_create(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.create_override = (
        409,
        {
            "error": {
                "code": "duplicate_content",
                "message": "dup",
                "details": {"existingPostId": "post_example_01"},
            }
        },
    )
    run(engine, storage, fake, T0)
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert (gen.state, gen.share_id) == ("UNCERTAIN", "post_example_01")
    assert gen.reconcile_required is True
    assert gen.uncertainty_reason == "zernio.duplicate_content"
    assert fake.counts("POST", "/v2/posts") == 1
    assert run(engine, storage, fake, T0 + timedelta(seconds=20)) == 0
    assert fake.counts("POST", "/v2/posts") == 1
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "UNCERTAIN"
    )
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")


def test_upload_complete_404_retries_without_create(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.complete_failures = 1
    run(engine, storage, fake, T0)
    assert fake.counts("POST", "/v2/posts") == 0
    assert fake.counts("POST", "/v2/media/uploads/upload_example_01/complete") == 1
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "UPLOADING" and gen.intent_at is None
    upload = one(engine, "SELECT * FROM zernio_upload WHERE publication_id=:p", p=pub)
    assert upload.state == "UPLOAD_COMPLETE_PENDING" and upload.reason == "zernio.upload_not_ready"
    run(engine, storage, fake, T0 + timedelta(seconds=60))
    assert fake.counts("POST", "/v2/posts") == 1
    assert fake.counts("POST", "/v2/media/uploads") == 1


def test_validation_cannot_publish_stops_without_create(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.validation_ok = False
    run(engine, storage, fake, T0)
    assert fake.counts("POST", "/v2/posts") == 0
    assert (
        one(engine, "SELECT state FROM tiktok_attempt WHERE publication_id=:p", p=pub).state
        == "FAILED"
    )
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "FAILED"
    )


def test_global_publishing_disabled_prevents_all_io(
    monkeypatch: pytest.MonkeyPatch,
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
) -> None:
    setup(api, engine, storage, mp4_bytes)
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "false")
    fake = FakeZernio()
    assert run(engine, storage, fake, T0) == 0
    assert fake.calls == []


def test_409_in_flight_is_uncertain_no_second_create(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.create_override = (409, {"error": {"code": "in_flight", "message": "busy"}})
    run(engine, storage, fake, T0)
    assert (
        one(engine, "SELECT state FROM tiktok_attempt WHERE publication_id=:p", p=pub).state
        == "UNCERTAIN"
    )
    run(engine, storage, fake, T0 + timedelta(seconds=60))
    assert fake.counts("POST", "/v2/posts") == 1


def test_422_changed_body_fails_without_retry(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.create_override = (422, {"error": {"code": "unprocessable", "message": "body"}})
    run(engine, storage, fake, T0)
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "FAILED" and gen.error_code == "zernio.payload_mismatch"
    run(engine, storage, fake, T0 + timedelta(seconds=60))
    assert fake.counts("POST", "/v2/posts") == 1


def test_put_failure_preserves_upload_id_and_blocks_create(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.put_failure = True
    run(engine, storage, fake, T0)
    assert fake.counts("POST", "/v2/posts") == 0
    upload = one(engine, "SELECT * FROM zernio_upload WHERE publication_id=:p", p=pub)
    assert upload.id == "upload_example_01" and upload.state == "UPLOAD_PUT_AMBIGUOUS"
    fake.put_failure = False
    run(engine, storage, fake, T0 + timedelta(seconds=300))
    upload2 = one(engine, "SELECT * FROM zernio_upload WHERE publication_id=:p", p=pub)
    assert upload2.id == upload.id and upload2.state == "UPLOAD_CONFIRMED"
    assert len(fake.puts) == 1
    assert fake.counts("POST", "/v2/media/uploads") == 1
    assert fake.counts("POST", "/v2/posts") == 1


def test_crash_after_intent_becomes_uncertain_without_second_create(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.create_raise = True
    with pytest.raises(KeyboardInterrupt):
        run(engine, storage, fake, T0)
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "UPLOADING" and gen.intent_at is not None
    fake.create_raise = False
    run(engine, storage, fake, T0 + timedelta(minutes=6))
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "UNCERTAIN" and gen.reconcile_required
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "UNCERTAIN"
    )
    run(engine, storage, fake, T0 + timedelta(minutes=20))
    assert fake.counts("POST", "/v2/posts") == 1


def test_duplicate_content_without_existing_id_is_uncertain(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.create_override = (409, {"error": {"code": "duplicate_content", "message": "dup"}})
    run(engine, storage, fake, T0)
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "UNCERTAIN" and gen.uncertainty_reason == "zernio.duplicate_content"
    run(engine, storage, fake, T0 + timedelta(minutes=10))
    assert fake.counts("POST", "/v2/posts") == 1


def test_partial_post_and_deferral_wait_then_published(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    run(engine, storage, fake, T0)
    # Not due yet: no polling.
    run(engine, storage, fake, T0 + timedelta(seconds=5))
    assert fake.counts("GET", "/v2/posts/post_example_01") == 0
    # Partial: published without public platform ID waits.
    partial = load("post-published.json")
    partial["platforms"][0]["platformPostId"] = None
    fake.post = partial
    run(engine, storage, fake, T0 + timedelta(seconds=20))
    pubstate = one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub)
    assert pubstate.state == "UPLOADING"
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")
    # Deferral waits with reason and no create.
    deferred = load("post-published.json")
    deferred["platforms"][0]["status"] = "deferred"
    deferred["platforms"][0]["deferral"] = {"reason": "rate_limited"}
    fake.post = deferred
    run(engine, storage, fake, T0 + timedelta(seconds=50))
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "PROCESSING" and gen.error_code == "rate_limited"
    assert gen.next_check_at > T0 + timedelta(seconds=50)
    # Published later: record_published once, no second create.
    fake.post = load("post-published.json")
    run(engine, storage, fake, T0 + timedelta(seconds=120))
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "PUBLISHED"
    )
    assert fake.counts("POST", "/v2/posts") == 1
    assert len(many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")) == 1


def test_permanent_job_failure_never_records_published(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    run(engine, storage, fake, T0)
    fake.job = {
        "id": "job_post_post_example_01",
        "status": "failed",
        "error": "provider_rejected",
        "result": {"postId": "post_example_01"},
    }
    run(engine, storage, fake, T0 + timedelta(seconds=20))
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "FAILED" and gen.error_code == "provider_rejected"
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "FAILED"
    )
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")
    assert fake.counts("POST", "/v2/posts") == 1


def test_native_snapshot_ignored_without_zernio_calls(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE tiktok_snapshot DISABLE TRIGGER USER"))
        conn.execute(
            text("UPDATE tiktok_snapshot SET provider='native' WHERE publication_id=:p"), {"p": pub}
        )
        conn.execute(text("ALTER TABLE tiktok_snapshot ENABLE TRIGGER USER"))
    fake = FakeZernio()
    assert run(engine, storage, fake, T0) == 0
    assert fake.calls == []
    actions = [r.action for r in many(engine, "SELECT action FROM audit_event ORDER BY id")]
    assert actions.count("tiktok.native_disabled") == 1
    assert not many(engine, "SELECT id FROM tiktok_attempt WHERE publication_id=:p", p=pub)


def test_concurrent_claims_create_once(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    with ThreadPoolExecutor(max_workers=2) as pool:
        touched = list(pool.map(lambda _: run(engine, storage, fake, T0), range(2)))
    assert sum(touched) == 1
    assert fake.counts("POST", "/v2/media/uploads") == 1
    assert fake.counts("POST", "/v2/posts") == 1
    assert len(fake.puts) == 1
    assert len(many(engine, "SELECT id FROM tiktok_attempt WHERE publication_id=:p", p=pub)) == 1


def test_expired_upload_fails_permanently_without_retry_or_new_generation(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.complete_override = (410, {"error": {"code": "expired", "message": "upload expired"}})
    run(engine, storage, fake, T0)
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "FAILED" and gen.error_code == "zernio.complete_expired"
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "FAILED"
    )
    assert fake.counts("POST", "/v2/posts") == 0
    assert fake.counts("POST", "/v2/media/uploads") == 1
    calls = list(fake.calls)
    run(engine, storage, fake, T0 + timedelta(hours=5))
    assert fake.calls == calls
    assert fake.counts("POST", "/v2/posts") == 0
    assert len(many(engine, "SELECT id FROM tiktok_attempt WHERE publication_id=:p", p=pub)) == 1
    assert len(many(engine, "SELECT id FROM zernio_upload WHERE publication_id=:p", p=pub)) == 1


@pytest.mark.parametrize(
    ("where", "status"),
    [("put", 401), ("put", 403), ("complete", 401), ("complete", 403)],
)
def test_permission_revoked_during_upload_fails_permanently(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes, where: str, status: int
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    if where == "put":
        fake.put_status = status
    else:
        fake.complete_override = (status, {"error": {"code": "forbidden", "message": "revoked"}})
    run(engine, storage, fake, T0)
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "FAILED"
    if where == "put":
        assert gen.error_code == f"zernio.transfer_http_error_{status}"
    else:
        expected = "zernio.complete_unauthorized" if status == 401 else "zernio.complete_forbidden"
        assert gen.error_code == expected
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "FAILED"
    )
    upload = one(engine, "SELECT * FROM zernio_upload WHERE publication_id=:p", p=pub)
    assert upload.state == "UPLOAD_FAILED"
    assert fake.counts("POST", "/v2/posts") == 0
    calls = list(fake.calls)
    run(engine, storage, fake, T0 + timedelta(hours=2))
    assert fake.calls == calls
    assert fake.counts("POST", "/v2/posts") == 0
    assert len(many(engine, "SELECT id FROM tiktok_attempt WHERE publication_id=:p", p=pub)) == 1


def test_create_403_is_permanent_failure_single_post(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.create_override = (403, {"error": {"code": "forbidden", "message": "no"}})
    run(engine, storage, fake, T0)
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "FAILED" and gen.error_code == "zernio.create_forbidden"
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "FAILED"
    )
    assert fake.counts("POST", "/v2/posts") == 1
    run(engine, storage, fake, T0 + timedelta(hours=1))
    assert fake.counts("POST", "/v2/posts") == 1
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")


@pytest.mark.parametrize(
    "boundary",
    [
        ("POST", "/v2/media/uploads"),
        ("PUT", "*"),
        ("POST", "/v2/media/uploads/upload_example_01/complete"),
        ("POST", "/v2/posts/validations"),
        ("POST", "/v2/posts"),
        ("GET", "/v2/jobs/job_post_post_example_01"),
        ("GET", "/v2/posts/post_example_01"),
    ],
)
@pytest.mark.parametrize("mode", ["before", "after"])
def test_crash_at_each_io_boundary_recovers_without_second_create(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
    boundary: tuple[str, str],
    mode: str,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    if boundary in (
        ("GET", "/v2/jobs/job_post_post_example_01"),
        ("GET", "/v2/posts/post_example_01"),
    ):
        run(engine, storage, fake, T0)
        crash_at = T0 + timedelta(seconds=20)
    else:
        crash_at = T0
    fake.crash[boundary] = mode
    with pytest.raises(KeyboardInterrupt):
        run(engine, storage, fake, crash_at)
    rerun_at = crash_at + timedelta(minutes=6)
    run(engine, storage, fake, rerun_at)
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert len(many(engine, "SELECT id FROM tiktok_attempt WHERE publication_id=:p", p=pub)) == 1
    assert fake.counts("POST", "/v2/posts") <= 1
    if boundary == ("POST", "/v2/posts"):
        assert gen.state == "UNCERTAIN" and gen.reconcile_required
        assert (
            one(
                engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub
            ).state
            == "UNCERTAIN"
        )
        run(engine, storage, fake, rerun_at + timedelta(hours=1))
        assert fake.counts("POST", "/v2/posts") == 1
        assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")
    else:
        assert gen.share_id == "post_example_01"
        run(engine, storage, fake, rerun_at + timedelta(hours=1))
        assert (
            one(
                engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub
            ).state
            == "PUBLISHED"
        )
        assert fake.counts("POST", "/v2/posts") == 1
        published = many(
            engine,
            "SELECT id FROM audit_event WHERE action='publication.published' AND entity_id=:e",
            e=str(pub),
        )
        assert len(published) == 1
        run(engine, storage, fake, rerun_at + timedelta(hours=2))
        assert fake.counts("POST", "/v2/posts") == 1
        assert (
            len(many(engine, "SELECT id FROM audit_event WHERE action='publication.published'"))
            == 1
        )


def test_stale_generation_and_share_id_never_update_or_publish(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    run(engine, storage, fake, T0)
    # Stale generation 1 is not max when generation 2 exists: no GET and no state change.
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO tiktok_attempt "
                "(publication_id, generation, provider, idempotency_key, payload_digest, "
                " account_remote_id, state, mode, payload_version, error_code) "
                "VALUES (:p, 2, 'zernio', 'zernio-create:stale:2', :d, 'acc_tiktok_example', "
                " 'FAILED', 'public', 1, 'test')"
            ),
            {"p": pub, "d": "a" * 64},
        )
    before_calls = len(fake.calls)
    assert run(engine, storage, fake, T0 + timedelta(hours=1)) == 0
    assert len(fake.calls) == before_calls
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")
    # Restore max generation and make share_id stale while polling.
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM tiktok_attempt WHERE publication_id=:p AND generation=2"), {"p": pub}
        )

    def supersede() -> None:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE tiktok_attempt SET share_id='post_superseded_01' "
                    "WHERE publication_id=:p AND generation=1"
                ),
                {"p": pub},
            )

    fake.on_get_post = supersede
    run(engine, storage, fake, T0 + timedelta(seconds=20))
    gen = one(
        engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p AND generation=1", p=pub
    )
    assert gen.state == "PROCESSING" and gen.share_id == "post_superseded_01"
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "UPLOADING"
    )
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")
    assert not many(engine, "SELECT id FROM tiktok_post_id WHERE publication_id=:p", p=pub)
    assert fake.counts("POST", "/v2/posts") == 1


def test_poll_not_due_makes_no_get(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    run(engine, storage, fake, T0)
    assert fake.counts("GET", "/v2/jobs/job_post_post_example_01") == 0
    assert run(engine, storage, fake, T0 + timedelta(seconds=5)) == 0
    assert fake.counts("GET", "/v2/jobs/job_post_post_example_01") == 0
    assert fake.counts("GET", "/v2/posts/post_example_01") == 0
    assert (
        one(engine, "SELECT state FROM tiktok_attempt WHERE publication_id=:p", p=pub).state
        == "PROCESSING"
    )


def test_artifact_hash_change_after_upload_stops_before_create(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    fake.crash[("POST", "/v2/posts/validations")] = "before"
    with pytest.raises(KeyboardInterrupt):
        run(engine, storage, fake, T0)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE artifact SET sha256 = :s WHERE id = (SELECT artifact_id FROM publication WHERE id = :p)"
            ),
            {"s": "f" * 64, "p": pub},
        )
    run(engine, storage, fake, T0 + timedelta(minutes=6))
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "FAILED" and gen.error_code == "tiktok.file_changed"
    assert fake.counts("POST", "/v2/posts") == 0
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")


def test_cancelled_schedule_stops_without_create(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM publication_plan WHERE publication_id=:p"), {"p": pub})
    fake = FakeZernio()
    assert run(engine, storage, fake, T0) == 0
    assert fake.calls == []
    assert fake.counts("POST", "/v2/posts") == 0
    assert not many(engine, "SELECT id FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert not many(engine, "SELECT id FROM zernio_upload WHERE publication_id=:p", p=pub)
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")


def test_lease_held_by_other_owner_blocks_poll_and_publish(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    run(engine, storage, fake, T0)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE tiktok_attempt SET lease_until=:l WHERE publication_id=:p"),
            {"l": T0 + timedelta(hours=1), "p": pub},
        )
    gets_before = fake.counts("GET", "/v2/posts/post_example_01")
    assert run(engine, storage, fake, T0 + timedelta(seconds=40)) == 0
    assert fake.counts("GET", "/v2/posts/post_example_01") == gets_before
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "UPLOADING"
    )
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")
    assert fake.counts("POST", "/v2/posts") == 1
    # After the lease expires, the new owner finishes once.
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE tiktok_attempt SET lease_until=:l WHERE publication_id=:p"),
            {"l": T0, "p": pub},
        )
    run(engine, storage, fake, T0 + timedelta(seconds=45))
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "PUBLISHED"
    )
    assert fake.counts("POST", "/v2/posts") == 1
    assert len(many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")) == 1


def test_provider_switch_after_approval_stops_without_create(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE publication_plan SET target_plan = jsonb_set(target_plan, '{provider}', '\"native\"') WHERE publication_id=:p"
            ),
            {"p": pub},
        )
    fake = FakeZernio()
    run(engine, storage, fake, T0)
    assert fake.counts("POST", "/v2/posts") == 0
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "FAILED" and gen.error_code == "zernio.provider_changed"
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")


def test_active_manual_export_blocks_zernio_without_fallback(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    row = one(engine, "SELECT artifact_id, destination FROM publication WHERE id=:p", p=pub)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO tiktok_manual_export "
                "(artifact_id, destination_id, sha256, state, created_by) "
                "VALUES (:a, :d, :s, 'AWAITING', 'test-owner')"
            ),
            {"a": row.artifact_id, "d": row.destination, "s": "b" * 64},
        )
    fake = FakeZernio()
    run(engine, storage, fake, T0)
    assert fake.calls == []
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert gen.state == "FAILED" and gen.error_code == "tiktok.manual_export"
    assert not many(
        engine,
        "SELECT id FROM tiktok_attempt WHERE publication_id=:p AND share_id IS NOT NULL",
        p=pub,
    )
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")


def test_draft_mode_blocks_all_io(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE tiktok_snapshot DISABLE TRIGGER USER"))
        conn.execute(
            text("UPDATE tiktok_snapshot SET mode='draft' WHERE publication_id=:p"), {"p": pub}
        )
        conn.execute(text("ALTER TABLE tiktok_snapshot ENABLE TRIGGER USER"))
        conn.execute(
            text("UPDATE tiktok_attempt SET mode='draft' WHERE publication_id=:p"), {"p": pub}
        )
    fake = FakeZernio()
    run(engine, storage, fake, T0)
    assert fake.calls == [] and not fake.puts
    assert (
        one(engine, "SELECT state FROM tiktok_attempt WHERE publication_id=:p", p=pub).state
        == "FAILED"
    )
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")


def test_two_zernio_destinations_still_single_create_per_publication(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    dest = one(
        engine,
        "SELECT account_id FROM publishing_destination WHERE id = (SELECT destination FROM publication WHERE id=:p)",
        p=pub,
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publishing_destination (id, platform, brand_id, label, enabled, account_id) "
                "VALUES ('tiktok-brand2', 'tiktok', 'brand_other', 'TikTok Other', true, :a)"
            ),
            {"a": dest.account_id},
        )
    bind_zernio(
        engine,
        destination="tiktok-brand2",
        brand="brand_other",
        profile="prof_other",
        account="acc_other",
    )
    fake = FakeZernio()
    run(engine, storage, fake, T0)
    assert fake.counts("POST", "/v2/posts") == 1
    assert len(many(engine, "SELECT id FROM tiktok_attempt WHERE publication_id=:p", p=pub)) == 1
    assert len(many(engine, "SELECT id FROM zernio_upload WHERE publication_id=:p", p=pub)) == 1
    run(engine, storage, fake, T0 + timedelta(seconds=20))
    assert fake.counts("POST", "/v2/posts") == 1
    assert len(many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")) == 1


@pytest.mark.parametrize("conflict", ["job", "post", "hold", "partial", "deferral", "duplicate"])
def test_contradictory_evidence_never_publishes(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes, conflict: str
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    run(engine, storage, fake, T0)
    if conflict == "job":
        fake.job["id"] = "other"
    elif conflict == "post":
        fake.post["id"] = "other"
    elif conflict == "partial":
        fake.post["status"] = "partial"
    elif conflict == "duplicate":
        fake.post["platforms"] *= 2
    else:
        fake.post["platforms"][0][conflict] = {"reason": "pending"}
    run(engine, storage, fake, T0 + timedelta(seconds=20))
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        != "PUBLISHED"
    )
    assert not many(engine, "SELECT id FROM audit_event WHERE action='publication.published'")


@pytest.mark.parametrize("revoke", ["lease", "switch"])
def test_revocation_during_put_blocks_complete(
    api: TestClient, engine: Engine, storage: Any, mp4_bytes: bytes, revoke: str
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)

    class Revoker(FakeZernio):
        def put(self, request: httpx.Request) -> httpx.Response:
            with engine.begin() as conn:
                if revoke == "lease":
                    conn.execute(
                        text(
                            "UPDATE tiktok_attempt SET lease_until=:future WHERE publication_id=:p"
                        ),
                        {"future": T0 + timedelta(hours=1), "p": pub},
                    )
                else:
                    credentials.store_zernio_key(conn, VAULT, SECRET + "_rotated", actor=OWNER)
            return super().put(request)

    fake = Revoker()
    run(engine, storage, fake, T0)
    assert len(fake.puts) == 1
    assert fake.counts("POST", "/v2/media/uploads/upload_example_01/complete") == 0
    assert fake.counts("POST", "/v2/posts") == 0
    if revoke == "lease":
        assert (
            one(engine, "SELECT state FROM zernio_upload WHERE publication_id=:p", p=pub).state
            == "UPLOAD_PUT_AMBIGUOUS"
        )


def _schedule(engine: Engine, pub: Any, when: datetime) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE publication_plan SET publish_at = :t WHERE publication_id = :p"),
            {"t": when, "p": pub},
        )


@pytest.mark.parametrize(
    ("scheduled", "problem"),
    [
        (None, "approval.stale"),
        (T0 - timedelta(minutes=1), None),
        (T0 - timedelta(hours=25), "publish.schedule_passed"),
    ],
    ids=["unscheduled", "on-time", "too-late"],
)
def test_old_approval_is_judged_by_the_scheduled_time(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
    monkeypatch: pytest.MonkeyPatch,
    scheduled: datetime | None,
    problem: str | None,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    if scheduled is not None:
        _schedule(engine, pub, scheduled)
    monkeypatch.setattr(zernio_publishing.publication, "APPROVAL_TTL", timedelta(0))
    fake = FakeZernio()
    run(engine, storage, fake, T0)
    attempt = one(engine, "SELECT * FROM publication_attempt WHERE publication_id=:p", p=pub)
    assert attempt.error_code == problem
    assert attempt.state == ("FAILED" if problem else "UPLOADING")
    assert fake.counts("POST", "/v2/posts") == (0 if problem else 1)
    if problem:
        assert fake.calls == []


def _change_binding(engine: Engine, change: str) -> None:
    if change == "swap":
        bind_zernio(
            engine,
            profile="prof_branch_b",
            account="acc_tiktok_branch_b",
            connection="conn_branch_b",
        )
    else:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM zernio_binding WHERE destination_id = 'tiktok'"))


def _reach_stage(
    engine: Engine,
    storage: Any,
    pub: Any,
    stage: str,
) -> tuple[FakeZernio, datetime]:
    """Drive a publication to the stage and return the fake and the next due time.

    Stages: ``scheduled`` (waiting for publish_at), ``retry`` (pre-intent upload retry),
    ``processing`` (remote post accepted, polling due).
    """
    fake = FakeZernio()
    if stage == "scheduled":
        due = T0 + timedelta(seconds=90)
        _schedule(engine, pub, due)
        assert run(engine, storage, fake, T0) == 0
        assert fake.calls == []
        assert not many(engine, "SELECT id FROM tiktok_attempt WHERE publication_id=:p", p=pub)
        assert not many(engine, "SELECT id FROM publication_attempt WHERE publication_id=:p", p=pub)
        return fake, due + timedelta(seconds=5)
    if stage == "retry":
        fake.put_failure = True
    assert run(engine, storage, fake, T0) == 1
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    if stage == "retry":
        assert gen.state == "UPLOADING" and gen.intent_at is None
        assert fake.counts("POST", "/v2/posts") == 0
    else:
        assert gen.state == "PROCESSING" and gen.share_id == "post_example_01"
        assert gen.intent_at is not None
        assert fake.counts("POST", "/v2/posts") == 1
        assert fake.counts("GET", "/v2/jobs/job_post_post_example_01") == 0
    assert gen.next_check_at is not None
    return fake, gen.next_check_at + timedelta(seconds=5)


def _assert_binding_stopped(engine: Engine, pub: Any, stage: str) -> None:
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    agg = one(engine, "SELECT * FROM publication_attempt WHERE publication_id=:p", p=pub)
    failed = many(
        engine,
        "SELECT * FROM audit_event WHERE action='publication.failed' AND entity_id=:e ORDER BY id",
        e=str(pub),
    )
    uncertain = many(
        engine,
        "SELECT * FROM audit_event WHERE action='publication.uncertain' "
        "AND entity_id=:e ORDER BY id",
        e=str(pub),
    )
    if stage == "processing":
        assert (gen.state, gen.status_uncertain, gen.reconcile_required) == (
            "UNCERTAIN",
            True,
            True,
        )
        assert gen.uncertainty_reason == "zernio.binding_changed"
        assert gen.share_id == "post_example_01" and gen.generation == 1
        assert gen.idempotency_key and gen.intent_at is not None
        assert gen.lease_until is None and gen.next_check_at is None
        assert gen.account_remote_id == "acc_tiktok_example"
        assert agg.state == "UNCERTAIN"
        assert failed == []
        assert len(uncertain) == 1
        assert uncertain[0].after["reason"] == "zernio.binding_changed"
        assert uncertain[0].after["post_id"] == "post_example_01"
    else:
        assert (gen.state, gen.error_code) == ("FAILED", "zernio.binding_changed")
        assert gen.lease_until is None and gen.next_check_at is None and gen.intent_at is None
        assert gen.account_remote_id == "acc_tiktok_example"
        assert (agg.state, agg.error_code) == ("FAILED", "zernio.binding_changed")
        assert agg.next_attempt_at is None
        assert len(failed) == 1
        assert failed[0].after["error_code"] == "zernio.binding_changed"
        assert uncertain == []


@pytest.mark.parametrize("change", ["swap", "delete"])
@pytest.mark.parametrize("stage", ["scheduled", "retry", "processing"])
def test_binding_change_stops_claimed_work_before_any_io(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
    change: str,
    stage: str,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake, wake = _reach_stage(engine, storage, pub, stage)
    before = len(fake.calls)
    puts = len(fake.puts)
    _change_binding(engine, change)

    # Two passes: the claimed row is stopped locally and later passes do no work or I/O.
    assert run(engine, storage, fake, wake) == 1
    assert run(engine, storage, fake, wake + timedelta(seconds=70)) == 0
    assert fake.calls[before:] == []
    assert len(fake.puts) == puts
    assert fake.counts("POST", "/v2/posts") == (1 if stage == "processing" else 0)
    _assert_binding_stopped(engine, pub, stage)


@pytest.mark.parametrize("change", ["swap", "delete"])
@pytest.mark.parametrize("stage", ["scheduled", "retry", "processing"])
def test_binding_change_after_restart_does_no_io(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
    fresh_database_url: str,
    tmp_path: Path,
    change: str,
    stage: str,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake, wake = _reach_stage(engine, storage, pub, stage)
    before = len(fake.calls)
    puts = len(fake.puts)
    _change_binding(engine, change)
    env = os.environ.copy()
    env["VE_PUBLISHING_ENABLED"] = "true"
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT / "services" / name / "src") for name in ("api", "orchestrator")]
        + [str(ROOT / "packages" / name / "src") for name in ("contracts", "persistence", "shared")]
        + [env.get("PYTHONPATH", "")]
    )
    for index, offset in enumerate((timedelta(0), timedelta(seconds=70))):
        log = tmp_path / f"pass{index}.jsonl"
        result = subprocess.run(
            [
                sys.executable,
                str(CHILD),
                "--database-url",
                fresh_database_url,
                "--storage-dir",
                str(storage.dir),
                "--vault-key",
                KEY.get_secret_value(),
                "--log",
                str(log),
                "--now",
                (wake + offset).isoformat(),
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=90,
        )
        assert result.returncode == 0, result.stderr
        assert log.read_text() == "", log.read_text()
    assert fake.calls[before:] == []
    assert len(fake.puts) == puts
    assert fake.counts("POST", "/v2/posts") == (1 if stage == "processing" else 0)
    _assert_binding_stopped(engine, pub, stage)


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [
        ("binding", "zernio.binding_changed"),
        ("credential", "zernio.authorization_changed"),
    ],
)
def test_poll_stops_before_second_get_when_identity_or_key_changes(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
    mutation: str,
    reason: str,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    sender = FakeZernio()
    assert run(engine, storage, sender, T0) == 1
    assert sender.counts("POST", "/v2/posts") == 1

    class Mutator(FakeZernio):
        def _dispatch(self, request: httpx.Request, key: tuple[str, str]) -> httpx.Response:
            response = super()._dispatch(request, key)
            if request.url.path == "/v2/jobs/job_post_post_example_01":
                if mutation == "binding":
                    _change_binding(engine, "swap")
                else:
                    with engine.begin() as conn:
                        credentials.store_zernio_key(conn, VAULT, SECRET + "_rotated", actor=OWNER)
            return response

    fake = Mutator()
    assert run(engine, storage, fake, T0 + timedelta(seconds=20)) == 1
    assert fake.counts("GET", "/v2/jobs/job_post_post_example_01") == 1
    assert fake.counts("GET", "/v2/posts/post_example_01") == 0
    assert fake.counts("POST", "/v2/posts") == 0
    gen = one(engine, "SELECT * FROM tiktok_attempt WHERE publication_id=:p", p=pub)
    assert (gen.state, gen.status_uncertain, gen.reconcile_required) == ("UNCERTAIN", True, True)
    assert gen.uncertainty_reason == reason
    assert gen.share_id == "post_example_01" and gen.generation == 1 and gen.idempotency_key
    assert gen.lease_until is None and gen.next_check_at is None
    agg = one(engine, "SELECT * FROM publication_attempt WHERE publication_id=:p", p=pub)
    assert agg.state == "UNCERTAIN"


def test_after_create_followup_pass_polls_read_only(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
) -> None:
    pub = setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    assert run(engine, storage, fake, T0) == 1
    assert fake.counts("POST", "/v2/posts") == 1
    before = len(fake.calls)
    assert run(engine, storage, fake, T0 + timedelta(seconds=20)) == 1
    extra = fake.calls[before:]
    assert extra and all(method == "GET" for method, _ in extra), extra
    assert ("GET", "/v2/jobs/job_post_post_example_01") in extra
    assert ("GET", "/v2/posts/post_example_01") in extra
    assert fake.counts("POST", "/v2/posts") == 1
    assert len(fake.puts) == 1
    assert (
        one(engine, "SELECT state FROM tiktok_attempt WHERE publication_id=:p", p=pub).state
        == "PUBLISHED"
    )
    assert (
        one(engine, "SELECT state FROM publication_attempt WHERE publication_id=:p", p=pub).state
        == "PUBLISHED"
    )


@pytest.mark.parametrize("stage", ["before_send", "due_poll"])
def test_global_publishing_off_blocks_all_io(
    api: TestClient,
    engine: Engine,
    storage: Any,
    mp4_bytes: bytes,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
) -> None:
    setup(api, engine, storage, mp4_bytes)
    fake = FakeZernio()
    if stage == "due_poll":
        assert run(engine, storage, fake, T0) == 1
        assert fake.counts("POST", "/v2/posts") == 1
    before = len(fake.calls)
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "false")
    assert run(engine, storage, fake, T0 + timedelta(seconds=20)) == 0
    assert len(fake.calls) == before


@pytest.mark.ffmpeg
def test_static_tiktok_fixture_meets_pilot_probe() -> None:
    source = Path(__file__).resolve().parents[1] / "fixtures" / "media"
    probe = REAL_PROBE(source / "tiktok-1080x1920-30fps-4s.mp4")
    assert (probe.width, probe.height, probe.fps, probe.audio_codec) == (1080, 1920, 30, "aac")
    assert probe.size_bytes <= tiktok_export.PILOT_MAX_BYTES
