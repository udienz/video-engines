from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from ve_contracts.render_limits import render_timeout
from ve_orchestrator.execution import scheduling as sch
from ve_orchestrator.execution.attempts import backoff_seconds
from ve_orchestrator.execution.settings import ExecutionSettings

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
CFG = ExecutionSettings()


def worker(
    n: int,
    *,
    caps: tuple[str, ...] = ("test.echo",),
    active: int = 0,
    max_concurrency: int = 2,
    beat: datetime | None = NOW,
    telemetry: dict[str, Any] | None = None,
    telemetry_at: datetime | None = NOW,
) -> sch.WorkerView:
    return sch.WorkerView(
        UUID(int=n),
        f"w{n}",
        max_concurrency,
        beat,
        telemetry,
        telemetry_at,
        frozenset(caps),
        active,
    )


SPEC: dict[str, Any] = {"requires": {"capabilities": ["test.echo"]}}


def reason(spec: dict[str, Any], w: sch.WorkerView) -> str | None:
    rejection = sch.check_eligibility(spec, w, NOW, CFG)
    return rejection.reason_code if rejection else None


def test_aging_is_whole_minutes_and_capped() -> None:
    ready = NOW - timedelta(minutes=10, seconds=59)
    assert sch.effective_priority(50, ready, NOW, CFG) == 60
    assert sch.effective_priority(50, NOW - timedelta(hours=5), NOW, CFG) == 80  # cap +30
    assert sch.effective_priority(50, NOW + timedelta(minutes=5), NOW, CFG) == 50  # never negative


def test_aging_cannot_lift_a_level_past_the_next() -> None:
    levels = CFG.priority_levels
    longest = sch.effective_priority(levels["LOW"], NOW - timedelta(days=30), NOW, CFG)
    assert longest < levels["NORMAL"]
    assert (
        sch.effective_priority(levels["NORMAL"], NOW - timedelta(days=30), NOW, CFG)
        < levels["HIGH"]
    )


def test_each_hard_gate_rejects_with_its_own_code() -> None:
    assert reason(SPEC, worker(1)) is None
    assert reason(SPEC, worker(1, beat=NOW - timedelta(seconds=61))) == sch.REJECT_NOT_LIVE
    assert reason(SPEC, worker(1, beat=None)) == sch.REJECT_NOT_LIVE
    assert reason(SPEC, worker(1, caps=("media.ffmpeg.cpu",))) == sch.REJECT_CAPABILITY
    assert reason(SPEC, worker(1, active=2)) == sch.REJECT_FULL
    needs = {**SPEC, "resources": {"memory_mb": 1024}}
    assert reason(needs, worker(1)) == sch.REJECT_TELEMETRY  # resource-sensitive and no telemetry
    stale = worker(1, telemetry={"memory_mb_free": 4096}, telemetry_at=NOW - timedelta(seconds=91))
    assert reason(needs, stale) == sch.REJECT_TELEMETRY
    assert reason(needs, worker(1, telemetry={"memory_mb_free": 512})) == sch.REJECT_RESOURCES
    assert reason(needs, worker(1, telemetry={"memory_mb_free": 2048})) is None
    gpu = {**SPEC, "resources": {"devices": ["igpu"]}}
    assert reason(gpu, worker(1, telemetry={"devices_free": []})) == sch.REJECT_RESOURCES
    assert reason(gpu, worker(1, telemetry={"devices_free": ["igpu"]})) is None


def test_artifact_tasks_need_ready_storage() -> None:
    spec = {**SPEC, "outputs": [{"name": "x"}]}
    assert reason(spec, worker(1)) == sch.REJECT_TELEMETRY
    assert reason(spec, worker(1, telemetry={"storage_ready": False})) == sch.REJECT_STORAGE
    assert reason(spec, worker(1, telemetry={"storage_ready": True})) is None


def test_every_required_capability_must_be_validated() -> None:
    spec = {"requires": {"capabilities": ["test.echo", "media.ffmpeg.vaapi"]}}
    assert reason(spec, worker(1)) == sch.REJECT_CAPABILITY
    assert reason(spec, worker(1, caps=("test.echo", "media.ffmpeg.vaapi"))) is None


def test_a_score_cannot_make_an_ineligible_worker_eligible() -> None:
    # w1 has perfect scores on every factor but lacks the required capability.
    perfect = worker(
        1,
        caps=("media.ffmpeg.cpu",),
        telemetry={
            "cpu_cores_free": 4,
            "cpu_cores_total": 4,
            "memory_mb_free": 4096,
            "memory_mb_total": 4096,
        },
    )
    busy = worker(
        2,
        active=1,
        telemetry={
            "cpu_cores_free": 0,
            "cpu_cores_total": 4,
            "memory_mb_free": 0,
            "memory_mb_total": 4096,
        },
    )
    result = sch.place(SPEC, [perfect, busy], frozenset(), NOW, CFG)
    assert result.selected is busy
    assert [r.worker_id for r in result.rejected] == [perfect.id]


def test_ranking_prefers_headroom_load_locality_and_device() -> None:
    idle = worker(1)
    loaded = worker(2, active=1)
    assert sch.place(SPEC, [loaded, idle], frozenset(), NOW, CFG).selected is idle
    cached = worker(3, active=1, telemetry={"cached_artifacts": ["x", "y"]})
    plain = worker(4, active=1)
    assert sch.place(SPEC, [plain, cached], frozenset({"x", "y"}), NOW, CFG).selected is cached
    spec = {**SPEC, "prefers": {"capabilities": ["media.ffmpeg.vaapi"]}}
    fast = worker(5, caps=("test.echo", "media.ffmpeg.vaapi"))
    assert sch.place(spec, [worker(6), fast], frozenset(), NOW, CFG).selected is fast


def test_ties_go_to_the_lowest_worker_id_and_the_choice_is_explained() -> None:
    a, b = worker(7), worker(3)
    result = sch.place(SPEC, [a, b], frozenset(), NOW, CFG)
    assert result.selected is b
    explained = result.explain()
    assert explained["selected"] == str(b.id)
    assert {c["worker_id"] for c in explained["candidates"]} == {str(a.id), str(b.id)}
    assert set(explained["candidates"][0]["factors"]) == {"headroom", "load", "locality", "device"}


def test_no_worker_means_no_selection_and_reasons() -> None:
    result = sch.place(SPEC, [worker(1, active=2)], frozenset(), NOW, CFG)
    assert result.selected is None
    assert result.explain()["rejected"][0]["reason_code"] == sch.REJECT_FULL


@pytest.mark.parametrize(
    ("executions", "expected"), [(1, 30), (2, 60), (3, 120), (4, 240), (5, 480), (6, 600), (9, 600)]
)
def test_backoff_doubles_and_caps(executions: int, expected: float) -> None:
    assert backoff_seconds(executions, CFG, lambda: 0.5) == expected


def test_backoff_jitter_stays_within_25_percent_and_under_the_cap() -> None:
    low = backoff_seconds(2, CFG, lambda: 0.0)
    high = backoff_seconds(2, CFG, lambda: 1.0)
    assert (low, high) == (45.0, 75.0)
    assert backoff_seconds(8, CFG, lambda: 1.0) == CFG.backoff_cap_seconds


def test_defaults_match_the_accepted_decision() -> None:
    assert (CFG.heartbeat_interval_seconds, CFG.lease_seconds, CFG.lease_grace_seconds) == (
        15,
        60,
        15,
    )
    assert CFG.max_executions == 3
    assert CFG.priority_levels == {"LOW": 10, "NORMAL": 50, "HIGH": 90}
    assert (CFG.aging_per_minute, CFG.aging_cap, CFG.worker_concurrency) == (1, 30, 1)
    assert (CFG.telemetry_stale_seconds, CFG.cancel_grace_seconds) == (90, 30)
    assert CFG.timeouts_seconds["render"] == 5400
    assert (CFG.weight_headroom, CFG.weight_load, CFG.weight_locality, CFG.weight_device) == (
        0.35,
        0.25,
        0.25,
        0.15,
    )


@pytest.mark.parametrize(
    ("task_type", "parameters", "expected"),
    [
        ("media.render", None, 5400),
        ("media.render", {"max_seconds": 600}, 5400),
        ("media.render", {"max_seconds": 900}, 8100),
        ("media.render", {"max_seconds": 1200}, 10800),
        ("media.tts", {"max_seconds": 1200}, 5400),
    ],
)
def test_a_render_allowed_to_be_longer_gets_more_time(
    task_type: str, parameters: dict[str, int] | None, expected: int
) -> None:
    spec = {"task_type": task_type, "parameters": parameters}
    assert render_timeout(5400, spec) == expected


def test_every_value_can_be_set_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VE_EXEC_LEASE_SECONDS", "120")
    monkeypatch.setenv("VE_EXEC_TIMEOUTS_SECONDS", '{"echo": 5}')
    cfg = ExecutionSettings()
    assert cfg.lease_seconds == 120
    assert cfg.timeouts_seconds == {"echo": 5}
