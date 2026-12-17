"""Linking the videos editorial made before video_id existed (issue #254)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from execsupport import OWNER
from sqlalchemy import Engine, text
from test_intake import Api
from test_publication_gate import Production, report, running_check
from test_publishing import FakeStore
from test_video_finality import (
    DESTINATION,
    FAMILY,
    PACKAGE,
    another_production,
    handed_off,
    ready,
    refused,
)
from test_video_finality import run as publish_run
from test_video_finality import store as store
from test_video_identity import api, codes  # noqa: F401  (``api`` is a fixture)

from ve_api import submitters
from ve_orchestrator import publication
from ve_orchestrator.publishing import Remote
from ve_persistence import video_backfill

pytestmark = [pytest.mark.integration, pytest.mark.maintenance]

OLD = "PH-OLD-001"
VIDEO = "old-video_id_short_std"
ROW = {
    "video_id": VIDEO,
    "family_slug": "old-video",
    "family_id": FAMILY,
    "topic_id": "TOP-OLD-001",
    "series_id": None,
    "episode_number": None,
    "language": "id-ID",
    "format": "short",
    "edition": "std",
    "aliases": [OLD, "DEL-OLD-001"],
}
TABLES = ("video_family", "video", "video_alias", "video_package")


def legacy_record(engine: Engine, production: Production, revision: str) -> Production:
    """An accepted package under the old ID: an intake_record, no video."""
    production.complete(report(production.video))
    package = {"id": OLD, "package_revision": revision, "title": "t", **PACKAGE}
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
                "v": OLD,
                "r": revision,
                "h": "a" * 64,
                "p": json.dumps(package),
                "d": f"DEC-OLD-{revision}",
                "c": credential,
                "i": production.instance,
            },
        )
    return production


def counts(engine: Engine) -> dict[str, int]:
    with engine.connect() as conn:
        return {t: conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one() for t in TABLES}


def backfill(engine: Engine, commit: bool) -> video_backfill.Report:
    with engine.connect() as conn:
        transaction = conn.begin()
        found = video_backfill.run(conn, [ROW])
        transaction.commit() if commit else transaction.rollback()
    return found


@pytest.fixture
def old(engine: Engine, store: FakeStore) -> tuple[Production, Production]:
    """Revision 1.5 was uploaded to YouTube; revision 1.6 was produced and waits."""
    ready(engine)
    first = legacy_record(engine, running_check(engine), "1.5")
    handed_off(engine, first)
    publish_run(engine, store, Remote("yt-old", "https://www.youtube.com/watch?v=yt-old"))
    second = legacy_record(engine, another_production(engine, first), "1.6")
    return first, second


def test_a_dry_run_reports_and_writes_nothing(
    engine: Engine, old: tuple[Production, Production]
) -> None:
    found = backfill(engine, commit=False)
    assert found.problems == []
    assert found.created == {"video_family": 1, "video": 1, "video_alias": 2, "video_package": 2}
    assert found.finalized == 1
    (entry,) = found.videos
    assert entry["packages"] == ["1.5", "1.6"]
    assert (entry["final"]["package_revision"], entry["final"]["remote_id"]) == ("1.5", "yt-old")
    assert counts(engine) == dict.fromkeys(TABLES, 0)


def test_the_backfill_links_every_package_and_finalizes_what_was_published(
    engine: Engine, old: tuple[Production, Production]
) -> None:
    first, _ = old
    with engine.connect() as conn:
        history = {
            t: conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()
            for t in ("intake_record", "approval", "publication", "publication_attempt")
        }
        published_at = conn.execute(
            text("SELECT min(occurred_at) FROM audit_event WHERE action = 'publication.published'")
        ).scalar_one()
    assert backfill(engine, commit=True).problems == []
    assert counts(engine) == {"video_family": 1, "video": 1, "video_alias": 2, "video_package": 2}
    with engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM video")).one()
        assert (row.final_package_revision, row.finalized_at) == ("1.5", published_at)
        assert row.final_publication_id is not None
        assert {
            t: conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one() for t in history
        } == history
        events = conn.execute(
            text("SELECT after FROM audit_event WHERE action = 'video.backfilled'")
        ).all()
    assert [e.after["finalized"] for e in events] == [1]
    # Running it again changes nothing.
    again = backfill(engine, commit=True)
    assert (
        again.problems == [] and again.created == dict.fromkeys(TABLES, 0) and again.finalized == 0
    )
    assert (
        first.rows("SELECT count(*) AS n FROM audit_event WHERE action = 'video.backfilled'")[0].n
        == 2
    )


def test_after_the_backfill_the_waiting_revision_cannot_be_approved(
    engine: Engine, old: tuple[Production, Production]
) -> None:
    _, second = old
    backfill(engine, commit=True)
    with engine.begin() as conn:
        refused(
            "approval.video_final",
            publication.decide,
            conn,
            artifact_id=second.video,
            destination=DESTINATION,
            decision="APPROVED",
            actor=OWNER,
        )


def test_a_map_of_several_distinct_videos_is_accepted(
    engine: Engine, old: tuple[Production, Production]
) -> None:
    other = {
        **ROW,
        "video_id": "other_id_short_std",
        "family_slug": "other",
        "family_id": FAMILY[:-1] + "Z",
        "aliases": ["PH-OTHER-001", "DEL-OTHER-001"],
    }
    with engine.connect() as conn:
        found = video_backfill.run(conn, [ROW, other])
        conn.rollback()
    assert found.problems == []
    assert found.created == {"video_family": 2, "video": 2, "video_alias": 4, "video_package": 2}


def test_a_map_that_clashes_with_the_data_is_refused_and_nothing_is_written(
    engine: Engine, old: tuple[Production, Production]
) -> None:
    other = {
        **ROW,
        "video_id": "x_id_short_std",
        "family_slug": "x",
        "family_id": FAMILY[:-1] + "Z",
    }
    with engine.connect() as conn:
        found = video_backfill.run(conn, [ROW, other])  # both claim the same aliases
        conn.rollback()
    assert found.problems == [
        f"{alias} appears in the map for {VIDEO} and x_id_short_std" for alias in ROW["aliases"]
    ]
    assert counts(engine) == dict.fromkeys(TABLES, 0)


def test_the_command_line_rolls_back_unless_told_to_apply(
    engine: Engine,
    old: tuple[Production, Production],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mapping = tmp_path / "map.json"
    mapping.write_text(json.dumps({"videos": [ROW]}))
    url = engine.url.render_as_string(hide_password=False).replace("+psycopg", "")
    monkeypatch.setenv("VE_DATABASE_URL", url)
    assert video_backfill.main(["--map", str(mapping)]) == 0
    assert counts(engine) == dict.fromkeys(TABLES, 0)
    assert video_backfill.main(["--map", str(mapping), "--apply"]) == 0
    assert counts(engine)["video"] == 1
    mapping.write_text(json.dumps({"videos": [{**ROW, "family_id": None}]}))
    assert video_backfill.main(["--map", str(mapping)]) == 2


# --- an old package ID after the backfill ------------------------------------------------------


def v1(api: Api, revision: str, decision: str) -> dict[str, Any]:  # noqa: F811
    return api.package(
        package__package_revision=revision,
        package__decision__decision_id=decision,
        decision_record__package_revision=revision,
        decision_record__decision_id=decision,
    )


def test_a_new_revision_under_an_old_id_joins_its_video_until_the_video_is_final(
    api: Api,  # noqa: F811
) -> None:
    assert api.submit(api.package()).status_code == 201  # PH-DEMO-001 1.0, before the backfill
    row = {**ROW, "aliases": ["PH-DEMO-001", "DEL-DEMO-001"]}
    with api.engine.begin() as conn:
        assert video_backfill.run(conn, [row]).problems == []
    assert api.rows("SELECT package_revision FROM video_package") != []
    accepted = api.submit(v1(api, "1.1", "DEC-2"))
    assert accepted.status_code == 201, accepted.text
    revisions = [r.package_revision for r in api.rows("SELECT * FROM video_package ORDER BY 1")]
    assert revisions == ["1.0", "1.1"]
    assert api.submit(v1(api, "2.0", "DEC-2B")).status_code == 201
    back = api.submit(v1(api, "1.2", "DEC-2C"))
    assert back.status_code == 409 and codes(back) == ["intake.revision_regressed"]
    zero = api.submit(v1(api, "0.9", "DEC-0"))
    assert zero.status_code == 422 and codes(zero) == ["intake.video_revision_invalid"]
    with api.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE video SET finalized_at = now(), final_publication_id = :p, "
                "final_package_revision = '1.0'"
            ),
            {"p": _any_publication(conn)},
        )
    again = api.submit(v1(api, "3.0", "DEC-3"))
    assert again.status_code == 409 and codes(again) == ["intake.video_final"]
    assert len(api.rows("SELECT * FROM intake_record")) == 3


def _any_publication(conn: Any) -> Any:
    """A publication row to point finality at, for a test that does not publish."""
    conn.execute(text("SET session_replication_role = replica"))
    try:
        return conn.execute(
            text(
                "INSERT INTO publication (id, approval_id, artifact_id, destination, created_by) "
                "VALUES (gen_random_uuid(), 0, gen_random_uuid(), 'x', 'x') RETURNING id"
            )
        ).scalar_one()
    finally:
        conn.execute(text("SET session_replication_role = origin"))


def test_a_video_is_read_by_an_old_id(api: Api) -> None:  # noqa: F811
    assert api.submit(api.package()).status_code == 201
    row = {**ROW, "aliases": ["PH-DEMO-001", "DEL-DEMO-001"]}
    with api.engine.begin() as conn:
        video_backfill.run(conn, [row])
    for name in ("PH-DEMO-001", "DEL-DEMO-001", VIDEO):
        answer = api.client.get(f"/v1/videos/{name}", headers=api.headers)
        assert answer.status_code == 200, answer.text
        assert answer.json()["video_id"] == VIDEO
    assert [p["package_revision"] for p in answer.json()["packages"]] == ["1.0"]
