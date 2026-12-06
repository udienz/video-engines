"""The automatic private handoff (issue #169): every condition, the database guard, and the
forced visibility. Each condition has a test that breaks only that condition."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from test_managed_configuration import KEY, OWNER, SECRET, _intake, add
from test_publication_gate import report, running_check
from test_publishing import FakeAdapter, FakeStore, instance_of, run

from ve_orchestrator import credentials, destinations, publication, publishing
from ve_orchestrator.errors import ConflictError
from ve_orchestrator.publishing import Remote
from ve_orchestrator.vault import Vault
from ve_persistence.audit import Actor

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
VAULT = Vault(KEY)
PACKAGE = {"brand_id": "science", "target_platforms": ["youtube"]}


def production(
    engine: Engine,
    *,
    package: dict[str, Any] | None = PACKAGE,
    verdict: str = "PASS",
    auto: bool = True,
    enabled: bool = True,
    credential: bool = True,
    platform: str = "youtube",
    brand: str = "science",
) -> Any:
    """A finished production whose destination may be set up in every way a test needs."""
    made = running_check(engine)
    made.complete(report(made.video, verdict))
    if package is not None:
        _intake(engine, instance_of(engine, made), package)
    add(engine, "youtube-science", platform=platform, brand=brand)
    with engine.begin() as conn:
        destinations.change(
            conn, "youtube-science", actor=OWNER, enabled=enabled, auto_private=auto
        )
        if credential:
            credentials.store(conn, VAULT, "destination:youtube-science", SECRET, actor=OWNER)
        credentials.store(conn, VAULT, publishing.YOUTUBE_CLIENT_ID, "client-1", actor=OWNER)
        credentials.store(conn, VAULT, publishing.YOUTUBE_CLIENT_SECRET, "secret-1", actor=OWNER)
    return made


def count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())


def skipped(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT after ->> 'code' AS c FROM audit_event WHERE action = 'approval.auto_skipped'"
            )
        ).all()
    return [r.c for r in rows]


def test_a_qualifying_production_goes_out_once_with_its_policy_recorded(engine: Engine) -> None:
    made = production(engine)
    assert publication.auto_pass(engine) == 1
    assert publication.auto_pass(engine) == 0  # nothing more to do
    with engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM approval")).one()
        (handoff,) = conn.execute(text("SELECT * FROM publication")).all()
    assert (row.decision, row.decided_by) == ("AUTO_APPROVED", "system:automatic-private")
    assert row.policy["visibility"] == "private" and row.policy["publish_at"] is None
    assert row.policy["destination"] == "youtube-science" and row.policy["brand_id"] == "science"
    assert row.qc_result_ids and handoff.created_by == "system:automatic-private"
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT action, actor_type FROM audit_event ORDER BY id")).all()
    events = [
        (e.action, e.actor_type)
        for e in rows
        if e.action in ("approval.decided", "publication.handoff")
    ]
    assert events == [("approval.decided", "system"), ("publication.handoff", "system")]
    assert str(made.video) == str(row.artifact_id)


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"auto": False}, None),  # off: the candidate query never offers it
        ({"enabled": False}, None),
        ({"credential": False}, "destination.credential_missing"),
        ({"platform": "instagram"}, None),  # a platform without a private upload
        ({"brand": "storytelling"}, None),  # another brand: no destination for this package
        ({"verdict": "FAIL"}, "approval.qc_failed"),
        ({"package": None}, None),  # no editorial package, nothing to route
        ({"package": {"brand_id": "science", "target_platforms": []}}, None),
        ({"package": {"target_platforms": ["youtube"]}}, None),  # no brand
    ],
)
def test_one_broken_condition_writes_no_decision_and_no_handoff(
    engine: Engine, changes: dict[str, Any], code: str | None
) -> None:
    production(engine, **changes)
    assert publication.auto_pass(engine) == 0
    assert count(engine, "approval") == 0 and count(engine, "publication") == 0
    if code is not None:
        assert skipped(engine) == [code]
        publication.auto_pass(engine)
        assert skipped(engine) == [code]  # noted once, not on every pass


def test_the_gate_itself_refuses_each_condition_when_called_directly(engine: Engine) -> None:
    made = production(engine, auto=False)
    with pytest.raises(ConflictError) as off, engine.begin() as conn:
        publication.auto_hand_off(conn, artifact_id=made.video, destination="youtube-science")
    assert off.value.code == "auto.not_enabled"
    with engine.begin() as conn:
        destinations.change(conn, "youtube-science", actor=OWNER, auto_private=True)
        publication.auto_hand_off(conn, artifact_id=made.video, destination="youtube-science")
    with pytest.raises(ConflictError) as again, engine.begin() as conn:
        publication.auto_hand_off(conn, artifact_id=made.video, destination="youtube-science")
    assert again.value.code == "approval.already_decided"


def test_an_earlier_owner_decision_is_never_overridden(engine: Engine) -> None:
    made = production(engine)
    with engine.begin() as conn:
        publication.decide(
            conn,
            artifact_id=made.video,
            destination="youtube-science",
            decision="REJECTED",
            actor=OWNER,
        )
    assert publication.auto_pass(engine) == 0
    assert count(engine, "publication") == 0 and count(engine, "approval") == 1


def test_a_platform_without_private_upload_is_refused_by_the_gate(engine: Engine) -> None:
    made = production(
        engine, platform="instagram", package={**PACKAGE, "target_platforms": ["instagram"]}
    )
    with pytest.raises(ConflictError) as refused, engine.begin() as conn:
        publication.auto_hand_off(conn, artifact_id=made.video, destination="youtube-science")
    assert refused.value.code == "auto.no_private_upload"


def test_people_and_tokens_still_cannot_approve_or_publish(engine: Engine) -> None:
    made = production(engine)
    for actor in (Actor("system", "system:automatic-private"), Actor("worker", "w-1")):
        with pytest.raises(ConflictError) as refused, engine.begin() as conn:
            publication.decide(
                conn,
                artifact_id=made.video,
                destination="youtube-science",
                decision="APPROVED",
                actor=actor,
            )
        assert refused.value.code == "approval.requires_owner"
        with pytest.raises(ConflictError) as handoff, engine.begin() as conn:
            publication.hand_off(
                conn, artifact_id=made.video, destination="youtube-science", actor=actor
            )
        assert handoff.value.code == "approval.requires_owner"


AUTO = "system:automatic-private"
PRIVATE = '{"visibility": "private", "publish_at": null}'


@pytest.mark.parametrize(
    ("decision", "decided_by", "policy"),
    [
        ("AUTO_APPROVED", AUTO, '{"visibility": "public", "publish_at": null}'),
        ("AUTO_APPROVED", AUTO, '{"visibility": "private", "publish_at": "2030-01-01T00:00:00Z"}'),
        ("AUTO_APPROVED", "someone", PRIVATE),
        ("AUTO_APPROVED", AUTO, None),
        ("APPROVED", AUTO, None),
        ("APPROVED", "someone", PRIVATE),
    ],
)
def test_the_constraint_itself_refuses_those_rows_before_any_handoff(
    engine: Engine, decision: str, decided_by: str, policy: str | None
) -> None:
    made = production(engine, auto=False)  # no automatic handoff, so no late-decision trigger
    with engine.connect() as conn:
        target = conn.execute(
            text(
                "SELECT t.workflow_instance_id AS i, a.sha256 AS s FROM artifact a "
                "JOIN task_attempt s ON s.id = a.produced_by_attempt_id "
                "JOIN task_instance t ON t.id = s.task_id WHERE a.id = :a"
            ),
            {"a": made.video},
        ).one()
    statement = text(
        "INSERT INTO approval (workflow_instance_id, artifact_id, artifact_sha256, destination, "
        "decision, decided_by, qc_result_ids, policy) VALUES (:i, :a, :s, 'youtube-science', "
        ":decision, :decided_by, '[]', CAST(:policy AS jsonb))"
    )
    params = {
        "i": target.i,
        "a": made.video,
        "s": target.s,
        "decision": decision,
        "decided_by": decided_by,
        "policy": policy,
    }
    with pytest.raises(DBAPIError) as refused, engine.begin() as conn:
        conn.execute(statement, params)
    assert "ck_approval_auto_policy" in str(refused.value)


def test_a_valid_automatic_row_is_accepted_by_the_constraint(engine: Engine) -> None:
    made = production(engine, auto=False)
    with engine.connect() as conn:
        target = conn.execute(
            text(
                "SELECT t.workflow_instance_id AS i, a.sha256 AS s FROM artifact a "
                "JOIN task_attempt s ON s.id = a.produced_by_attempt_id "
                "JOIN task_instance t ON t.id = s.task_id WHERE a.id = :a"
            ),
            {"a": made.video},
        ).one()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO approval (workflow_instance_id, artifact_id, artifact_sha256, "
                "destination, decision, decided_by, qc_result_ids, policy) VALUES (:i, :a, :s, "
                "'youtube-science', 'AUTO_APPROVED', :who, '[]', CAST(:policy AS jsonb))"
            ),
            {"i": target.i, "a": made.video, "s": target.s, "who": AUTO, "policy": PRIVATE},
        )
    assert count(engine, "approval") == 1


def test_the_automatic_upload_is_private_and_unscheduled_whatever_else_says(
    engine: Engine, tmp_path: Path
) -> None:
    production(engine)
    publication.auto_pass(engine)
    with engine.connect() as conn:
        publication_id = conn.execute(text("SELECT id FROM publication")).scalar_one()
    with engine.begin() as conn:  # a plan and a public global setting, as an owner might have left
        conn.execute(
            text(
                "INSERT INTO publication_plan (publication_id, overrides, publish_at, created_by) "
                "VALUES (:p, '{}'::jsonb, '2030-01-01T00:00:00Z', 'x')"
            ),
            {"p": publication_id},
        )
        conn.execute(
            text(
                "INSERT INTO app_setting (key, value, updated_by) "
                "VALUES ('publish.youtube.privacy', CAST('\"public\"' AS jsonb), 'x') "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
            )
        )
    video = tmp_path / "video.mp4"
    video.write_bytes(b"video")
    adapter = FakeAdapter(Remote("vid1", "https://www.youtube.com/watch?v=vid1"))
    assert run(engine, adapter, FakeStore(video)) == 1
    (_, options, _secrets) = adapter.calls[0]
    sent = adapter.calls[0][0]
    assert options.privacy == "private" and sent.publish_at is None


def test_an_automatic_upload_cannot_be_scheduled_by_a_retry(engine: Engine) -> None:
    production(engine)
    publication.auto_pass(engine)
    with engine.connect() as conn:
        publication_id = conn.execute(text("SELECT id FROM publication")).scalar_one()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publication_attempt (publication_id, state, error_code) "
                "VALUES (:p, 'FAILED', 'publish.error')"
            ),
            {"p": publication_id},
        )
    with pytest.raises(ConflictError) as refused, engine.begin() as conn:
        publishing.retry(
            conn,
            publication_id,
            actor=OWNER,
            reason="try again",
            publish_at=datetime(2030, 1, 1, tzinfo=UTC),
        )
    assert refused.value.code == "publication.auto_unschedulable"


def test_only_the_gate_module_can_write_an_automatic_decision() -> None:
    root = Path(__file__).resolve().parents[2]
    pattern = re.compile(r"AUTO_APPROVED")
    writers = [
        str(path.relative_to(root))
        for area in ("services", "workers", "apps")
        for path in (root / area).rglob("*.py")
        if "tests" not in path.parts and pattern.search(path.read_text())
    ]
    assert sorted(writers) == [
        "services/orchestrator/src/ve_orchestrator/publication.py",
        "services/orchestrator/src/ve_orchestrator/publishing.py",
    ]
