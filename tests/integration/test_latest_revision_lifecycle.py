"""Latest active revision per Video: supersession, owner views, and the approval gate."""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from execsupport import (
    FakeWorker,
    at,
    chain_definition,
    promoted_artifact,
    publish,
    ready_destination,
    start_instance,
    task_ids,
)
from fastapi.testclient import TestClient
from sqlalchemy import Engine, insert, text
from test_intake import Api, make_client
from test_owner_api import _settings
from test_owner_operations import CSRF, ORIGIN, SESSION, Owner
from test_publication_gate import CFG, Production, definition, report

from ve_api.app import create_app
from ve_artifacts import FilesystemStore
from ve_orchestrator import app_settings, digests, supersession
from ve_orchestrator.artifacts import StorageSettings
from ve_orchestrator.execution.dispatch import dispatch_ready
from ve_persistence import audit
from ve_persistence.schema import (
    intake_record,
    owner_session,
    submitter_credential,
    video,
    video_family,
    video_package,
)

pytestmark = pytest.mark.integration

FAMILY = "fam_01JF9Q3T6Z8M2K4N7P5R1V0WXY"
OTHER_FAMILY = "fam_01JF9Q3T6Z8M2K4N7P5R1V0WXZ"
VIDEO = "fractal-pola-alam_id_short_std"
OTHER_VIDEO = "fractal-pola-alam_en_short_std"
OTHER_FAMILY_VIDEO = "kincir-angin_id_short_std"


@dataclass
class World:
    intake: Api
    owner: Owner
    engine: Engine
    store: FilesystemStore
    url: str

    def v2(self, video_id: str = VIDEO, family_id: str = FAMILY, **changes: Any) -> dict[str, Any]:
        document = self.intake.package()
        package = document["package"]
        package.pop("deliverable_id")
        slug, lang, form, edition = video_id.split("_")
        package.update(
            id=video_id,
            family_id=family_id,
            family_slug=slug,
            topic_id="TOP-FRACTAL-001",
            series_id="SER-FRACTAL-001",
            episode_number=3,
            language={"id": "id-ID", "en": "en-US", "ar": "ar"}.get(lang, lang),
            format=form,
            edition=edition,
            video_revision=1,
            package_revision="1.0",
        )
        package.update(changes)
        for key in [k for k, v in changes.items() if v is None]:
            del package[key]
        document["schema_version"] = 2
        record = document["decision_record"]
        record["package_id"] = video_id
        record["package_revision"] = package["package_revision"]
        decision = f"DEC-{video_id}-{package['package_revision']}"
        record["decision_id"] = package["decision"]["decision_id"] = decision
        return document

    def accept(self, document: dict[str, Any], status: int = 201) -> dict[str, Any]:
        response = self.intake.submit(document)
        assert response.status_code == status, response.text
        body: dict[str, Any] = response.json()
        return body

    def instance_row(self, instance_id: str) -> Any:
        with self.engine.connect() as conn:
            return conn.execute(
                text("SELECT * FROM workflow_instance WHERE id = :id"), {"id": instance_id}
            ).one()


@pytest.fixture
def world(fresh_database_url: str, engine: Engine, tmp_path: Path) -> Iterator[World]:
    publish(engine, "production", chain_definition(1, with_artifacts=False))
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    ready_destination(engine, "youtube")
    with engine.begin() as conn:
        conn.execute(
            owner_session.insert().values(
                token_sha256=hashlib.sha256(SESSION.encode()).hexdigest(),
                csrf_sha256=hashlib.sha256(CSRF.encode()).hexdigest(),
                subject="owner-sub",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
    owner_app = create_app(
        _settings(fresh_database_url), StorageSettings(dir=store.root, provider="test")
    )
    with (
        make_client(fresh_database_url, store.root) as intake_client,
        TestClient(owner_app, base_url=ORIGIN) as owner_client,
    ):
        owner_client.cookies.set("ve_owner_session", SESSION, domain="lan.internal", path="/")
        owner_client.cookies.set("ve_owner_csrf", CSRF, domain="lan.internal", path="/")
        yield World(
            Api(intake_client, engine, store),
            Owner(owner_client, engine, store),
            engine,
            store,
            fresh_database_url,
        )


def attach_video(
    engine: Engine,
    *,
    video_id: str,
    package_id: str,
    package_revision: str,
    video_revision: int,
    instance_id: UUID,
    family_id: str = FAMILY,
) -> None:
    """Record an accepted revision for an existing instance, as intake acceptance would."""
    slug, lang, form, edition = video_id.split("_")
    with engine.begin() as conn:
        credential_id = conn.execute(
            insert(submitter_credential)
            .values(
                name=f"submitter-{video_id}",
                token_sha256=hashlib.sha256(f"{video_id}{package_revision}".encode()).hexdigest(),
            )
            .returning(submitter_credential.c.id)
        ).scalar_one()
        if (
            conn.execute(
                text("SELECT 1 FROM video_family WHERE family_id = :f"), {"f": family_id}
            ).first()
            is None
        ):
            conn.execute(
                insert(video_family).values(
                    family_id=family_id,
                    family_slug=slug,
                    topic_id="TOP-FRACTAL-001",
                    series_id="SER-FRACTAL-001",
                    episode_number=3,
                )
            )
        if (
            conn.execute(text("SELECT 1 FROM video WHERE video_id = :v"), {"v": video_id}).first()
            is None
        ):
            conn.execute(
                insert(video).values(
                    video_id=video_id,
                    family_id=family_id,
                    lang=lang,
                    language=f"{lang}-ID" if lang == "id" else lang,
                    format=form,
                    edition=edition,
                )
            )
        conn.execute(
            insert(intake_record).values(
                package_id=package_id,
                package_revision=package_revision,
                content_sha256=hashlib.sha256(
                    f"{package_id}{package_revision}".encode()
                ).hexdigest(),
                package={"title": "Judul", "brand_id": "youtube"},
                decision_record={"decision_id": f"DEC-{video_revision}-{package_revision}"},
                decision_id=f"DEC-{video_revision}-{package_revision}",
                assets=[],
                warnings=[],
                submitter_credential_id=credential_id,
                workflow_instance_id=instance_id,
            )
        )
        conn.execute(
            insert(video_package).values(
                package_id=package_id,
                package_revision=package_revision,
                video_id=video_id,
                video_revision=video_revision,
            )
        )


def production(engine: Engine, key: str) -> Production:
    """A reviewed production whose render output exists and whose check is running."""
    instance = start_instance(engine, key)
    ids = task_ids(engine, instance)
    worker = FakeWorker.register(engine, CFG, name=f"w-{uuid4().hex[:8]}")
    with engine.begin() as conn:
        dispatch_ready(conn, CFG, now=at(1))
    video_artifact = promoted_artifact(engine, "media.video")
    attempt, _ = worker.run(ids["render"], at(2), outputs={"video": video_artifact})
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE artifact SET produced_by_attempt_id = :a WHERE id = :v"),
            {"a": attempt, "v": video_artifact},
        )
        dispatch_ready(conn, CFG, now=at(3))
    check = worker.current_attempt(ids["check"])
    claimed = worker.claim(check.id, at(4))
    worker.start(check.id, claimed.generation, at(5))
    return Production(
        engine, instance, video_artifact, ids["check"], check.id, claimed.generation, worker
    )


# --- acceptance supersedes the earlier production ----------------------------------------------


def test_accepting_a_new_revision_supersedes_the_earlier_production(world: World) -> None:
    first = world.accept(world.v2())["workflow_instance_id"]
    second = world.accept(world.v2(package_revision="1.1"))["workflow_instance_id"]
    old = world.instance_row(first)
    new = world.instance_row(second)
    assert old.superseded_at is not None
    with world.engine.connect() as conn:
        report = digests.summary(conn, at(-86400), at(86400), app_settings.NOTIFY_DEFAULTS, False)
        assert "Video baru: 1" in report and "Video selesai: 0" in report
    assert old.superseded_by_instance_id == new.id
    assert old.state in ("CANCEL_REQUESTED", "CANCELLED")
    assert new.superseded_at is None


def test_accepting_the_same_revision_again_changes_nothing(world: World) -> None:
    document = world.v2()
    first = world.accept(document)["workflow_instance_id"]
    again = world.accept(document, status=200)
    assert again["replayed"] is True
    assert again["workflow_instance_id"] == first
    assert world.instance_row(first).superseded_at is None
    assert world.intake.count("workflow_instance") == 1


def test_a_succeeded_earlier_production_keeps_its_state_and_artifacts(world: World) -> None:
    first = world.accept(world.v2())["workflow_instance_id"]
    with world.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE workflow_instance SET state = 'SUCCEEDED', completed_at = now() "
                "WHERE id = :id"
            ),
            {"id": first},
        )
    with world.engine.connect() as conn:
        report = digests.summary(conn, at(-86400), at(86400), app_settings.NOTIFY_DEFAULTS, True)
        assert "Video selesai: 1" in report and "durasi alur produksi" in report
        assert "USD" not in report
    world.accept(world.v2(package_revision="1.1"))
    old = world.instance_row(first)
    assert old.state == "SUCCEEDED"
    assert old.superseded_at is not None
    with world.engine.connect() as conn:
        events = conn.execute(
            text(
                "SELECT count(*) FROM audit_event WHERE entity_id = :id "
                "AND action = 'workflow_instance.superseded'"
            ),
            {"id": first},
        ).scalar_one()
    assert events == 1


def test_the_earlier_revision_warning_says_it_was_superseded(world: World) -> None:
    world.accept(world.v2())
    second = world.accept(world.v2(package_revision="1.1"))
    warnings = {w["code"]: w for w in second["warnings"]}
    assert "superseded" in warnings["intake.earlier_revision_exists"]["message"].lower()


# --- one active production per Video in the owner views ---------------------------------------


def test_the_dashboard_shows_one_active_production_per_video(world: World) -> None:
    world.accept(world.v2())
    latest = world.accept(world.v2(package_revision="1.1"))["workflow_instance_id"]
    world.accept(world.v2(package_revision="1.2"))
    newest = world.owner.get("/instances", active=True)["items"]
    assert len(newest) == 1
    assert newest[0]["package_revision"] == "1.2"
    listed = world.owner.get("/instances")["items"]
    assert len(listed) == 3
    superseded = {row["id"]: row["superseded"] for row in listed}
    assert superseded[latest] is True
    assert superseded[newest[0]["id"]] is False


def test_the_summary_counts_each_video_once(world: World) -> None:
    for revision in ("1.0", "1.1", "1.2"):
        world.accept(world.v2(package_revision=revision))
    summary = world.owner.get("/summary")
    assert summary["active_productions"] == 1
    assert summary["awaiting_review"] == 0


def test_a_superseded_production_is_not_active_even_before_reconciliation(world: World) -> None:
    """Reads derive the winner, so a database that predates the marker still shows one row."""
    publish(world.engine, "derived", chain_definition(1, with_artifacts=False))
    old = start_instance(world.engine, "derived")
    new = start_instance(world.engine, "derived")
    attach_video(
        world.engine,
        video_id=VIDEO,
        package_id=VIDEO,
        package_revision="1.0",
        video_revision=1,
        instance_id=old,
    )
    attach_video(
        world.engine,
        video_id=VIDEO,
        package_id=VIDEO,
        package_revision="1.1",
        video_revision=1,
        instance_id=new,
    )
    assert world.instance_row(old).superseded_at is None
    items = world.owner.get("/instances", active=True)["items"]
    assert [row["id"] for row in items] == [str(new)]
    all_rows = {row["id"]: row for row in world.owner.get("/instances")["items"]}
    assert all_rows[str(old)]["superseded"] is True


def test_reviews_hide_a_superseded_production_and_approval_refuses_it(world: World) -> None:
    publish(world.engine, "reviewed", definition())
    old = production(world.engine, "reviewed")
    old.complete(report(old.video))
    new = start_instance(world.engine, "reviewed")
    attach_video(
        world.engine,
        video_id=VIDEO,
        package_id=VIDEO,
        package_revision="1.0",
        video_revision=1,
        instance_id=old.instance,
    )
    attach_video(
        world.engine,
        video_id=VIDEO,
        package_id=VIDEO,
        package_revision="1.1",
        video_revision=1,
        instance_id=new,
    )
    reviews = world.owner.get("/reviews")["items"]
    assert reviews == []
    refused = world.owner.post(
        "/approvals",
        {
            "artifact_id": str(old.video),
            "destination": "youtube",
            "decision": "APPROVED",
            "reason": "old revision",
        },
    )
    assert (refused.status_code, refused.json()["error"]["code"]) == (
        409,
        "approval.superseded_revision",
    )


def test_active_pagination_counts_after_deduplication(world: World) -> None:
    for revision in ("1.0", "1.1", "1.2"):
        world.accept(world.v2(package_revision=revision))
    world.accept(world.v2(OTHER_VIDEO))
    first = world.owner.get("/instances", active=True, limit=1)
    assert len(first["items"]) == 1
    assert first["next"] is not None
    rest = world.owner.get("/instances", active=True, limit=1, before=first["next"])
    assert len(rest["items"]) == 1
    assert rest["items"][0]["package_id"] != first["items"][0]["package_id"]
    assert rest["next"] is None


def test_a_handoff_of_a_superseded_artifact_is_refused(world: World) -> None:
    publish(world.engine, "reviewed", definition())
    old = production(world.engine, "reviewed")
    old.complete(report(old.video))
    attach_video(
        world.engine,
        video_id=VIDEO,
        package_id=VIDEO,
        package_revision="1.0",
        video_revision=1,
        instance_id=old.instance,
    )
    target = {"artifact_id": str(old.video), "destination": "youtube"}
    approved = world.owner.post(
        "/approvals", {**target, "decision": "APPROVED", "reason": "looked fine"}
    )
    assert approved.status_code == 201, approved.text
    world.accept(world.v2(package_revision="1.1"))
    refused = world.owner.post("/publications", target)
    assert (refused.status_code, refused.json()["error"]["code"]) == (
        409,
        "approval.superseded_revision",
    )


def test_a_superseded_task_cannot_be_retried(world: World) -> None:
    first = world.accept(world.v2())["workflow_instance_id"]
    with world.engine.begin() as conn:
        task_id = conn.execute(
            text(
                "UPDATE task_instance SET state = 'HOLD', state_reason_code = 'task.timeout' "
                "WHERE workflow_instance_id = :i RETURNING id"
            ),
            {"i": first},
        ).scalar_one()
    world.accept(world.v2(package_revision="1.1"))
    refused = world.owner.post(f"/tasks/{task_id}/retry", {"reason": "try again"})
    assert (refused.status_code, refused.json()["error"]["code"]) == (
        409,
        "task.superseded_revision",
    )


# --- identity boundaries ------------------------------------------------------------------------


def test_two_videos_of_one_family_are_independent(world: World) -> None:
    world.accept(world.v2())
    world.accept(world.v2(OTHER_VIDEO))
    assert len(world.owner.get("/instances", active=True)["items"]) == 2


def test_the_same_title_of_two_videos_is_independent(world: World) -> None:
    world.accept(world.v2(title="Judul sama"))
    world.accept(
        world.v2(
            OTHER_FAMILY_VIDEO,
            family_id=OTHER_FAMILY,
            series_id=None,
            episode_number=None,
            title="Judul sama",
        )
    )
    assert len(world.owner.get("/instances", active=True)["items"]) == 2


def test_a_v1_package_without_a_video_is_not_superseded(world: World) -> None:
    first = world.intake.package()
    # A different package ID, so the second package gets its own decision record identity.
    second = copy.deepcopy(first)
    second["package"]["id"] = "PH-DEMO-002"
    second["decision_record"]["package_id"] = "PH-DEMO-002"
    second["decision_record"]["decision_id"] = second["package"]["decision"]["decision_id"] = (
        "DEC-2"
    )
    one = world.accept(first)["workflow_instance_id"]
    two = world.accept(second)["workflow_instance_id"]
    assert world.instance_row(one).superseded_at is None
    assert world.instance_row(two).superseded_at is None


def test_a_higher_video_revision_wins_over_a_higher_package_sequence(world: World) -> None:
    first = world.accept(world.v2(package_revision="1.2"))["workflow_instance_id"]
    second = world.accept(world.v2(video_revision=2, package_revision="2.0"))[
        "workflow_instance_id"
    ]
    assert world.instance_row(first).superseded_by_instance_id == UUID(second)


def test_package_sequences_order_numerically(world: World) -> None:
    first = world.accept(world.v2(package_revision="1.2"))["workflow_instance_id"]
    second = world.accept(world.v2(package_revision="1.10"))["workflow_instance_id"]
    assert world.instance_row(first).superseded_by_instance_id == UUID(second)
    with world.engine.connect() as conn:
        assert supersession.is_superseded(conn, UUID(first))
        assert not supersession.is_superseded(conn, UUID(second))


def test_supersession_is_idempotent(world: World) -> None:
    first = world.accept(world.v2())["workflow_instance_id"]
    second = world.accept(world.v2(package_revision="1.1"))["workflow_instance_id"]
    with world.engine.begin() as conn:
        again = supersession.supersede_earlier(
            conn, VIDEO, UUID(second), actor=audit.Actor("system", "test")
        )
    assert again == []
    with world.engine.connect() as conn:
        events = conn.execute(
            text(
                "SELECT count(*) FROM audit_event WHERE entity_id = :id "
                "AND action = 'workflow_instance.superseded'"
            ),
            {"id": first},
        ).scalar_one()
    assert events == 1


# --- reconciliation -----------------------------------------------------------------------------


def _reconcile_script() -> Any:
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    sys.path.insert(0, str(scripts))
    import reconcile_superseded_instances

    return reconcile_superseded_instances


def _legacy_pair(world: World) -> tuple[UUID, UUID]:
    """Two productions of one Video with no marker, as a database from before supersession."""
    publish(world.engine, "legacy", chain_definition(1, with_artifacts=False))
    old = start_instance(world.engine, "legacy")
    new = start_instance(world.engine, "legacy")
    attach_video(
        world.engine,
        video_id=VIDEO,
        package_id=VIDEO,
        package_revision="1.0",
        video_revision=1,
        instance_id=old,
    )
    attach_video(
        world.engine,
        video_id=VIDEO,
        package_id=VIDEO,
        package_revision="1.1",
        video_revision=1,
        instance_id=new,
    )
    return old, new


def test_reconciliation_dry_run_changes_nothing(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    old, new = _legacy_pair(world)
    script = _reconcile_script()
    assert script.main(["--dry-run", "--database-url", world.url]) == 0
    report_json = json.loads(capsys.readouterr().out)
    assert report_json["dry_run"] is True
    assert report_json["would_mark_or_marked"] == 1
    assert world.instance_row(old).superseded_at is None
    assert world.instance_row(new).superseded_at is None


def test_reconciliation_apply_marks_cancels_and_is_idempotent(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    old, new = _legacy_pair(world)
    script = _reconcile_script()
    assert script.main(["--apply", "--database-url", world.url]) == 0
    first_report = json.loads(capsys.readouterr().out)
    assert first_report["dry_run"] is False
    old_row = world.instance_row(old)
    assert old_row.superseded_at is not None
    assert old_row.superseded_by_instance_id == new
    assert old_row.state in ("CANCEL_REQUESTED", "CANCELLED")
    assert world.instance_row(new).superseded_at is None

    assert script.main(["--apply", "--database-url", world.url]) == 0
    second_report = json.loads(capsys.readouterr().out)
    assert second_report["videos"] == []
    assert second_report["would_mark_or_marked"] == 0
    assert world.instance_row(old).superseded_at == old_row.superseded_at


def test_reconciliation_reports_a_conflict_instead_of_guessing(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    old, new = _legacy_pair(world)
    with world.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE workflow_instance SET superseded_at = now(), "
                "superseded_by_instance_id = :old WHERE id = :new"
            ),
            {"old": old, "new": new},
        )
    script = _reconcile_script()
    assert script.main(["--dry-run", "--database-url", world.url]) == 0
    report_json = json.loads(capsys.readouterr().out)
    assert len(report_json["conflicts"]) == 1
    assert report_json["conflicts"][0]["video_id"] == VIDEO
    assert world.instance_row(old).superseded_at is None
