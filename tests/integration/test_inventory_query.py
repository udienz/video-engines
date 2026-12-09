"""The canonical inventory query: registered and legacy items resolved once, list and detail alike."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from execsupport import chain_definition, publish, start_instance
from sqlalchemy import Connection, Engine, text
from test_intake_stages import link
from test_publication_gate import report, running_check

from ve_api import intake_status, inventory_query
from ve_api.inventory_auth import InventoryProducer
from ve_api.inventory_models import RegisterRequest
from ve_api.inventory_register import register
from ve_persistence import audit

pytestmark = pytest.mark.integration

BASE = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
EDITORIAL = InventoryProducer(uuid4(), "video_editorial")
GIT = InventoryProducer(uuid4(), "git_repository")


def seed_intake(
    engine: Engine, package_id: str, revision: str = "1", created_at: datetime = BASE
) -> UUID:
    """A legacy item: an accepted intake record with a workflow instance, no inventory row."""
    with engine.connect() as conn:
        published = conn.execute(
            text("SELECT 1 FROM workflow_definition WHERE key = 'production'")
        ).first()
    if published is None:
        publish(engine, "production", chain_definition(1, with_artifacts=False))
    instance = start_instance(engine, "production")
    with engine.begin() as conn:
        credential = conn.execute(
            text(
                "INSERT INTO submitter_credential (name, token_sha256) "
                "VALUES ('editorial', :h) ON CONFLICT (token_sha256) DO UPDATE SET name = 'editorial' "
                "RETURNING id"
            ),
            {"h": "0" * 64},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO intake_record (package_id, package_revision, content_sha256, package, "
                "decision_record, decision_id, assets, warnings, submitter_credential_id, "
                "workflow_instance_id, created_at) VALUES (:p, :r, :h, '{}', '{}', :d, '[]', '[]', "
                ":c, :i, :at)"
            ),
            {
                "p": package_id,
                "r": revision,
                "h": "a" * 64,
                "d": f"D-{package_id}-{revision}",
                "c": credential,
                "i": instance,
                "at": created_at,
            },
        )
    return instance


def add(conn: Connection, producer: InventoryProducer, **body: Any) -> Any:
    if ("title" in body and body["title"] is not None) or body.get("repository") is not None:
        body = {"observed_at": "2026-12-01T08:00:00Z", **body}
    request = RegisterRequest.model_validate(
        {"schema_version": 1, "package_id": "PH-1", "package_revision": "1", **body}
    )
    return register(conn, producer, request, datetime.now(UTC))


def listing(engine: Engine, **filters: Any) -> inventory_query.ItemPage:
    args: dict[str, Any] = {
        "editorial_status": None,
        "engine_status": None,
        "producer": None,
        "q": None,
        "page": 1,
        "page_size": 50,
        **filters,
    }
    with engine.connect() as conn:
        return inventory_query.list_items(conn, **args)


def published_production(engine: Engine, *, audit_event: bool) -> Any:
    production = running_check(engine)
    link(engine, production)
    production.complete(report(production.video))
    production.decide()
    handoff = production.hand_off()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publication_attempt (publication_id, state, remote_id, remote_url, "
                "updated_at) VALUES (:p, 'PUBLISHED', 'abc', 'https://youtu.be/abc', :at)"
            ),
            {"p": handoff.publication_id, "at": BASE + timedelta(hours=2)},
        )
        if audit_event:
            audit.record(
                conn,
                actor=audit.Actor("system", "publishing"),
                action="publication.published",
                entity_type="publication",
                entity_id=handoff.publication_id,
                after={"remote_id": "abc"},
            )
    return production


def test_legacy_intake_item_listed_without_backfill(engine: Engine) -> None:
    production = published_production(engine, audit_event=True)
    page = listing(engine)
    (row,) = page.items
    assert (row.package_id, row.package_revision) == ("PH-DEMO-001", "1.0")
    assert row.first_seen_by == "engine" and row.editorial_status is None and row.title is None
    assert row.workflow_instance_id == production.instance
    assert row.engine is not None and row.engine.status == "done"
    assert row.engine.stages["publication"] == "published"
    assert row.published_url == "https://youtu.be/abc" and row.published_at is not None
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM inventory_item")).scalar_one() == 0


def test_registered_legacy_item_is_one_row(engine: Engine) -> None:
    seed_intake(engine, "PH-1", "1")
    with engine.begin() as conn:
        add(conn, EDITORIAL, title="Fractal")
        add(conn, GIT, repository={"url": "https://github.com/x/y", "path": "p"})
    page = listing(engine)
    (row,) = page.items
    assert row.title == "Fractal" and row.repository is not None
    assert row.first_seen_by == "engine"  # the engine had the package first
    assert row.engine is not None and row.workflow_instance_id is not None


def test_registered_item_without_intake_has_no_engine_status(engine: Engine) -> None:
    with engine.begin() as conn:
        add(conn, GIT, repository={"url": "https://github.com/x/y", "path": "p"})
    (row,) = listing(engine).items
    assert (row.first_seen_by, row.engine, row.workflow_instance_id) == (
        "git_repository",
        None,
        None,
    )
    assert listing(engine, engine_status="none").items == [row]
    assert listing(engine, engine_status="done").items == []


def test_list_and_detail_resolve_same_identity(engine: Engine) -> None:
    seed_intake(engine, "PH-1", "1")
    seed_intake(engine, "PH-2", "1")
    with engine.begin() as conn:
        add(conn, EDITORIAL, title="One")
        add(conn, EDITORIAL, package_id="PH-3", title="Registered only")
    page = listing(engine)
    assert len(page.items) == 3
    with engine.connect() as conn:
        for row in page.items:
            assert inventory_query.get_item(conn, row.package_id, row.package_revision) == row
        assert inventory_query.get_item(conn, "PH-9", "1") is None
        assert inventory_query.get_item(conn, "PH-1", "1.0") is None


def test_editorial_and_engine_status_are_separate_fields(engine: Engine) -> None:
    seed_intake(engine, "PH-1", "1")
    with engine.begin() as conn:
        add(
            conn,
            EDITORIAL,
            events=[
                {
                    "event_id": "e1",
                    "kind": "editorial.status_changed",
                    "occurred_at": BASE,
                    "to_status": "draft",
                }
            ],
        )
    (row,) = listing(engine).items
    assert row.editorial_status == "draft"
    assert row.engine is not None and row.engine.status == "accepted"
    assert [r.package_id for r in listing(engine, editorial_status="approved").items] == []
    assert len(listing(engine, editorial_status="draft").items) == 1
    assert len(listing(engine, editorial_status="none").items) == 0


def test_engine_status_equals_intake_status(engine: Engine) -> None:
    production = running_check(engine)
    credential = link(engine, production)
    for step in ("check", "passed", "approved"):
        if step == "passed":
            production.complete(report(production.video))
        if step == "approved":
            production.decide()
        (row,) = listing(engine).items
        with engine.connect() as conn:
            expected = intake_status.read(conn, "PH-DEMO-001", "1.0", credential)
        assert row.engine is not None
        assert (row.engine.status, row.engine.stage, row.engine.reason_code) == (
            expected.status,
            expected.stage,
            expected.reason_code,
        )
        assert row.engine.stages == expected.stages.model_dump()


def test_engine_status_filter_pages_correctly(engine: Engine) -> None:
    instances = [
        seed_intake(engine, f"PH-{i:02d}", "1", BASE + timedelta(minutes=i)) for i in range(10)
    ]
    failing = {instances[i] for i in (1, 3, 4, 8)}
    with engine.begin() as conn:
        for instance in failing:
            conn.execute(
                text("UPDATE workflow_instance SET state = 'FAILED' WHERE id = :i"), {"i": instance}
            )
    first = listing(engine, engine_status="failed", page_size=3)
    second = listing(engine, engine_status="failed", page_size=3, page=2)
    for page in (first, second):
        assert all(r.engine is not None and r.engine.status == "failed" for r in page.items)
        assert page.total == 4 and not page.total_capped
    assert [r.package_id for r in first.items] == ["PH-08", "PH-04", "PH-03"]
    assert [r.package_id for r in second.items] == ["PH-01"]
    assert listing(engine, engine_status="accepted").total == 6


def test_search_percent_is_literal(engine: Engine) -> None:
    with engine.begin() as conn:
        add(conn, EDITORIAL, package_id="PH-A", title="Half of 100% true")
        add(conn, EDITORIAL, package_id="PH-B", title="Plain title")
        add(conn, EDITORIAL, package_id="PH_C", artifact_type="handoff", title="Another")
        add(conn, EDITORIAL, package_id="PHXC", artifact_type="handoff", title="Another")
    assert [r.package_id for r in listing(engine, q="%").items] == ["PH-A"]
    assert [r.package_id for r in listing(engine, q="_C").items] == ["PH_C"]
    assert len(listing(engine, q="ph-").items) == 2


def test_same_created_at_pages_do_not_overlap(engine: Engine) -> None:
    for i in range(7):
        seed_intake(engine, f"PH-{i}", "1", BASE)  # one created_at for every row
    seen: list[tuple[str, str]] = []
    for number in range(1, 5):
        page = listing(engine, page_size=2, page=number)
        assert page.total == 7 and page.page == number
        seen += [(r.package_id, r.package_revision) for r in page.items]
    assert seen == [(f"PH-{i}", "1") for i in range(7)]
    assert listing(engine, page_size=2, page=5).items == []  # past the end: empty, not an error


def test_published_at_falls_back_to_attempt_update_when_no_audit(engine: Engine) -> None:
    published_production(engine, audit_event=False)
    (row,) = listing(engine).items
    assert row.published_url == "https://youtu.be/abc"
    assert row.published_at == BASE + timedelta(hours=2)


def test_published_at_prefers_the_audit_event(engine: Engine) -> None:
    published_production(engine, audit_event=True)
    (row,) = listing(engine).items
    assert row.published_at is not None and row.published_at != BASE + timedelta(hours=2)


def test_engine_status_scan_is_capped(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inventory_query, "SCAN_CAP", 4)
    instances = [
        seed_intake(engine, f"PH-{i:02d}", "1", BASE + timedelta(minutes=i)) for i in range(10)
    ]
    with engine.begin() as conn:
        for index in (9, 0):  # the newest row is inside the cap, the oldest is beyond it
            conn.execute(
                text("UPDATE workflow_instance SET state = 'FAILED' WHERE id = :i"),
                {"i": instances[index]},
            )
    page = listing(engine, engine_status="failed")
    assert [r.package_id for r in page.items] == ["PH-09"]
    assert page.total == 1 and page.total_capped


def test_total_counts_filtered_rows(engine: Engine) -> None:
    for i in range(5):
        seed_intake(engine, f"PH-{i}", "1", BASE + timedelta(minutes=i))
    with engine.begin() as conn:
        add(conn, EDITORIAL, package_id="PH-X", title="Only editorial")
    assert listing(engine, page_size=2).total == 6
    assert listing(engine, producer="engine", page_size=2).total == 5
    assert listing(engine, q="editorial").total == 1


def test_updated_at_is_the_latest_known_change(engine: Engine) -> None:
    instance = seed_intake(engine, "PH-ENG", "1", BASE)
    later = BASE + timedelta(days=3)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE workflow_instance SET updated_at = :t WHERE id = :i"),
            {"t": later, "i": instance},
        )
        add(conn, EDITORIAL, package_id="PH-ED", title="Only editorial")
    rows = {r.package_id: r for r in listing(engine).items}
    assert rows["PH-ENG"].created_at == BASE and rows["PH-ENG"].updated_at == later
    ed = rows["PH-ED"]
    assert ed.editorial_synced_at is not None and ed.updated_at == ed.editorial_synced_at
