"""A video is final at its first upload to the brand's YouTube destination (issue #252)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from execsupport import (
    OWNER,
    at,
    promoted_artifact,
    ready_destination,
    ready_instagram,
    start_instance,
    task_ids,
)
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_publication_gate import CFG, Production, report, running_check
from test_publishing import VAULT, FakeAdapter, FakeStore
from test_tiktok_publishing import (
    ACCOUNT,
    mp4_bytes,  # noqa: F401
    storage,  # noqa: F401
    with_video,
)

# Fixtures imported by name are "redefined" by the tests that take them.
# ruff: noqa: F811
from ve_api import inventory_videos, submitters
from ve_api.intake import _register_video
from ve_contracts.models import EditorialHandoffV2
from ve_orchestrator import (
    credentials,
    publication,
    publishing,
    publishing_accounts,
    video_finality,
)
from ve_orchestrator.errors import ConflictError, UnprocessableError
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_orchestrator.publishing import Remote, UploadError
from ve_persistence import audit

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
FAMILY = "fam_01JF9Q3T6Z8M2K4N7P5R1V0WXY"
VIDEO = "fractal-pola-alam_id_short_std"
DESTINATION = "youtube"  # ready_destination: platform youtube, brand "youtube"
PACKAGE = {"brand_id": "youtube", "target_platforms": ["youtube"]}


def another_production(engine: Engine, first: Production) -> Production:
    """A second finished production of the same workflow, checked by the same worker."""
    instance = start_instance(engine, "reviewed")
    ids = task_ids(engine, instance)
    worker = first.worker
    with engine.begin() as conn:
        dispatch_ready(conn, CFG, now=at(1))
    video = promoted_artifact(engine, "media.video")
    attempt, _ = worker.run(ids["render"], at(2), outputs={"video": video})
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET produced_by_attempt_id = :a WHERE id = :v"),
            {"a": attempt, "v": video},
        )
        dispatch_ready(conn, CFG, now=at(3))
    check = worker.current_attempt(ids["check"])
    claimed = worker.claim(check.id, at(4))
    worker.start(check.id, claimed.generation, at(5))
    return Production(engine, instance, video, ids["check"], check.id, claimed.generation, worker)


def of_video(
    engine: Engine, production: Production, revision: str = "1.0", video_revision: int = 1
) -> Production:
    """Make a finished production the given revision of VIDEO, as intake v2 would."""
    production.complete(report(production.video))
    package = {"id": VIDEO, "package_revision": revision, "title": "t", **PACKAGE}
    with engine.begin() as conn:
        credential = conn.execute(
            text("SELECT id FROM submitter_credential WHERE name = 'video-editorial' LIMIT 1")
        ).scalar()
        if credential is None:
            submitters.enroll_submitter(conn, "video-editorial")
            credential = conn.execute(
                text("SELECT id FROM submitter_credential WHERE name = 'video-editorial'")
            ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO intake_record (package_id, package_revision, content_sha256, package, "
                "decision_record, decision_id, assets, warnings, submitter_credential_id, "
                "workflow_instance_id) VALUES (:v, :r, :h, CAST(:p AS jsonb), '{}'::jsonb, :d, "
                "'[]'::jsonb, '[]'::jsonb, :c, :i)"
            ),
            {
                "v": VIDEO,
                "r": revision,
                "h": "a" * 64,
                "p": json.dumps(package),
                "d": f"DEC-{revision}",
                "c": credential,
                "i": production.instance,
            },
        )
        conn.execute(
            text(
                "INSERT INTO video_family (family_id, family_slug, topic_id) "
                "VALUES (:f, 'fractal-pola-alam', 'TOP-FRACTAL-001') ON CONFLICT DO NOTHING"
            ),
            {"f": FAMILY},
        )
        conn.execute(
            text(
                "INSERT INTO video (video_id, family_id, lang, language, format, edition) "
                "VALUES (:v, :f, 'id', 'id-ID', 'short', 'std') ON CONFLICT DO NOTHING"
            ),
            {"v": VIDEO, "f": FAMILY},
        )
        conn.execute(
            text(
                "INSERT INTO video_package (package_id, package_revision, video_id, video_revision) "
                "VALUES (:v, :r, :v, :n)"
            ),
            {"v": VIDEO, "r": revision, "n": video_revision},
        )
    return production


def ready(engine: Engine) -> None:
    ready_destination(engine, DESTINATION)
    with engine.begin() as conn:
        credentials.store(conn, VAULT, f"destination:{DESTINATION}", "refresh", actor=OWNER)
        credentials.store(conn, VAULT, publishing.YOUTUBE_CLIENT_ID, "client-1", actor=OWNER)
        credentials.store(conn, VAULT, publishing.YOUTUBE_CLIENT_SECRET, "secret-1", actor=OWNER)


def handed_off(engine: Engine, production: Production) -> UUID:
    production.decide(destination=DESTINATION)
    return production.hand_off(DESTINATION).publication_id


@pytest.fixture
def store(tmp_path: Path) -> FakeStore:
    path = tmp_path / "video.mp4"
    path.write_bytes(b"video")
    return FakeStore(path)


@pytest.fixture
def first(engine: Engine) -> Production:
    ready(engine)
    return of_video(engine, running_check(engine))


def run(engine: Engine, store: FakeStore, *outcomes: Any, at_: datetime = NOW) -> FakeAdapter:
    adapter = FakeAdapter(*outcomes)
    publishing.run_pass(engine, VAULT, {"youtube": adapter}, store, now=at_)  # type: ignore[dict-item,arg-type]
    return adapter


def video_row(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM video WHERE video_id = :v"), {"v": VIDEO}).one()


def attempt_of(engine: Engine, publication_id: UUID) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT * FROM publication_attempt WHERE publication_id = :p"),
            {"p": publication_id},
        ).one()


def refused(code: str, call: Any, *args: Any, **kwargs: Any) -> None:
    with pytest.raises(ConflictError) as caught:
        call(*args, **kwargs)
    assert caught.value.code == code


def finalize(engine: Engine, first: Production, store: FakeStore) -> UUID:
    publication_id = handed_off(engine, first)
    run(engine, store, Remote("yt-1", "https://www.youtube.com/watch?v=yt-1"))
    return publication_id


# --- becoming final ----------------------------------------------------------------------------


def test_the_inventory_lists_a_final_video_and_names_the_upload_that_made_it_final(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    def page(final: bool) -> list[str]:
        with engine.connect() as conn:
            return [
                v.video_id
                for v in inventory_videos.list_videos(
                    conn,
                    topic_id=None,
                    series_id=None,
                    family_id=None,
                    lang=None,
                    format=None,
                    final=final,
                    page=1,
                    page_size=100,
                ).items
            ]

    assert page(True) == [] and page(False) == [VIDEO]
    publication_id = finalize(engine, first, store)
    assert page(True) == [VIDEO] and page(False) == []
    with engine.connect() as conn:
        detail = inventory_videos.get_video(conn, VIDEO)
    assert detail is not None
    assert detail.video.final_publication_id == publication_id
    assert detail.video.finalized_at is not None


def test_the_first_youtube_upload_makes_the_video_final(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    assert video_row(engine).finalized_at is None
    publication_id = finalize(engine, first, store)
    row = video_row(engine)
    assert row.finalized_at is not None
    assert (row.final_publication_id, row.final_package_revision) == (publication_id, "1.0")
    events = first.rows("SELECT after FROM audit_event WHERE action = 'video.finalized'")
    assert [e.after["video_id"] for e in events] == [VIDEO]


@pytest.mark.parametrize("platform", ["instagram", "tiktok"])
def test_an_upload_elsewhere_does_not_make_the_video_final(
    engine: Engine, first: Production, platform: str
) -> None:
    publication_id = handed_off(engine, first)
    with engine.begin() as conn:
        conn.execute(text("UPDATE publishing_destination SET platform = :p"), {"p": platform})
        assert video_finality.on_published(conn, publication_id) is False
    assert video_row(engine).finalized_at is None


def test_two_successes_at_once_give_one_finality(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    one = handed_off(engine, first)
    run(engine, store, UploadError("publish.quota_exceeded"))  # retry wait, then:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE publication_attempt SET state = 'FAILED', next_attempt_at = NULL")
        )
    second = of_video(engine, another_production(engine, first), "1.1")
    two = handed_off(engine, second)

    def publish(publication_id: UUID) -> bool:
        with engine.begin() as conn:
            return video_finality.on_published(conn, publication_id)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(publish, [one, two]))
    assert sorted(results) == [False, True]
    assert video_row(engine).final_publication_id in (one, two)


def test_a_late_success_does_not_move_finality(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    publication_id = finalize(engine, first, store)
    before = video_row(engine)
    with engine.begin() as conn:
        assert video_finality.on_published(conn, publication_id) is False
    after = video_row(engine)
    assert (after.finalized_at, after.final_publication_id) == (
        before.finalized_at,
        before.final_publication_id,
    )


# --- after finality ----------------------------------------------------------------------------


def test_a_final_video_takes_no_new_revision_approval_or_handoff(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    finalize(engine, first, store)
    second = another_production(engine, first)
    second.complete(report(second.video))
    with pytest.raises(DBAPIError, match=r"ve\.video_final"):
        of_video(engine, second, "1.1")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM video_package")).scalar() == 1


def test_intake_refuses_a_package_of_a_final_video(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    finalize(engine, first, store)
    package = EditorialHandoffV2.model_validate(
        {
            "id": VIDEO,
            "revision": "2",
            "status": "APPROVED_FOR_HANDOFF",
            "title": "t",
            "package_revision": "2.0",
            "video_revision": 2,
            "family_id": FAMILY,
            "family_slug": "fractal-pola-alam",
            "topic_id": "TOP-FRACTAL-001",
            "language": "id-ID",
            "format": "short",
            "edition": "std",
            "assets": [],
            "decision": {"outcome": "AUTO_ACCEPT"},
        }
    )
    with engine.begin() as conn:
        issues = _register_video(conn, package)
    assert [i.code for i in issues] == ["intake.video_final"]


def test_a_final_video_sends_only_its_own_file_and_only_to_another_platform(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    ready_instagram(engine, "ig", DESTINATION)
    second = of_video(engine, another_production(engine, first), "1.1")
    finalize(engine, second, store)
    # Other content of the same video is refused.
    with pytest.raises(ConflictError) as caught:
        first.decide(destination="ig")
    assert caught.value.code == "approval.superseded_revision"
    # The published file is refused on YouTube, and accepted elsewhere, once.
    with pytest.raises(ConflictError) as caught:
        second.decide(destination="youtube-3")
    assert caught.value.code == "approval.video_final"
    second.decide(destination="ig")
    assert second.hand_off("ig").created
    assert not second.hand_off("ig").created
    # The database refuses the rest even without the check in the code.
    for production, destination in ((second, "youtube-3"), (first, "ig")):
        with pytest.raises(DBAPIError, match=r"ve\.video_final"), engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO approval (workflow_instance_id, artifact_id, artifact_sha256, "
                    "destination, decision, decided_by, qc_result_ids) "
                    "SELECT :i, :a, sha256, :d, 'APPROVED', 'owner', '[]'::jsonb "
                    "FROM artifact WHERE id = :a"
                ),
                {"i": production.instance, "a": production.video, "d": destination},
            )


@pytest.mark.ffmpeg
def test_a_final_video_refuses_native_tiktok_without_new_revision_or_backfill(
    engine: Engine, store: FakeStore, storage: Any, mp4_bytes: bytes
) -> None:
    ready(engine)
    ready_instagram(engine, "ig", "youtube")
    with engine.begin() as conn:
        publishing_accounts.create(
            conn, account_id=ACCOUNT, platform="tiktok", label="TikTok", actor=OWNER
        )
    production = with_video(engine, storage, mp4_bytes)
    with engine.begin() as conn:
        conn.execute(text("UPDATE publishing_destination SET enabled = true WHERE id = 'tiktok'"))
        conn.execute(
            text(
                "UPDATE publishing_account SET remote_id = '7000000000000000001', "
                "verified_at = now() WHERE id = :a"
            ),
            {"a": ACCOUNT},
        )
        for name in ("destination:tiktok", f"account:{ACCOUNT}"):
            conn.execute(
                text(
                    "INSERT INTO credential (name, ciphertext, key_id, updated_by) "
                    "VALUES (:n, :c, 'test', 'test') ON CONFLICT DO NOTHING"
                ),
                {"n": name, "c": b"x" * 40},
            )
    youtube_id = handed_off(engine, production)
    run(engine, store, Remote("yt-1", "https://www.youtube.com/watch?v=yt-1"))
    before = video_row(engine)
    assert before.finalized_at is not None and before.final_publication_id == youtube_id
    with engine.connect() as conn:
        master_sha = conn.execute(
            text("SELECT sha256 FROM artifact WHERE id = :a"), {"a": production.video}
        ).scalar_one()
        packages = conn.execute(text("SELECT count(*) FROM video_package")).scalar_one()

    plan: Any = SimpleNamespace()
    with pytest.raises(ConflictError) as caught, engine.begin() as conn:
        publication.decide(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            decision="APPROVED",
            actor=OWNER,
        )
        publication.hand_off(
            conn,
            artifact_id=production.video,
            destination="tiktok",
            actor=OWNER,
            target_plan=plan,
        )
    assert caught.value.code == "tiktok.native_disabled"

    with engine.begin() as conn:
        publication.decide(
            conn,
            artifact_id=production.video,
            destination="ig",
            decision="APPROVED",
            actor=OWNER,
        )
        instagram = publication.hand_off(
            conn,
            artifact_id=production.video,
            destination="ig",
            actor=OWNER,
        )
    assert instagram.created
    with engine.connect() as conn:
        destinations = list(
            conn.execute(
                text(
                    "SELECT destination FROM publication WHERE artifact_id = :a ORDER BY destination"
                ),
                {"a": production.video},
            ).scalars()
        )
        after_sha = conn.execute(
            text("SELECT sha256 FROM artifact WHERE id = :a"), {"a": production.video}
        ).scalar_one()
        still_packages = conn.execute(text("SELECT count(*) FROM video_package")).scalar_one()
        posts = conn.execute(text("SELECT count(*) FROM tiktok_post_id")).scalar_one()
        finalized = conn.execute(
            text("SELECT count(*) FROM audit_event WHERE action = 'video.finalized'")
        ).scalar_one()
    # Native TikTok was refused; the other approved target still has its handoff.
    assert destinations == ["ig", "youtube"]
    assert (after_sha, still_packages, posts) == (master_sha, packages, 0)
    after = video_row(engine)
    assert (after.finalized_at, after.final_publication_id) == (
        before.finalized_at,
        before.final_publication_id,
    )
    assert finalized == 1


def test_a_rejection_of_a_final_video_is_still_recorded(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    second = of_video(engine, another_production(engine, first), "1.1")
    finalize(engine, second, store)
    second.decide("REJECTED", destination="youtube-3")


def test_finality_and_identity_never_change(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    finalize(engine, first, store)
    for statement, code in (
        ("UPDATE video SET finalized_at = now()", "ve.video_final"),
        ("UPDATE video SET final_package_revision = '9.9'", "ve.video_final"),
        ("UPDATE video SET language = 'en'", "ve.video_identity_immutable"),
        ("DELETE FROM video", "ve.video_identity_immutable"),
    ):
        with pytest.raises(DBAPIError, match=code.replace(".", r"\.")), engine.begin() as conn:
            conn.execute(text(statement))


# --- one handoff at a time ---------------------------------------------------------------------


def test_one_handoff_per_video_and_destination_until_it_fails(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    handed_off(engine, first)
    second = of_video(engine, another_production(engine, first), "1.1")
    second.decide(destination=DESTINATION)
    refused("publication.video_active", second.hand_off, DESTINATION)
    run(engine, store, UploadError("publish.rejected"))
    assert second.hand_off(DESTINATION).created


def test_automatic_handoff_skips_a_final_video_and_one_in_progress(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE publishing_destination SET auto_private = true"))
    assert publication.auto_pass(engine) == 1
    second = of_video(engine, another_production(engine, first), "1.1")
    assert publication.auto_pass(engine) == 0  # the first handoff is still in progress
    run(engine, store, Remote("yt-1", "https://www.youtube.com/watch?v=yt-1"))
    assert video_row(engine).finalized_at is not None
    assert publication.auto_pass(engine) == 0  # final
    assert second.rows("SELECT * FROM approval WHERE artifact_id = :a", a=second.video) == []


# --- uncertain uploads -------------------------------------------------------------------------


def test_an_interrupted_upload_is_uncertain_and_cannot_be_retried(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    publication_id = handed_off(engine, first)
    adapter = run(engine, store, UploadError("publish.upload_interrupted"))
    row = attempt_of(engine, publication_id)
    assert (row.state, row.error_code) == ("UNCERTAIN", "publish.upload_interrupted")
    run(engine, store, at_=NOW + timedelta(days=1))
    assert len(adapter.calls) == 1
    with engine.begin() as conn:
        refused(
            "publication.not_failed",
            publishing.retry,
            conn,
            publication_id,
            actor=OWNER,
            reason="try again",
        )
    second = of_video(engine, another_production(engine, first), "1.1")
    second.decide(destination=DESTINATION)
    refused("publication.video_active", second.hand_off, DESTINATION)


def test_the_owner_says_it_never_arrived_and_may_then_retry(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    publication_id = handed_off(engine, first)
    run(engine, store, UploadError("publish.upload_interrupted"))
    with engine.begin() as conn:
        publishing.resolve(
            conn, publication_id, uploaded=False, remote_id=None, actor=OWNER, reason="not there"
        )
    assert attempt_of(engine, publication_id).state == "FAILED"
    with engine.begin() as conn:
        publishing.retry(conn, publication_id, actor=OWNER, reason="again")
    assert attempt_of(engine, publication_id).state == "RETRY_WAIT"
    assert "publication.resolved" in [
        r.action for r in first.rows("SELECT action FROM audit_event")
    ]


def test_the_owner_says_it_arrived_and_the_video_is_final(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    publication_id = handed_off(engine, first)
    run(engine, store, UploadError("publish.upload_interrupted"))
    with engine.begin() as conn:
        publishing.resolve(
            conn, publication_id, uploaded=True, remote_id="yt-9", actor=OWNER, reason="found it"
        )
    row = attempt_of(engine, publication_id)
    assert (row.state, row.remote_id, row.remote_url) == (
        "PUBLISHED",
        "yt-9",
        "https://www.youtube.com/watch?v=yt-9",
    )
    assert video_row(engine).final_publication_id == publication_id
    with engine.begin() as conn:
        refused(
            "publication.not_uncertain",
            publishing.resolve,
            conn,
            publication_id,
            uploaded=False,
            remote_id=None,
            actor=OWNER,
            reason="twice",
        )


def test_resolving_needs_a_person_and_a_video_id_when_uploaded(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    publication_id = handed_off(engine, first)
    run(engine, store, UploadError("publish.upload_interrupted"))
    with engine.begin() as conn:
        with pytest.raises(UnprocessableError) as caught:
            publishing.resolve(
                conn, publication_id, uploaded=True, remote_id=None, actor=OWNER, reason="found"
            )
        assert caught.value.code == "publication.remote_id_required"
        refused(
            "approval.requires_owner",
            publishing.resolve,
            conn,
            publication_id,
            uploaded=False,
            remote_id=None,
            actor=audit.Actor("system", "x"),
            reason="no",
        )


def test_a_platform_video_id_is_recorded_once(
    engine: Engine, first: Production, store: FakeStore
) -> None:
    one = handed_off(engine, first)
    run(engine, store, UploadError("publish.rejected"))
    second = of_video(engine, another_production(engine, first), "1.1")
    handed_off(engine, second)
    run(engine, store, Remote("yt-1", "https://www.youtube.com/watch?v=yt-1"))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE publication_attempt SET state = 'PUBLISHED', remote_id = 'yt-1' "
                "WHERE publication_id = :p"
            ),
            {"p": one},
        )
