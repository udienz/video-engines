"""QC results and the human approval gate (issue #46): publishing cannot bypass approval."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from execsupport import (
    OWNER,
    FakeWorker,
    at,
    echo_task,
    promoted_artifact,
    publish,
    ready_destination,
    settings,
    start_instance,
    task,
    task_ids,
)
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from ve_orchestrator import publication
from ve_orchestrator.errors import ConflictError, NotFoundError, UnprocessableError
from ve_orchestrator.execution import attempts
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_persistence.audit import Actor

pytestmark = pytest.mark.integration

CFG = settings(timeouts_seconds={"echo": 3600})
VIDEO = {"name": "video", "artifact_type": "media.video", "contract_version": 1}
REPORT = {"name": "report", "artifact_type": "qc.report", "contract_version": 1}


def definition() -> dict[str, Any]:
    render, check = echo_task("render"), echo_task("check")
    render["outputs"] = [VIDEO]
    check["inputs"], check["outputs"] = [VIDEO], [REPORT]
    return {
        "schema_version": 1,
        "name": "reviewed",
        "tasks": [render, check],
        "edges": [{"id": "e", "from": "render", "to": "check", "artifacts": [VIDEO]}],
    }


def report(
    subject: UUID, verdict: str = "PASS", sha256: str = "a" * 64, severity: str = "failure"
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "checker": "media.qc",
        "checker_version": "1",
        "subject": {"artifact_id": str(subject), "sha256": sha256},
        "verdict": verdict,
        "findings": [{"rule": "media.decodes", "passed": verdict == "PASS", "severity": severity}],
    }


@dataclass
class Production:
    """An instance whose video exists and whose check is running."""

    engine: Engine
    instance: UUID
    video: UUID
    check: UUID
    attempt: UUID
    generation: int
    worker: FakeWorker

    def complete(self, document: dict[str, Any] | None) -> UUID:
        written = promoted_artifact(self.engine, "qc.report")
        with self.engine.begin() as conn:
            attempts.complete(
                conn,
                self.attempt,
                self.worker.id,
                self.generation,
                {"report": written},
                reports={} if document is None else {written: document},
                now=at(6),
            )
        return written

    def decide(
        self,
        decision: str = "APPROVED",
        destination: str = "youtube",
        actor: Actor = OWNER,
        *,
        reason: str | None = None,
        qc_override: bool = False,
    ) -> int:
        ready_destination(self.engine, destination)
        with self.engine.begin() as conn:
            return publication.decide(
                conn,
                artifact_id=self.video,
                destination=destination,
                decision=decision,  # type: ignore[arg-type]
                actor=actor,
                reason=reason,
                qc_override=qc_override,
            )

    def hand_off(self, destination: str = "youtube", actor: Actor = OWNER) -> publication.Handoff:
        with self.engine.begin() as conn:
            return publication.hand_off(
                conn, artifact_id=self.video, destination=destination, actor=actor
            )

    def rows(self, sql: str, **params: Any) -> list[Any]:
        with self.engine.connect() as conn:
            return list(conn.execute(text(sql), params))


def running_check(engine: Engine) -> Production:
    publish(engine, "reviewed", definition())
    instance = start_instance(engine, "reviewed")
    ids = task_ids(engine, instance)
    worker = FakeWorker.register(engine, CFG)
    with engine.begin() as conn:
        dispatch_ready(conn, CFG, now=at(1))
    video = promoted_artifact(engine, "media.video")
    attempt, _ = worker.run(ids["render"], at(2), outputs={"video": video})
    with engine.begin() as conn:
        # In production the Gateway ties an output to the attempt that handed it off.
        conn.execute(
            text("UPDATE artifact SET produced_by_attempt_id = :a WHERE id = :v"),
            {"a": attempt, "v": video},
        )
        dispatch_ready(conn, CFG, now=at(3))
    check = worker.current_attempt(ids["check"])
    claimed = worker.claim(check.id, at(4))
    worker.start(check.id, claimed.generation, at(5))
    return Production(engine, instance, video, ids["check"], check.id, claimed.generation, worker)


def refused(code: str, call: Any, *args: Any, **kwargs: Any) -> None:
    with pytest.raises((ConflictError, NotFoundError, UnprocessableError)) as caught:
        call(*args, **kwargs)
    assert caught.value.code == code


# --- QC results ------------------------------------------------------------------------------


def test_an_accepted_report_is_linked_to_artifact_checker_and_attempt(engine: Engine) -> None:
    production = running_check(engine)
    written = production.complete(report(production.video))
    (row,) = production.rows("SELECT * FROM qc_result")
    assert (row.subject_artifact_id, row.report_artifact_id, row.attempt_id) == (
        production.video,
        written,
        production.attempt,
    )
    assert (row.checker, row.checker_version, row.verdict) == ("media.qc", "1", "PASS")
    (event,) = production.rows("SELECT * FROM audit_event WHERE action = 'qc.recorded'")
    assert event.entity_id == str(production.video) and event.actor_type == "worker"


@pytest.mark.parametrize("problem", ["unreadable", "contract", "other-subject", "other-content"])
def test_a_bad_report_refuses_the_whole_result(engine: Engine, problem: str) -> None:
    production = running_check(engine)
    document: dict[str, Any] | None = report(production.video)
    if problem == "unreadable":
        document = None
    elif problem == "contract":
        document = {**report(production.video, "FAIL"), "verdict": "PASS"}
    elif problem == "other-subject":
        document = report(promoted_artifact(engine, "media.video"))
    else:
        document = report(production.video, sha256="b" * 64)
    refused("result.report_invalid", production.complete, document)
    assert task(engine, production.check).state == "RUNNING"
    assert not production.rows("SELECT 1 FROM qc_result")
    assert not production.rows(
        "SELECT 1 FROM task_artifact WHERE task_id = :t AND role = 'output'", t=production.check
    )


# --- the gate --------------------------------------------------------------------------------


def test_nothing_is_reviewable_before_the_workflow_succeeded(engine: Engine) -> None:
    production = running_check(engine)
    refused("approval.not_reviewable", production.decide)
    refused("publication.not_approved", production.hand_off)


def test_approval_needs_a_passing_check(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video, "FAIL"))
    # A failed check sends the production back for a bounded repair (D15), so there is
    # nothing to review yet, and refusing is still allowed.
    refused("approval.not_reviewable", production.decide)
    refused("publication.not_approved", production.hand_off)


def test_a_stored_failure_refuses_the_review(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    _record(production, "FAIL", task_ids(engine, production.instance)["check"])
    refused("approval.qc_failed", production.decide)
    production.decide("REJECTED")  # a person may always say no


def test_a_quarantined_check_can_be_accepted_with_a_reasoned_override(
    engine: Engine,
) -> None:
    """QC reports; it never makes a Video unpublishable. The remedy is a recorded override."""
    production = running_check(engine)
    production.complete(report(production.video, "FAIL", severity="critical"))
    (artifact,) = production.rows("SELECT state FROM artifact WHERE id = :v", v=production.video)
    assert artifact.state == "QUARANTINED"
    refused("approval.not_reviewable", production.decide)
    refused("approval.override_reason_required", production.decide, qc_override=True)
    approval = production.decide(reason="pixels checked by hand", qc_override=True)
    (row,) = production.rows("SELECT qc_override, reason FROM approval WHERE id = :a", a=approval)
    assert (row.qc_override, row.reason) == (True, "pixels checked by hand")
    (event,) = production.rows("SELECT after FROM audit_event WHERE action = 'approval.decided'")
    assert event.after["qc_override"] is True
    assert event.after["qc_result_ids"] == [
        r.id for r in production.rows("SELECT id FROM qc_result")
    ]
    handed = production.hand_off()
    assert handed.approval_id == approval


def test_an_artifact_nobody_checked_cannot_be_approved(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    (made,) = production.rows(
        "SELECT report_artifact_id AS id FROM qc_result"
    )  # the report itself has no QC result
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET produced_by_attempt_id = :a WHERE id = :r"),
            {"a": production.attempt, "r": made.id},
        )
    production.video = made.id
    refused("approval.qc_missing", production.decide)


def test_only_a_person_decides_or_publishes(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    for actor in (Actor("system", "orchestrator"), Actor("worker", str(uuid.uuid4()))):
        refused("approval.requires_owner", production.decide, actor=actor)
    production.decide()
    for actor in (Actor("system", "orchestrator"), Actor("worker", str(uuid.uuid4()))):
        refused("approval.requires_owner", production.hand_off, actor=actor)
    assert not production.rows("SELECT 1 FROM publication")


def test_passing_qc_alone_publishes_nothing(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    refused("publication.not_approved", production.hand_off)
    assert not production.rows("SELECT 1 FROM publication")


def test_a_disabled_deployment_refuses_every_handoff(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    approval_id = production.decide()
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "false")
    # The approval stands; only the handoff is refused, with its own reason code.
    refused("publication.disabled", production.hand_off)
    with pytest.raises(ConflictError) as caught, engine.begin() as conn:
        publication.auto_hand_off(conn, artifact_id=production.video, destination="youtube")
    assert caught.value.code == "publication.disabled"
    assert not production.rows("SELECT 1 FROM publication")
    monkeypatch.setenv("VE_PUBLISHING_ENABLED", "flase")
    refused("publication.disabled", production.hand_off)
    monkeypatch.delenv("VE_PUBLISHING_ENABLED")
    done = production.hand_off()
    assert (done.approval_id, done.created) == (approval_id, True)


def test_a_destination_without_an_uploader_is_refused_before_upload(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """New: only a platform with an uploader can receive a handoff (PUB-01)."""
    monkeypatch.setattr(publication, "UPLOAD_PLATFORMS", ("youtube", "instagram"))
    production = running_check(engine)
    production.complete(report(production.video))
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publishing_account "
                "(id, platform, label, remote_id, verified_at) "
                "VALUES ('tt-main', 'tiktok', 'tt-main', 'tt-remote', now()) "
                "ON CONFLICT DO NOTHING"
            )
        )
        conn.execute(
            text(
                "INSERT INTO credential (name, ciphertext, key_id, updated_by) "
                "VALUES ('account:tt-main', :c, 'test', 'test') ON CONFLICT DO NOTHING"
            ),
            {"c": b"x" * 40},
        )
        conn.execute(
            text(
                "INSERT INTO publishing_destination "
                "(id, platform, brand_id, label, enabled, account_id) "
                "VALUES ('tiktok', 'tiktok', 'tiktok', 'tiktok', true, 'tt-main')"
            )
        )
    with engine.begin() as conn:
        publication.decide(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            decision="APPROVED",
            actor=OWNER,
        )
    refused("destination.platform_unsupported", production.hand_off, "tiktok")
    assert not production.rows("SELECT 1 FROM publication")


def test_the_latest_decision_governs_one_destination(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    production.decide()
    production.decide("REJECTED")
    refused("publication.not_approved", production.hand_off)
    approval_id = production.decide()
    refused("publication.not_approved", production.hand_off, "tiktok")
    done = production.hand_off()
    assert (done.approval_id, done.created) == (approval_id, True)
    again = production.hand_off()
    assert (again.publication_id, again.created) == (done.publication_id, False)
    refused("approval.already_handed_off", production.decide, "REJECTED")
    (row,) = production.rows("SELECT * FROM approval WHERE id = :i", i=approval_id)
    assert (row.decided_by, row.artifact_sha256, len(row.qc_result_ids)) == (
        OWNER.id,
        "a" * 64,
        1,
    )
    assert len(production.rows("SELECT 1 FROM audit_event WHERE action = 'approval.decided'")) == 3
    assert (
        len(production.rows("SELECT 1 FROM audit_event WHERE action = 'publication.handoff'")) == 1
    )


# --- the database holds the gate too ---------------------------------------------------------

_PUBLISH = text(
    "INSERT INTO publication (approval_id, artifact_id, destination, created_by) "
    "VALUES (:a, :v, :d, 'someone')"
)


def _database_refuses(engine: Engine, message: str, statement: Any, **params: Any) -> None:
    with pytest.raises(DBAPIError, match=message), engine.begin() as conn:
        conn.execute(statement, params)


def test_the_database_refuses_a_handoff_without_a_governing_approval(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    video = production.video
    _database_refuses(engine, "ve.publication_not_approved", _PUBLISH, a=1, v=video, d="youtube")
    rejected = production.decide("REJECTED")
    _database_refuses(
        engine, "ve.publication_not_approved", _PUBLISH, a=rejected, v=video, d="youtube"
    )
    superseded = production.decide()
    production.decide("REJECTED")
    _database_refuses(
        engine, "ve.publication_not_approved", _PUBLISH, a=superseded, v=video, d="youtube"
    )
    current = production.decide()
    # An approval of one destination says nothing about another.
    _database_refuses(engine, "ve.publication_not_approved", _PUBLISH, a=current, v=video, d="x")
    assert not production.rows("SELECT 1 FROM publication")


def test_decisions_and_handoffs_cannot_be_rewritten(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    approval_id = production.decide()
    production.hand_off()
    for table, change in (
        ("qc_result", "verdict = 'FAIL'"),
        ("approval", "decision = 'REJECTED'"),
        ("publication", "destination = 'x'"),
    ):
        _database_refuses(engine, f"ve.{table}_immutable", text(f"UPDATE {table} SET {change}"))
        _database_refuses(engine, f"ve.{table}_immutable", text(f"DELETE FROM {table}"))
        _database_refuses(engine, f"ve.{table}_immutable", text(f"TRUNCATE {table} CASCADE"))
    _database_refuses(
        engine,
        "ve.approval_after_handoff",
        text(
            "INSERT INTO approval (workflow_instance_id, artifact_id, artifact_sha256, "
            "destination, decision, decided_by, qc_result_ids) "
            "SELECT workflow_instance_id, artifact_id, artifact_sha256, destination, "
            "'REJECTED', 'someone', '[]' FROM approval WHERE id = :a"
        ),
        a=approval_id,
    )


def test_only_the_gate_module_writes_decisions_and_handoffs() -> None:
    root = Path(__file__).resolve().parents[2]
    writes = re.compile(r"insert\(\s*(approval|publication)\b|INSERT INTO (approval|publication)\b")
    writers = [
        str(path.relative_to(root))
        for area in ("services", "packages", "workers")
        for path in (root / area).rglob("*.py")
        if "migrations" not in path.parts and writes.search(path.read_text())
    ]
    assert writers == ["services/orchestrator/src/ve_orchestrator/publication.py"]


# --- more than one check ---------------------------------------------------------------------


def _record(production: Production, verdict: str, instance_task: UUID) -> None:
    """A further result about the same video, as a second QC task would record it."""
    written = promoted_artifact(production.engine, "qc.report")
    with production.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO qc_result (task_id, attempt_id, report_artifact_id, "
                "subject_artifact_id, checker, checker_version, verdict, findings) "
                "VALUES (:t, :a, :r, :s, 'media.qc', '1', :v, '[]')"
            ),
            {
                "t": instance_task,
                "a": production.attempt,
                "r": written,
                "s": production.video,
                "v": verdict,
            },
        )


def test_a_later_pass_never_hides_a_failure_of_another_check(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    check = task_ids(engine, production.instance)["check"]
    _record(production, "FAIL", check)
    # Another check of the same checker, with looser rules, passes afterwards.
    _record(production, "PASS", check)
    refused("approval.qc_failed", production.decide)


def test_a_check_from_another_production_is_not_enough_to_approve(engine: Engine) -> None:
    production = running_check(engine)
    production.complete(report(production.video))
    elsewhere = task_ids(engine, start_instance(engine, "reviewed"))["check"]
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE qc_result DISABLE TRIGGER qc_result_immutable"))
        conn.execute(text("UPDATE qc_result SET task_id = :t"), {"t": elsewhere})
    refused("approval.qc_missing", production.decide)
