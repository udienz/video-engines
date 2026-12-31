"""QC repair and quarantine (decisions D15 and D30): a failure is repaired once, then held.

A ``warning`` never stops anything. A ``failure`` sends the task that produced the checked
artifact back for one bounded repair, and the check runs again on the new artifact. A
``critical`` check quarantines at once. When the budget is spent, the artifact is
quarantined and its producer is held for a person, while other productions carry on.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from execsupport import (
    OWNER,
    FakeWorker,
    at,
    echo_task,
    publish,
    settings,
    start_instance,
    task,
    task_ids,
    workflow_state,
)
from sqlalchemy import Engine, text

from ve_orchestrator.execution import attempts
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.execution.settings import ExecutionSettings

pytestmark = pytest.mark.integration

CFG = settings(timeouts_seconds={"echo": 3600})
VIDEO = {"name": "video", "artifact_type": "media.video", "contract_version": 1}
REPORT = {"name": "report", "artifact_type": "qc.report", "contract_version": 1}


def definition(name: str = "reviewed") -> dict[str, Any]:
    render, check = echo_task("render"), echo_task("check")
    render["outputs"] = [VIDEO]
    check["inputs"], check["outputs"] = [VIDEO], [REPORT]
    return {
        "schema_version": 1,
        "name": name,
        "tasks": [render, check],
        "edges": [{"id": "e", "from": "render", "to": "check", "artifacts": [VIDEO]}],
    }


def report(subject: UUID, *findings: dict[str, Any]) -> dict[str, Any]:
    blocking = [
        f for f in findings if not f["passed"] and f.get("severity", "failure") != "warning"
    ]
    return {
        "schema_version": 1,
        "checker": "media.qc",
        "checker_version": "1",
        "subject": {"artifact_id": str(subject), "sha256": "a" * 64},
        "verdict": "FAIL" if blocking else "PASS",
        "findings": list(findings),
    }


def passed(rule: str = "media.decodes", severity: str = "critical") -> dict[str, Any]:
    return {"rule": rule, "passed": True, "severity": severity}


def failed(severity: str, rule: str = "media.width") -> dict[str, Any]:
    return {"rule": rule, "passed": False, "severity": severity}


class Production:
    """A two task production: ``render`` writes the video, ``check`` writes the report."""

    def __init__(self, engine: Engine, cfg: ExecutionSettings, name: str = "reviewed") -> None:
        self.engine = engine
        self.cfg = cfg
        publish(engine, name, definition(name))
        self.instance = start_instance(engine, name)
        self.ids = task_ids(engine, self.instance)
        self.worker = FakeWorker.register(engine, cfg, name="w-" + name)
        with engine.begin() as conn:
            dispatch_ready(conn, cfg, now=at(1))
        self.video = self.render()

    # -- helpers ---------------------------------------------------------------------------
    def dispatch(self, seconds: float = 1) -> None:
        with self.engine.begin() as conn:
            dispatch_ready(conn, self.cfg, now=at(seconds))

    def render(self) -> UUID:
        """Run ``render`` and hand off a new video as its output."""
        self.dispatch()
        with self.engine.begin() as conn:
            video = conn.execute(
                text(
                    "INSERT INTO artifact (artifact_type, state, storage_provider, object_key, "
                    "size_bytes, sha256, promoted_at) VALUES ('media.video', 'PROMOTED', 'test', "
                    "'a/' || gen_random_uuid(), 1, :sha, now()) RETURNING id"
                ),
                {"sha": "a" * 64},
            ).scalar_one()
        attempt = self.run(self.ids["render"], {"video": video})
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE artifact SET produced_by_attempt_id = :a WHERE id = :v"),
                {"a": attempt, "v": video},
            )
            dispatch_ready(conn, self.cfg, now=at(3))
        return video

    def run(self, task_id: UUID, outputs: dict[str, UUID]) -> UUID:
        """Claim, start, and complete the current attempt, whichever worker it went to."""
        attempt = self.worker.current_attempt(task_id)
        with self.engine.begin() as conn:
            claimed = attempts.claim(conn, attempt.id, attempt.worker_id, self.cfg, now=at(2))
        with self.engine.begin() as conn:
            attempts.start(
                conn, attempt.id, attempt.worker_id, claimed.generation, self.cfg, now=at(2)
            )
        with self.engine.begin() as conn:
            attempts.complete(
                conn,
                attempt.id,
                attempt.worker_id,
                claimed.generation,
                outputs,
                settings=self.cfg,
                now=at(3),
            )
        return attempt.id

    def check(self, document: dict[str, Any], *, cfg: ExecutionSettings | None = None) -> None:
        """Run the current attempt of ``check`` and hand in ``document``."""
        attempt = self.worker.current_attempt(self.ids["check"])
        with self.engine.begin() as conn:
            claimed = attempts.claim(conn, attempt.id, attempt.worker_id, self.cfg, now=at(4))
        with self.engine.begin() as conn:
            attempts.start(
                conn, attempt.id, attempt.worker_id, claimed.generation, self.cfg, now=at(5)
            )
        written = self.write_report()
        with self.engine.begin() as conn:
            attempts.complete(
                conn,
                attempt.id,
                attempt.worker_id,
                claimed.generation,
                {"report": written},
                reports={written: document},
                settings=cfg or self.cfg,
                now=at(6),
            )

    def write_report(self) -> UUID:
        with self.engine.begin() as conn:
            return conn.execute(
                text(
                    "INSERT INTO artifact (artifact_type, state, storage_provider, object_key, "
                    "size_bytes, sha256, promoted_at) VALUES ('qc.report', 'PROMOTED', 'test', "
                    "'a/' || gen_random_uuid(), 2, :sha, now()) RETURNING id"
                ),
                {"sha": "b" * 64},
            ).scalar_one()

    def state(self, name: str) -> str:
        return str(task(self.engine, self.ids[name]).state)

    def video_state(self, video: UUID) -> str:
        with self.engine.connect() as conn:
            return str(
                conn.execute(
                    text("SELECT state FROM artifact WHERE id = :v"), {"v": video}
                ).scalar_one()
            )

    def rows(self, sql: str, **params: Any) -> list[Any]:
        with self.engine.connect() as conn:
            return list(conn.execute(text(sql), params))


def test_a_passing_report_changes_nothing(engine: Engine) -> None:
    production = Production(engine, CFG)
    production.check(report(production.video, passed()))
    assert workflow_state(engine, production.instance) == "SUCCEEDED"
    assert production.video_state(production.video) == "PROMOTED"


def test_a_warning_never_stops_the_production(engine: Engine) -> None:
    production = Production(engine, CFG)
    production.check(report(production.video, passed(), failed("warning", "media.audio_codec")))
    assert workflow_state(engine, production.instance) == "SUCCEEDED"
    assert production.video_state(production.video) == "PROMOTED"


def test_a_failure_sends_the_producer_back_for_one_repair(engine: Engine) -> None:
    production = Production(engine, CFG)
    production.check(report(production.video, failed("failure")))
    assert production.state("render") == "READY"
    assert production.state("check") == "PENDING"
    assert workflow_state(engine, production.instance) == "RUNNING"
    # The evidence stays: the old artifact keeps its report and its bytes.
    assert production.video_state(production.video) == "PROMOTED"
    (event,) = production.rows("SELECT * FROM audit_event WHERE action = 'qc.repair_requested'")
    assert event.entity_id == str(production.instance)
    assert event.after["rules"] == ["media.width"]
    # The output link is gone, so the next run of the producer writes it again.
    assert not production.rows(
        "SELECT 1 FROM task_artifact WHERE task_id = :t AND role = 'output'",
        t=production.ids["render"],
    )


def test_a_codec_only_failure_is_left_for_protection_and_not_rendered_again(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VE_MEDIA_PROTECTION", raising=False)
    production = Production(engine, CFG)
    production.check(report(production.video, failed("failure", "media.video_codec"), passed()))
    assert workflow_state(engine, production.instance) == "SUCCEEDED"
    assert production.video_state(production.video) == "PROMOTED"
    assert not production.rows("SELECT 1 FROM audit_event WHERE action = 'qc.repair_requested'")
    (event,) = production.rows("SELECT * FROM audit_event WHERE action = 'qc.transcode_deferred'")
    assert event.after["rules"] == ["media.video_codec"]


@pytest.mark.parametrize("protection", ["0", None])
def test_codec_with_another_failure_or_without_protection_still_repairs(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, protection: str | None
) -> None:
    findings = [failed("failure", "media.video_codec")]
    if protection is None:
        monkeypatch.delenv("VE_MEDIA_PROTECTION", raising=False)
        findings.append(failed("failure", "media.width"))
    else:
        monkeypatch.setenv("VE_MEDIA_PROTECTION", protection)
    production = Production(engine, CFG)
    production.check(report(production.video, *findings))
    assert production.state("render") == "READY"


def test_the_check_runs_again_on_the_repaired_artifact(engine: Engine) -> None:
    production = Production(engine, CFG)
    production.check(report(production.video, failed("failure")))
    repaired = production.render()
    assert repaired != production.video
    production.check(report(repaired, passed()))
    assert workflow_state(engine, production.instance) == "SUCCEEDED"
    assert production.video_state(repaired) == "PROMOTED"
    assert len(production.rows("SELECT 1 FROM qc_result")) == 2


def test_a_second_failure_quarantines_and_holds_for_a_person(engine: Engine) -> None:
    production = Production(engine, CFG)
    production.check(report(production.video, failed("failure")))
    repaired = production.render()
    production.check(report(repaired, failed("failure")))
    assert production.state("render") == "HOLD"
    assert task(engine, production.ids["render"]).state_reason_code == "qc.quarantined"
    assert production.video_state(repaired) == "QUARANTINED"
    # A task on HOLD is what makes a workflow FAILED for a person to pick up.
    assert workflow_state(engine, production.instance) == "FAILED"
    (event,) = production.rows("SELECT * FROM audit_event WHERE action = 'artifact.quarantined'")
    assert event.entity_id == str(repaired)
    assert event.after["rules"] == ["media.width"]
    assert event.after["producing_task_id"] == str(production.ids["render"])


def test_a_critical_failure_quarantines_at_once(engine: Engine) -> None:
    production = Production(engine, CFG)
    production.check(report(production.video, failed("critical", "media.readable")))
    assert production.state("render") == "HOLD"
    assert production.video_state(production.video) == "QUARANTINED"
    assert not production.rows("SELECT 1 FROM audit_event WHERE action = 'qc.repair_requested'")


def test_a_zero_repair_budget_quarantines_the_first_failure(engine: Engine) -> None:
    cfg = settings(timeouts_seconds={"echo": 3600}, qc_repair_limit=0)
    production = Production(engine, cfg)
    production.check(report(production.video, failed("failure")))
    assert production.state("render") == "HOLD"
    assert production.video_state(production.video) == "QUARANTINED"


def test_a_quarantine_does_not_stop_another_production(engine: Engine) -> None:
    broken = Production(engine, CFG, name="broken")
    broken.check(report(broken.video, failed("critical", "media.readable")))
    healthy = Production(engine, CFG, name="healthy")
    healthy.check(report(healthy.video, passed()))
    assert workflow_state(engine, healthy.instance) == "SUCCEEDED"
    assert broken.state("render") == "HOLD"


def test_an_owner_retry_after_a_quarantine_runs_the_production_again(engine: Engine) -> None:
    from ve_orchestrator.execution.control import retry_held_task

    production = Production(engine, CFG)
    production.check(report(production.video, failed("critical", "media.readable")))
    with engine.begin() as conn:
        retry_held_task(
            conn, production.ids["render"], actor=OWNER, reason="media fixed", now=at(7)
        )
    assert production.state("render") == "READY"
    assert production.state("check") == "PENDING"
    assert workflow_state(engine, production.instance) == "RUNNING"
    assert production.video_state(production.video) == "QUARANTINED"  # kept as evidence
