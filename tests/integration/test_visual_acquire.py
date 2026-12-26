"""Acquisition F01/F02 on the existing visual asset job lifecycle.

One acquisition is one ``visual_asset_job`` row (kind ``acquire``); the checkpoint and budget live
in ``result`` and the step log is the audit trail. These tests run the real coordinator claim,
fence and audit against PostgreSQL, with the model call replaced by a deterministic fake (no
router, no cost). The router client has its own unit test.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from test_owner_api import _register_owner_session, _settings

from ve_api.app import create_app
from ve_api.visual_assets import acquisition, adaptation, discovery, jobs
from ve_api.visual_assets.imports import Deps
from ve_api.visual_assets.router_client import ModelReply, RouterError
from ve_api.visual_assets.settings import VisualAssetSettings
from ve_artifacts import FilesystemStore
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence import audit

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC)
ACTOR = audit.Actor("user", "owner-1")
PAGE_URL = "https://example.test/style?token=secret"
IMAGE_URL = "https://example.test/cover.png"
STYLE_URL = "https://example.test/pack.json"
IMAGE_ID = discovery._stable_id(IMAGE_URL, None)
STYLE_ID = discovery._stable_id(STYLE_URL, None)
PAGE = (
    b"<html><head><title>Kit</title></head><body>"
    b"<p>Released under CC0 1.0</p>"
    b'<img src="cover.png">'
    b'<a href="pack.json">style pack</a>'
    b"</body></html>"
)


def _png(color: tuple[int, int, int] = (200, 120, 40)) -> bytes:
    import io as _io

    from PIL import Image

    out = _io.BytesIO()
    Image.new("RGB", (64, 64), color).save(out, format="PNG")
    return out.getvalue()


IMAGE = _png()
STYLE_DOC = json.dumps({"name": "cut-paper", "license": "CC0-1.0"}).encode()


def fetcher(mapping: dict[str, tuple[bytes, str]] | None = None):
    """A discovery fetcher: the page, its links, and nothing else."""
    pages = {
        PAGE_URL: (PAGE, "text/html"),
        "https://example.test/style": (PAGE, "text/html"),
        IMAGE_URL: (IMAGE, "image/png"),
        STYLE_URL: (STYLE_DOC, "application/json"),
    }
    pages.update(mapping or {})

    def get(url: str, **_: Any):
        from ve_api.visual_assets.fetch import Document, DownloadError

        if url not in pages:
            raise DownloadError("visual.url_unreachable", f"not mapped: {url}")
        body, content_type = pages[url]
        return Document(body=body, final_url=url, content_type=content_type, etag='"e1"')

    return get


BODY = acquisition.AcquireCreate(url=PAGE_URL, brief="torn paper editorial style")
OUTPUTS = {
    "pick_resource": {"source_id": IMAGE_ID, "reason": "paper and print"},
    "map_style": {"style": "cut-paper", "parameters": {"ground": "sand", "layers": 5}},
    "write_metadata": {
        "name": "Cut paper",
        "description": "Torn paper layers",
        "tags": ["paper"],
        "license_id": "CC0-1.0",
    },
}


@dataclass(frozen=True)
class Lab:
    engine: Engine
    settings: VisualAssetSettings
    client: TestClient
    store: Any
    storage: StorageSettings


ORIGIN = "https://lan.internal:8443"
HEADERS = {"Origin": ORIGIN, "X-CSRF-Token": "owner-csrf"}


@pytest.fixture
def lab(monkeypatch: pytest.MonkeyPatch, fresh_database_url: str, engine: Engine) -> Iterator[Lab]:
    monkeypatch.setenv("VE_VISUAL_RESOURCE_GATE", "permissive")
    monkeypatch.setenv("VE_VISUAL_JOBS_ENABLED", "0")
    monkeypatch.setenv("VE_VISUAL_ACQUIRE_ENABLED", "0")
    store = FilesystemStore(Path(tempfile.mkdtemp(prefix="acquire-test-")) / "store")
    store.initialize()
    app = create_app(_settings(fresh_database_url), StorageSettings(dir=store.root))
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        _register_owner_session(engine, "owner-token", "owner-csrf")
        client.cookies.set("ve_owner_session", "owner-token", domain="lan.internal", path="/")
        client.cookies.set("ve_owner_csrf", "owner-csrf", domain="lan.internal", path="/")
        yield Lab(
            engine=engine,
            settings=app.state.visual,
            client=client,
            store=store,
            storage=StorageSettings(dir=store.root),
        )


def _create(
    lab: Lab,
    *,
    key: str | None = "k1",
    body: acquisition.AcquireCreate | None = None,
    settings: VisualAssetSettings | None = None,
) -> tuple[UUID, bool]:
    with lab.engine.begin() as conn:
        return acquisition.create_acquisition(
            conn,
            body=body or BODY,
            client_key=key,
            actor=ACTOR,
            now=NOW,
            settings=settings or lab.settings,
        )


def _claim(lab: Lab, now: datetime = NOW) -> jobs.Claim:
    with lab.engine.begin() as conn:
        claims = jobs._claimed(conn, now, 5, lab.settings)
    acquire = [claim for claim in claims if claim.kind == "acquire"]
    assert acquire, "expected a claimable acquisition job"
    return acquire[0]


class FakeCaller:
    def __init__(
        self, outputs: dict[str, dict[str, Any]] | None = None, *, fail: str | None = None
    ) -> None:
        self.calls: list[str] = []
        self.outputs = outputs or OUTPUTS
        self.fail = fail

    def __call__(self, step: str, payload: dict[str, Any], limits: Any, budget: Any) -> ModelReply:
        self.calls.append(step)
        if self.fail == step:
            raise RouterError("acquire.router_timeout", "slow")
        return ModelReply(
            data=dict(self.outputs[step]),
            usage={
                "reported": True,
                "prompt_tokens": 100,
                "completion_tokens": 50,
                "total_tokens": 150,
            },
            model="fake-model",
            attempts=1,
            wall_seconds=0.01,
        )


def _run(
    lab: Lab, caller: FakeCaller, claim: jobs.Claim, *, fetch: Any = None
) -> acquisition.StepOutcome:
    deps = Deps(
        engine=lab.engine,
        store=lab.store,
        storage=lab.storage,
        settings=lab.settings,
        acquire_router=caller,
        acquire_fetch=fetch or fetcher(),
    )
    return acquisition.advance(deps, claim, ACTOR, NOW)


def _row(lab: Lab, job_id: UUID) -> Any:
    with lab.engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT status, reason, result, params, fingerprint "
                "FROM visual_asset_job WHERE id = :id"
            ),
            {"id": job_id},
        ).one()


def test_creating_an_acquisition_binds_the_key_to_owner_and_canonical_request(lab: Lab) -> None:
    job_id, created = _create(lab)
    assert created is True
    again, created_again = _create(lab)
    assert created_again is False and again == job_id
    changed = acquisition.AcquireCreate(url="https://example.test/other", brief="another")
    with pytest.raises(Exception) as caught:
        _create(lab, key="k1", body=changed)
    assert getattr(caught.value, "code", None) == "visual.acquire.idempotency_conflict"
    row = _row(lab, job_id)
    assert row.fingerprint is not None
    assert row.params["limits"]["max_tokens"] == lab.settings.acquire_max_tokens
    assert "token=secret" not in json.dumps(row.params)


def test_three_steps_run_once_and_checkpoint_in_the_job(lab: Lab) -> None:
    job_id, _ = _create(lab)
    caller = FakeCaller()
    outcome = _run(lab, caller, _claim(lab))
    assert outcome.status == "succeeded", outcome
    assert caller.calls == list(acquisition.MODEL_STEPS)
    row = _row(lab, job_id)
    assert row.status == "succeeded"
    result = row.result
    assert set(result["steps"]) == set(acquisition.STEPS)
    assert result["budget"]["tokens_used"] == 450
    assert result["budget"]["tokens_estimated"] is False
    with lab.engine.connect() as conn:
        actions = [
            row.action
            for row in conn.execute(
                text(
                    "SELECT action FROM audit_event WHERE entity_type = 'visual_asset_job' "
                    "AND entity_id = CAST(:id AS text) ORDER BY occurred_at"
                ),
                {"id": job_id},
            )
        ]
    assert actions.count("visual_asset.acquire.step.started") == 3
    assert actions.count("visual_asset.acquire.step.completed") == 3
    assert actions[-1] == "visual_asset.acquire.succeeded"


def test_a_restart_resumes_from_the_committed_checkpoint_without_repeating_a_step(lab: Lab) -> None:
    job_id, _ = _create(lab)
    claim = _claim(lab)

    class Crash(FakeCaller):
        def __call__(self, step, payload, limits, budget):
            if step == "map_style":
                raise RuntimeError("process died")
            return super().__call__(step, payload, limits, budget)

    with pytest.raises(RuntimeError):
        _run(lab, Crash(), claim)
    stored = _row(lab, job_id)
    assert stored.result["steps"]["pick_resource"]["status"] == "done"
    # The attempt is still inside its lease: another tick must not claim it yet.
    with lab.engine.begin() as conn:
        assert jobs._claimed(conn, NOW + timedelta(seconds=30), 1, lab.settings) == []
        conn.execute(
            text("UPDATE visual_asset_job SET lease_expires_at = :past WHERE id = :id"),
            {"past": NOW - timedelta(seconds=1), "id": job_id},
        )
    resumed = _claim(lab, NOW + timedelta(seconds=31))
    assert resumed.result["steps"]["pick_resource"]["status"] == "done"
    caller = FakeCaller()
    outcome = _run(lab, caller, resumed)
    assert outcome.status == "succeeded"
    assert caller.calls == ["map_style", "write_metadata"]
    row = _row(lab, job_id)
    assert row.status == "succeeded"
    assert row.result["budget"]["tokens_used"] == 450
    assert row.result["steps"]["pick_resource"]["idempotency_key"].startswith(str(job_id))


def test_a_stale_generation_cannot_write_or_call_a_model(lab: Lab) -> None:
    job_id, _ = _create(lab)
    claim = _claim(lab)
    with lab.engine.begin() as conn:
        conn.execute(
            text("UPDATE visual_asset_job SET generation = generation + 1 WHERE id = :id"),
            {"id": job_id},
        )
    caller = FakeCaller()
    outcome = _run(lab, caller, claim)
    assert outcome.code == "acquire.lease_lost"
    assert caller.calls == []
    assert _row(lab, job_id).status == "running"


def test_a_transient_router_error_is_marked_retryable(lab: Lab) -> None:
    _create(lab)
    caller = FakeCaller(fail="pick_resource")
    outcome = _run(lab, caller, _claim(lab))
    assert outcome.status == "failed"
    assert outcome.code == "acquire.router_timeout"
    assert {"acquire.router_timeout", "acquire.router_unreachable"} <= jobs.RETRYABLE


def test_the_token_budget_stops_before_a_call_and_needs_action(lab: Lab) -> None:
    small = acquisition.AcquireCreate(
        url="https://example.test/style",
        brief="x" * 3000,
        limits=acquisition.AcquireLimits(max_tokens=1000, max_active_seconds=900),
    )
    _create(lab, key="small", body=small)
    caller = FakeCaller()
    outcome = _run(lab, caller, _claim(lab))
    assert outcome.status == "needs_action"
    assert outcome.code == "acquire.budget_exhausted"
    assert caller.calls == []
    assert outcome.detail and outcome.detail["budget"] == "max_tokens"


def test_unreported_usage_is_charged_as_the_reservation_not_zero(lab: Lab) -> None:
    job_id, _ = _create(lab)

    class Silent(FakeCaller):
        def __call__(self, step, payload, limits, budget):
            reply = super().__call__(step, payload, limits, budget)
            return ModelReply(
                data=reply.data,
                usage={"reported": False},
                model=reply.model,
                attempts=reply.attempts,
                wall_seconds=reply.wall_seconds,
            )

    outcome = _run(lab, Silent(), _claim(lab))
    assert outcome.status == "succeeded"
    result = _row(lab, job_id).result
    assert result["budget"]["tokens_estimated"] is True
    assert result["budget"]["tokens_used"] > 0


def test_a_running_job_with_a_live_lease_is_not_claimed_by_a_second_coordinator(lab: Lab) -> None:
    job_id, _ = _create(lab)
    first = _claim(lab)
    assert first.id == job_id
    with lab.engine.begin() as conn:
        assert jobs._claimed(conn, NOW + timedelta(seconds=10), 5, lab.settings) == []


def test_disabled_acquisition_needs_action_with_an_explicit_reason(lab: Lab) -> None:
    job_id, _ = _create(lab)
    deps = Deps(
        engine=lab.engine,
        store=lab.store,
        storage=lab.storage,
        acquire_fetch=fetcher(),
        settings=lab.settings,
        acquire_router=FakeCaller(),
    )
    with lab.engine.begin() as conn:
        conn.execute(
            text("UPDATE visual_asset_job SET next_attempt_at = now() WHERE id = :id"),
            {"id": job_id},
        )
    assert jobs.tick(deps) == 1
    row = _row(lab, job_id)
    assert row.status == "needs_action"
    assert row.reason == "acquire.disabled"


def test_acquisition_without_a_router_stops_once_with_the_reason(lab: Lab) -> None:
    job_id, _ = _create(lab)
    deps = Deps(
        engine=lab.engine,
        store=lab.store,
        storage=lab.storage,
        acquire_fetch=fetcher(),
        settings=lab.settings.model_copy(update={"acquire_enabled": True}),
    )
    with lab.engine.begin() as conn:
        conn.execute(
            text("UPDATE visual_asset_job SET next_attempt_at = now() WHERE id = :id"),
            {"id": job_id},
        )
    assert jobs.tick(deps) == 1
    row = _row(lab, job_id)
    assert (row.status, row.reason) == ("needs_action", "acquire.router_unconfigured")
    assert "Settings" in row.result["error"]["detail"]["next_action"]
    assert jobs.tick(deps) == 0


def test_the_owner_api_requires_a_principal_and_replays_an_idempotent_create(lab: Lab) -> None:
    path = "/v1/owner/visual-assets/acquisitions"
    body = {"url": "https://example.test/style", "brief": "torn paper"}
    with TestClient(lab.client.app, base_url=ORIGIN) as anonymous:
        assert anonymous.post(path, json=body, headers=HEADERS).status_code in (401, 403)
    first = lab.client.post(path, json=body, headers={**HEADERS, "Idempotency-Key": "api-1"})
    assert first.status_code == 202, first.text
    again = lab.client.post(path, json=body, headers={**HEADERS, "Idempotency-Key": "api-1"})
    assert again.status_code == 202
    assert again.json()["id"] == first.json()["id"]
    detail = lab.client.get(f"{path}/{first.json()['id']}", headers=HEADERS)
    assert detail.status_code == 200
    assert detail.json()["status"] == "queued"
    events = lab.client.get(f"{path}/{first.json()['id']}/events", headers=HEADERS)
    assert events.status_code == 200
    assert events.json()[0]["action"] == "visual_asset.acquire.created"
    listing = lab.client.get(path, headers=HEADERS)
    assert listing.status_code == 200, listing.text
    assert listing.json()["items"][0]["id"] == first.json()["id"]
    paused = lab.client.post(f"{path}/{first.json()['id']}/pause", headers=HEADERS)
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"


def test_the_skill_index_is_selected_as_data_and_recorded_in_the_result(
    lab: Lab, tmp_path: Path
) -> None:
    import hashlib

    content = tmp_path / "skills"
    directory = content / "paper-print"
    directory.mkdir(parents=True)
    raw = (
        "---\nname: paper-print\ndescription: torn paper and print\n"
        "tags: [paper, editorial]\n---\n# Paper\nSteps.\n"
    )
    (directory / "SKILL.md").write_text(raw)
    provenance = tmp_path / "provenance.json"
    provenance.write_text(
        json.dumps(
            {
                "files": {
                    "content/.claude/skills/paper-print/SKILL.md": hashlib.sha256(
                        raw.encode()
                    ).hexdigest()
                }
            }
        )
    )
    settings = lab.settings.model_copy(
        update={"acquire_skills_dir": str(content), "acquire_provenance_path": str(provenance)}
    )
    _create(lab)
    claim = _claim(lab)
    payloads: list[dict[str, Any]] = []

    class Capture(FakeCaller):
        def __call__(self, step, payload, limits, budget):
            payloads.append(dict(payload))
            return super().__call__(step, payload, limits, budget)

    deps = Deps(
        engine=lab.engine,
        store=lab.store,
        storage=lab.storage,
        acquire_fetch=fetcher(),
        settings=settings,
        acquire_router=Capture(),
    )
    outcome = acquisition.advance(deps, claim, ACTOR, NOW)
    assert outcome.status == "succeeded"
    job_id = claim.id
    skill = _row(lab, job_id).result["skill"]
    assert skill["status"] == "ready"
    assert skill["selected"]["name"] == "paper-print"
    assert skill["selected"]["digest"] is not None
    map_payload = next(p for p in payloads if "parameter_schema" in p)
    assert map_payload["skill"][0]["name"] == "paper-print"


def test_the_real_router_caller_runs_through_the_coordinator(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ve_api.visual_assets import router_client
    from ve_api.visual_assets.router_client import RouterTarget

    seen: list[str] = []

    def fake_complete(target: Any, *, step: str, **kwargs: Any) -> ModelReply:
        seen.append(step)
        return ModelReply(
            data=OUTPUTS[step],
            usage={"reported": True, "total_tokens": 10},
            model=target.model,
            attempts=1,
            wall_seconds=0.01,
        )

    monkeypatch.setattr(router_client, "complete_json", fake_complete)
    monkeypatch.setattr(
        acquisition,
        "default_router",
        lambda conn, vault, settings: RouterTarget(
            base_url="http://9router/v1", model="free/model:free", api_key="k"
        ),
    )
    settings = lab.settings.model_copy(update={"acquire_enabled": True})
    job_id, _ = _create(lab, settings=settings)
    deps = Deps(
        engine=lab.engine,
        store=lab.store,
        storage=lab.storage,
        acquire_fetch=fetcher(),
        settings=settings,
    )
    with lab.engine.begin() as conn:
        conn.execute(
            text("UPDATE visual_asset_job SET next_attempt_at = now() WHERE id = :id"),
            {"id": job_id},
        )
    assert jobs.tick(deps) == 1
    row = _row(lab, job_id)
    assert row.status == "succeeded", row.reason
    assert seen == list(acquisition.MODEL_STEPS)


def test_the_coordinator_passes_settings_to_the_skill_index_and_selection(
    lab: Lab, tmp_path: Path
) -> None:
    import hashlib

    content = tmp_path / "skills"
    directory = content / "paper-print"
    directory.mkdir(parents=True)
    raw = (
        "---\nname: paper-print\ndescription: torn paper and print\n"
        "tags: [paper, editorial]\nallowed-tools: [read_selected_resource]\n---\n# Paper\n"
    )
    (directory / "SKILL.md").write_text(raw)
    provenance = tmp_path / "provenance.json"
    provenance.write_text(
        json.dumps(
            {
                "files": {
                    "content/.claude/skills/paper-print/SKILL.md": hashlib.sha256(
                        raw.encode()
                    ).hexdigest()
                }
            }
        )
    )
    settings = lab.settings.model_copy(
        update={
            "acquire_enabled": True,
            "acquire_skills_dir": str(content),
            "acquire_provenance_path": str(provenance),
        }
    )
    job_id, _ = _create(lab)
    deps = Deps(
        engine=lab.engine,
        store=lab.store,
        storage=lab.storage,
        acquire_fetch=fetcher(),
        settings=settings,
        acquire_router=FakeCaller(),
    )
    with lab.engine.begin() as conn:
        conn.execute(
            text("UPDATE visual_asset_job SET next_attempt_at = now() WHERE id = :id"),
            {"id": job_id},
        )
    assert jobs.tick(deps) == 1
    row = _row(lab, job_id)
    assert row.status == "succeeded"
    skill = row.result["skill"]
    assert skill["status"] == "ready"
    assert skill["selected"]["name"] == "paper-print"
    assert skill["selected"]["digest"] is not None


def test_a_schema_refusal_retries_once_per_step_and_does_not_loop(lab: Lab) -> None:
    job_id, _ = _create(lab)

    class Refuse(FakeCaller):
        def __call__(self, step, payload, limits, budget):
            self.calls.append(step)
            raise RouterError(
                "acquire.output_schema", "bad answer", attempts=int(budget.get("max_attempts", 2))
            )

    caller = Refuse()
    outcome = _run(lab, caller, _claim(lab))
    assert outcome.status == "needs_action"
    assert outcome.code == "acquire.output_schema"
    assert caller.calls == ["pick_resource"]
    result = _row(lab, job_id).result
    assert result["budget"]["corrections"] == 1


def test_a_lease_lost_at_the_write_is_fenced_on_the_real_clock(lab: Lab) -> None:
    job_id, _ = _create(lab)
    claim = _claim(lab)
    with lab.engine.begin() as conn:
        conn.execute(
            text("UPDATE visual_asset_job SET lease_expires_at = :past WHERE id = :id"),
            {"past": datetime.now(UTC) - timedelta(seconds=1), "id": job_id},
        )
    caller = FakeCaller()
    outcome = _run(lab, caller, claim)
    assert outcome.code == "acquire.lease_lost"
    assert caller.calls == []


def test_acquire_settings_and_credential_are_owner_managed(lab: Lab) -> None:
    path = "/v1/owner/managed-settings"
    listed = lab.client.get(path, headers=HEADERS)
    assert listed.status_code == 200
    keys = {item["key"] for item in listed.json()}
    assert {
        "visual.acquire.enabled",
        "visual.acquire.router_base_url",
        "visual.acquire.router_model",
    } <= keys
    bad = lab.client.put(
        f"{path}/visual.acquire.router_model", json={"value": "bad model!"}, headers=HEADERS
    )
    assert bad.status_code == 422
    good = lab.client.put(
        f"{path}/visual.acquire.router_model",
        json={"value": "kgw/kilo-auto/free"},
        headers=HEADERS,
    )
    assert good.status_code == 204, good.text
    reloaded = lab.client.get(path, headers=HEADERS).json()
    stored = {item["key"]: item["stored"] for item in reloaded}
    assert stored["visual.acquire.router_model"] == "kgw/kilo-auto/free"
    credentials = lab.client.get("/v1/owner/credentials", headers=HEADERS)
    assert credentials.status_code == 200
    names = {item["name"]: item for item in credentials.json()}
    assert "visual.acquire_router_api_key" in names
    with lab.engine.connect() as conn:
        target = acquisition.default_router(conn, None, lab.settings)
    assert target.model == "kgw/kilo-auto/free"


# --- F03/F04: discovery, provenance, adaptation ------------------------------------------------


def _versions(lab: Lab) -> list[Any]:
    with lab.engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT id, asset_id, format, manifest, status FROM visual_asset_version "
                    "ORDER BY created_at"
                )
            )
        )


def test_an_acquired_media_file_becomes_a_version_with_provenance(lab: Lab) -> None:
    job_id, _ = _create(lab)
    outcome = _run(lab, FakeCaller(), _claim(lab))
    assert outcome.status == "succeeded", outcome
    result = _row(lab, job_id).result
    assert result["discovery"]["source"]["sha256"]
    assert result["candidate"]["kind"] == "asset"
    assert result["candidate"]["license_id"] == "CC0-1.0"
    versions = _versions(lab)
    assert len(versions) == 1
    manifest = versions[0].manifest
    assert manifest["acquired"]["license"]["id"] == "CC0-1.0"
    assert manifest["acquired"]["candidate"]["source_id"] == IMAGE_ID
    assert manifest["acquired"]["source"]["sha256"]

    with lab.engine.connect() as conn:
        assert (
            conn.scalar(text("SELECT verification_status FROM visual_asset_source")) == "unverified"
        )


def test_reviewed_catalog_rights_do_not_bypass_asset_approval(lab: Lab) -> None:
    from test_visual_asset_work import glb

    from ve_api.visual_assets.fetch import Document

    url = "https://github.com/nasa/NASA-3D-Resources/blob/master/3D%20Models/70-meter%20Dish/70%20meter%20dish.glb"

    def fixture(target: str, **_: Any) -> Document:
        if target.endswith("/commits/master"):
            data = b'{"sha":"' + b"a" * 40 + b'"}'
        elif target.endswith("/README.md"):
            data = b"These assets are free and without copyright."
        else:
            assert target.endswith("dish.glb")
            data = glb()
        return Document(
            body=data, final_url=target, content_type="application/octet-stream", etag=None
        )

    outputs = {
        **OUTPUTS,
        "pick_resource": {
            "source_id": discovery._stable_id(url, "70 meter dish.glb"),
            "reason": "dish",
        },
    }
    _create(lab, body=acquisition.AcquireCreate(url=url, brief="antenna dish"))
    outcome = _run(lab, FakeCaller(outputs), _claim(lab), fetch=fixture)
    assert outcome.status == "succeeded", outcome
    assert _versions(lab)[0].status == "draft"
    with lab.engine.connect() as conn:
        assert (
            conn.scalar(text("SELECT verification_status FROM visual_asset_source")) == "verified"
        )


def test_a_second_acquisition_of_the_same_bytes_reuses_the_version(lab: Lab) -> None:
    _create(lab, key="first")
    assert _run(lab, FakeCaller(), _claim(lab)).status == "succeeded"
    _create(lab, key="second")
    outcome = _run(lab, FakeCaller(), _claim(lab))
    assert outcome.status == "succeeded", outcome
    assert len(_versions(lab)) == 1


def test_an_acquired_style_becomes_a_versioned_preset(lab: Lab) -> None:
    outputs = {
        **OUTPUTS,
        "pick_resource": {"source_id": STYLE_ID, "reason": "style pack"},
    }
    job_id, _ = _create(lab)
    outcome = _run(lab, FakeCaller(outputs), _claim(lab))
    assert outcome.status == "succeeded", outcome
    result = _row(lab, job_id).result
    assert result["candidate"]["kind"] == "style-preset"
    assert result["candidate"]["parameters"]["ground"] == "sand"
    assert result["candidate"]["parameters"]["layers"] == 5
    versions = _versions(lab)
    assert len(versions) == 1
    assert versions[0].format == "style"
    manifest = versions[0].manifest
    assert manifest["kind"] == "visual.style-preset"
    assert manifest["license"]["id"] == "CC0-1.0"
    assert manifest["required_features"] == list(adaptation.REQUIRED_FEATURES)
    with lab.engine.connect() as conn:
        validations = conn.execute(
            text("SELECT kind, result FROM visual_asset_validation WHERE version_id = :v"),
            {"v": versions[0].id},
        ).all()
    assert ("technical", "pass") in [(v.kind, v.result) for v in validations]


def test_an_unknown_licence_blocks_reuse_with_actionable_reason(lab: Lab) -> None:
    page = b"<html><head><title>No licence</title></head><body><img src='cover.png'></body></html>"
    fetch = fetcher(
        {PAGE_URL: (page, "text/html"), "https://example.test/style": (page, "text/html")}
    )
    _create(lab)
    claim0 = _claim(lab)
    outcome = _run(lab, FakeCaller(), claim0, fetch=fetch)
    assert outcome.status == "needs_action", (_row(lab, claim0.id).result, outcome)
    assert outcome.code == "visual.license_unknown"
    assert outcome.detail and outcome.detail["next_action"]
    assert _versions(lab) == []


def test_a_changed_source_between_discovery_and_import_imports_nothing(lab: Lab) -> None:
    url = "https://example.test/pack.md"
    calls = {"n": 0}

    def changing(target: str, **_: Any):
        from ve_api.visual_assets.fetch import Document

        calls["n"] += 1
        body = b"Licensed under CC0 1.0\n" if calls["n"] == 1 else b"Licensed under CC0 1.0\nmore\n"
        return Document(body=body, final_url=target, content_type="text/markdown", etag='"e1"')

    outputs = {
        **OUTPUTS,
        "pick_resource": {
            "source_id": discovery._stable_id(url, None),
            "reason": "style document",
        },
    }
    body = acquisition.AcquireCreate(url=url, brief="a style document")
    _create(lab, key="changed", body=body)
    outcome = _run(lab, FakeCaller(outputs), _claim(lab), fetch=changing)
    assert outcome.status == "needs_action"
    assert outcome.code == "visual.source_changed"
    assert _versions(lab) == []


def test_an_executable_resource_becomes_a_development_proposal(lab: Lab) -> None:
    source = b"process.exit(1)\n"

    def only(url: str, **_: Any):
        from ve_api.visual_assets.fetch import Document

        return Document(body=source, final_url=url, content_type="text/plain", etag=None)

    body = acquisition.AcquireCreate(url="https://example.test/build.py", brief="a build script")
    job_id, _ = _create(lab, key="exe", body=body)
    outputs = {
        **OUTPUTS,
        "pick_resource": {
            "source_id": discovery._stable_id("https://example.test/build.py", None),
            "reason": "script",
        },
    }
    outcome = _run(lab, FakeCaller(outputs), _claim(lab), fetch=only)
    assert outcome.status == "needs_action"
    assert outcome.code == "visual.acquire.executable_resource"
    result = _row(lab, job_id).result
    assert result["proposal"]["kind"] == "development_proposal"
    assert _versions(lab) == []


def test_acquire_options_come_from_the_server_contract(lab: Lab) -> None:
    path = "/v1/owner/visual-assets/acquisitions/options"
    response = lab.client.get(path, headers=HEADERS)
    assert response.status_code == 200, response.text
    body = response.json()
    settings = lab.settings
    assert body["limits"]["max_tokens"] == settings.acquire_max_tokens
    assert body["limits"]["max_documents"] == settings.acquire_max_documents
    assert body["bounds"]["max_tokens"] == {"min": 1000, "max": 60_000}
    assert body["steps"][0] == "discover_source" and body["steps"][-1] == "import_candidate"
    assert "layers" in body["style_parameters"]
    reusable = {item["id"]: item["reusable"] for item in body["licenses"]}
    assert reusable["CC0-1.0"] is True
    assert reusable["CC-BY-NC-4.0"] is False
    # Only the NASA adapter may assign this licence, so a form must not offer it.
    selectable = {item["id"]: item["selectable"] for item in body["licenses"]}
    assert selectable["CC-BY-3.0"] and not selectable["LicenseRef-NASA-3D-Public-Domain"]
    # The queue can be filtered to the jobs this page starts.
    jobs = lab.client.get("/v1/owner/visual-assets/work/jobs?kind=acquire", headers=HEADERS)
    assert jobs.status_code == 200, jobs.text


def test_a_repository_blob_is_fetched_as_its_own_file() -> None:
    """A repository candidate names its path, but its bytes are the whole raw file, not an archive."""
    from types import SimpleNamespace

    from ve_api.visual_assets.fetch import Document

    body = b"# A paper style\n"

    def fetch(target: str, **_: Any) -> Document:
        return Document(body=body, final_url=target, content_type="text/markdown", etag=None)

    candidate = {
        "kind": "repo-file",
        "path": "docs/choose-a-style.md",
        "url": "https://raw.githubusercontent.com/acme/kit/abc/docs/choose-a-style.md",
        "sha256": None,
    }
    record = {"source": {"sha256": "0" * 64}}
    deps = SimpleNamespace(acquire_fetch=fetch)
    data, dependencies = acquisition._materialize(
        deps, candidate, record, acquisition.AcquireLimits()
    )
    assert data == body
    assert dependencies == []


def test_a_rate_limit_waits_for_the_provider_hint_before_retrying(lab: Lab) -> None:
    job_id, _ = _create(lab)
    claim = _claim(lab)
    with lab.engine.begin() as conn:
        jobs._finish(
            conn,
            claim,
            ok=False,
            code="acquire.router_rate_limited",
            detail={"retry_after_seconds": 900},
            now=NOW,
            settings=lab.settings,
        )
    with lab.engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, reason, next_attempt_at FROM visual_asset_job WHERE id = :id"),
            {"id": job_id},
        ).one()
    assert row.status == "retry_wait"
    assert row.reason == "acquire.router_rate_limited"
    assert row.next_attempt_at - NOW == timedelta(seconds=900)


def test_a_hint_past_the_recovery_horizon_is_escalated_not_waited(lab: Lab) -> None:
    job_id, _ = _create(lab)
    claim = _claim(lab)
    settings = lab.settings.model_copy(update={"job_retry_horizon_seconds": 60})
    with lab.engine.begin() as conn:
        jobs._finish(
            conn,
            claim,
            ok=False,
            code="acquire.router_rate_limited",
            detail={"retry_after_seconds": 7200},
            now=NOW,
            settings=settings,
        )
    row = _row(lab, job_id)
    assert row.status == "failed"
    assert row.reason == "acquire.router_rate_limited"
    assert row.result["error"]["detail"]["next_action"]


def test_a_demand_finds_its_catalog_model_once_and_waits_for_review(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No router and no person until the review: the whole name in the need picks the entry."""
    from test_visual_asset_work import glb

    from ve_api.studio import visuals
    from ve_api.visual_assets.fetch import Document, DownloadError

    monkeypatch.setenv("VE_VISUAL_ASSET_DEMANDS_ENABLED", "1")
    monkeypatch.setenv("VE_VISUAL_ACQUIRE_ENABLED", "1")
    model = "https://dl.polyhaven.org/file/wall_clock.glb"
    answers = {
        "https://api.polyhaven.com/assets?t=models": json.dumps(
            {"clock": {"name": "Clock Tower"}, "wall_clock": {"name": "Wall Clock"}}
        ).encode(),
        "https://api.polyhaven.com/files/wall_clock": json.dumps(
            {"gltf": {"1k": {"gltf": {"url": model}}}}
        ).encode(),
        model: glb(),
    }

    def fixture(target: str, **_: Any) -> Document:
        if target not in answers:
            raise DownloadError("visual.url_unreachable", target)
        return Document(answers[target], target, "application/octet-stream", None)

    def need(concept: str) -> UUID:
        spec = visuals.Spec(concept, "object", "any", None, (), (), "any", ())
        with lab.engine.begin() as conn:
            return visuals.demand_for(conn, spec, NOW)

    def reason(demand: UUID) -> Any:
        with lab.engine.connect() as conn:
            return visuals.demand(conn, demand).waiting_reason

    deps = Deps(
        engine=lab.engine,
        store=lab.store,
        storage=lab.storage,
        settings=VisualAssetSettings(),
        acquire_fetch=fixture,
    )
    clock = need("Wall clock with thin black hands")
    jobs.tick(deps)
    assert reason(clock) == "catalog_model_importing"
    other = need("A clock radio")
    jobs.tick(deps)
    assert reason(other) == "no_catalog_model"
    assert reason(clock) == "candidate_waits_for_review"
    with lab.engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT a.name, a.category, v.status, c.status AS review "
                "FROM visual_demand_candidate c JOIN visual_asset a ON a.id = c.asset_id "
                "JOIN visual_asset_version v ON v.id = c.version_id WHERE c.demand_id = :d"
            ),
            {"d": clock},
        ).one()
    assert tuple(found) == ("Wall Clock", "prop", "draft", "proposed")
