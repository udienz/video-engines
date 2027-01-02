"""The automatic private handoff (issue #169): every condition, the database guard, and the
forced visibility. Each condition has a test that breaks only that condition."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from execsupport import at, promoted_artifact, ready_instagram, start_instance, task_ids
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from test_managed_configuration import KEY, OWNER, SECRET, _intake, add
from test_publication_gate import CFG, Production, report, running_check
from test_publishing import FakeAdapter, FakeStore, instance_of, run

from ve_orchestrator import credentials, destinations, notifications, publication, publishing
from ve_orchestrator.errors import ConflictError
from ve_orchestrator.execution.dispatch import dispatch_ready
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


@pytest.mark.parametrize("brand", ["science", destinations.EVERY_BRAND])
def test_a_qualifying_production_goes_out_once_with_its_policy_recorded(
    engine: Engine, brand: str
) -> None:
    made = production(engine, brand=brand)
    assert publication.auto_pass(engine) == 1
    assert publication.auto_pass(engine) == 0  # nothing more to do
    with engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM approval")).one()
        (handoff,) = conn.execute(text("SELECT * FROM publication")).all()
    assert (row.decision, row.decided_by) == ("AUTO_APPROVED", "system:automatic-private")
    assert row.policy["visibility"] == "private" and row.policy["publish_at"] is None
    assert row.policy["destination"] == "youtube-science" and row.policy["brand_id"] == brand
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
        # A failed check sends the production back for repair (D15), so the automatic pass
        # finds no finished production to consider and notes nothing.
        ({"verdict": "FAIL"}, None),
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


def test_a_channel_for_every_brand_leaves_a_brand_with_its_own_channel_alone(
    engine: Engine,
) -> None:
    """New: with two matches, the upload would land on both channels."""
    production(engine, brand=destinations.EVERY_BRAND)
    add(engine, "youtube-own", brand="science")
    assert publication.auto_pass(engine) == 0
    assert count(engine, "publication") == 0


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
        engine,
        platform="instagram",
        package={**PACKAGE, "target_platforms": ["instagram"]},
        credential=False,
    )
    ready_instagram(engine, "unused", "other")
    with engine.begin() as conn:
        destinations.change(conn, "youtube-science", actor=OWNER, account_id="ig-main")
    with pytest.raises(ConflictError) as refused, engine.begin() as conn:
        publication.auto_hand_off(conn, artifact_id=made.video, destination="youtube-science")
    assert refused.value.code == "auto.no_private_upload"


def test_tiktok_can_never_be_an_automatic_private_destination(engine: Engine) -> None:
    made = production(
        engine,
        platform="tiktok",
        brand="science",
        auto=False,
        credential=False,
        package={"brand_id": "science", "target_platforms": ["tiktok"]},
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publishing_account (id, platform, label, remote_id, verified_at) "
                "VALUES ('tt-main', 'tiktok', 'tt-main', '7000000000000000001', now())"
            )
        )
        conn.execute(
            text(
                "INSERT INTO credential (name, ciphertext, key_id, updated_by) "
                "VALUES ('account:tt-main', :c, 'test', 'test')"
            ),
            {"c": b"x" * 40},
        )
        destinations.change(conn, "youtube-science", actor=OWNER, account_id="tt-main")
    with pytest.raises(ConflictError) as refused, engine.begin() as conn:
        destinations.change(conn, "youtube-science", actor=OWNER, auto_private=True)
    assert refused.value.code == "auto.no_private_upload"
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE publishing_destination SET enabled = true, auto_private = true "
                "WHERE id = 'youtube-science'"
            )
        )
    assert publication.auto_pass(engine) == 0
    with pytest.raises(ConflictError) as refused, engine.begin() as conn:
        publication.auto_hand_off(conn, artifact_id=made.video, destination="youtube-science")
    assert refused.value.code == "auto.no_private_upload"
    assert count(engine, "approval") == 0 and count(engine, "publication") == 0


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


# --- Studio Videos: every publication waits for the owner (KEPUTUSAN D13) --------------------


def studio_video(
    engine: Engine,
    video_id: str,
    gate_policy: Any,
    owner: str = "studio",
    status: str = "approved_for_handoff",
    seq: int = 1,
    age_days: int = 0,
) -> None:
    """Make the package ``video_id`` (revision 1.0) a Studio Video with this ``gate_policy``
    (None: none). ``seq`` is its next package sequence: 1 makes 1.0 its latest package."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO studio_preset (preset_key, title, brand_id, format, defaults, "
                "source_sha) VALUES ('p', 'P', 'science', 'short', '{}'::jsonb, 'x') "
                "ON CONFLICT DO NOTHING"
            )
        )
        conn.execute(
            text("INSERT INTO studio_family (family_id, family_slug, title) VALUES (:f, :f, 'T')"),
            {"f": f"fam_{video_id.lower()}"},
        )
        conn.execute(
            text(
                "INSERT INTO studio_video (video_id, family_id, language, format, edition, "
                "preset_key, mode, owner, gate_policy, editorial_status, next_package_seq, "
                "updated_at) VALUES (:v, :f, 'id-ID', 'short', 'std', 'p', 'automatic', :o, "
                "CAST(:g AS jsonb), :st, :seq, now() - make_interval(days => :age))"
            ),
            {
                "v": video_id,
                "f": f"fam_{video_id.lower()}",
                "o": owner,
                "g": json.dumps(gate_policy or {}),
                "st": status,
                "seq": seq,
                "age": age_days,
            },
        )


def ready_messages(engine: Engine) -> list[Any]:
    with engine.begin() as conn:
        notifications.enqueue_ready_to_publish(conn, now=datetime.now(UTC))
    with engine.connect() as conn:
        return list(
            conn.execute(
                text("SELECT payload FROM notification WHERE kind = 'studio.ready_to_publish'")
            ).scalars()
        )


PUBLISH = {"mode": "automatic", "stop_at": "publish"}


READY = {"mode": "automatic", "stop_at": "ready"}


@pytest.mark.parametrize(
    ("gate_policy", "video"),
    [
        (PUBLISH, {}),  # a Video made before the rule still recorded "publish"
        (READY, {}),
        ({"mode": "automatic"}, {}),
        (None, {}),
        (PUBLISH, {"status": "rejected"}),
        (PUBLISH, {"seq": 2}),
    ],
)
def test_a_studio_video_never_goes_out_by_itself(
    engine: Engine, gate_policy: Any, video: dict[str, Any]
) -> None:
    """New: no Studio Video is a candidate for the automatic private upload, whatever its
    gate_policy, status, or package says; the owner's approval is the only way out."""
    made = production(engine)
    studio_video(engine, "PH-X-001", gate_policy, **video)
    assert publication.auto_pass(engine) == 0
    assert count(engine, "approval") == 0 and count(engine, "publication") == 0
    assert skipped(engine) == []  # not even considered, so a waiting Video fills no batch
    with pytest.raises(ConflictError) as refused, engine.begin() as conn:
        publication.auto_hand_off(conn, artifact_id=made.video, destination="youtube-science")
    assert refused.value.code == "auto.studio_waits_for_owner"
    assert count(engine, "approval") == 0


def test_a_waiting_studio_video_is_announced_to_the_owner(engine: Engine) -> None:
    """New: the owner hears about the Video that waits, once, and the message says why."""
    production(engine)
    studio_video(engine, "PH-X-001", PUBLISH)
    told = [{"video_id": "PH-X-001", "title": "t", "reason": "stop_at_ready"}]
    assert ready_messages(engine) == told
    assert ready_messages(engine) == told  # once, not on every pass
    message = notifications.format_message("studio.ready_to_publish", told[0], "https://ve.lan")
    assert message.splitlines()[0] == "Video siap terbit, menunggu persetujuan"
    assert message.splitlines()[-1] == "https://ve.lan/#/studio/PH-X-001"


def test_a_production_that_is_not_a_studio_video_still_goes_out_by_itself(engine: Engine) -> None:
    """Unchanged: the destination's opt-in alone decides for a production outside Studio."""
    made = production(engine)
    studio_video(engine, "PH-X-001", None, owner="git")
    assert publication.auto_pass(engine) == 1
    assert ready_messages(engine) == []
    with engine.connect() as conn:
        assert conn.execute(text("SELECT artifact_id FROM approval")).scalar_one() == made.video


def test_studio_videos_that_wait_never_fill_the_batch(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """New: a Studio Video waiting for the owner must not hold back another Video's upload."""
    monkeypatch.setattr(publication, "AUTO_BATCH", 1)
    older = production(engine)
    studio_video(engine, "PH-X-001", {"mode": "automatic", "stop_at": "ready"})
    instance = start_instance(engine, "reviewed")
    ids = task_ids(engine, instance)
    with engine.begin() as conn:
        dispatch_ready(conn, CFG, now=at(11))
    video = promoted_artifact(engine, "media.video")
    attempt, _ = older.worker.run(ids["render"], at(12), outputs={"video": video})
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET produced_by_attempt_id = :a WHERE id = :v"),
            {"a": attempt, "v": video},
        )
        dispatch_ready(conn, CFG, now=at(13))
    check = older.worker.current_attempt(ids["check"])
    claimed = older.worker.claim(check.id, at(14))
    older.worker.start(check.id, claimed.generation, at(15))
    Production(
        engine, instance, video, ids["check"], check.id, claimed.generation, older.worker
    ).complete(report(video))
    with engine.begin() as conn:
        credential = conn.execute(
            text("SELECT id FROM submitter_credential WHERE name = 'video-editorial'")
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO intake_record (package_id, package_revision, content_sha256, package, "
                "decision_record, decision_id, assets, warnings, submitter_credential_id, "
                "workflow_instance_id) VALUES ('PH-Y-002', '1.0', :h, CAST(:p AS jsonb), "
                "'{}'::jsonb, 'DEC-Y', '[]'::jsonb, '[]'::jsonb, :c, :i)"
            ),
            {
                "h": "b" * 64,
                "p": json.dumps({"id": "PH-Y-002", **PACKAGE}),
                "c": credential,
                "i": instance,
            },
        )
    # PH-Y-002 is a plain production: the waiting Studio Video above fills no batch slot.
    assert publication.auto_pass(engine) == 1
    with engine.connect() as conn:
        assert conn.execute(text("SELECT artifact_id FROM approval")).scalar_one() == video


def test_a_video_handed_to_a_destination_cannot_be_rejected_from_the_list(engine: Engine) -> None:
    """New: rejecting a sent Video closes it, so it must refuse once a destination got the bytes."""
    from ve_api.studio import owner

    made = production(engine)
    studio_video(engine, "PH-X-001", None)
    with engine.begin() as conn:
        assert owner._handed_off(conn, "PH-X-001") is False
        instance_id = instance_of(engine, made)
        digest = conn.execute(
            text("SELECT sha256 FROM artifact WHERE id = :a"), {"a": made.video}
        ).scalar_one()
        approval_id = conn.execute(
            text(
                "INSERT INTO approval (workflow_instance_id, artifact_id, artifact_sha256, "
                "destination, decision, decided_by, qc_result_ids) VALUES (:i, :a, :h, "
                "'youtube-science', 'APPROVED', 'owner:test', '[]'::jsonb) RETURNING id"
            ),
            {"i": instance_id, "a": made.video, "h": digest},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO publication (approval_id, artifact_id, destination, created_by) "
                "VALUES (:p, :a, 'youtube-science', 'owner:test')"
            ),
            {"p": approval_id, "a": made.video},
        )
        assert owner._handed_off(conn, "PH-X-001") is True
