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
from ve_api.visual_assets import acquisition, jobs
from ve_api.visual_assets.imports import Deps
from ve_api.visual_assets.router_client import ModelReply, RouterError
from ve_api.visual_assets.settings import VisualAssetSettings
from ve_artifacts import FilesystemStore
from ve_orchestrator.artifacts import StorageSettings
from ve_persistence import audit

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC)
ACTOR = audit.Actor("user", "owner-1")
BODY = acquisition.AcquireCreate(
    url="https://example.test/style?token=secret",
    brief="torn paper editorial style",
)
OUTPUTS = {
    "pick_resource": {"source_id": "pack-1", "reason": "paper and print"},
    "map_style": {"style": "cut-paper", "parameters": {"seed": 7, "intensity": 0.5}},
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
        yield Lab(engine=engine, settings=app.state.visual, client=client)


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
        claims = jobs._claimed(conn, now, 1, lab.settings)
    assert claims, "expected a claimable acquisition job"
    return claims[0]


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


def _run(lab: Lab, caller: FakeCaller, claim: jobs.Claim) -> acquisition.StepOutcome:
    deps = Deps(
        engine=lab.engine,
        store=None,  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]
        settings=lab.settings,
        acquire_router=caller,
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
    assert outcome.status == "succeeded"
    assert caller.calls == list(acquisition.STEPS)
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
        store=None,  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]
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
        store=None,  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]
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
        store=None,  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]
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
    assert seen == list(acquisition.STEPS)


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
        store=None,  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]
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
