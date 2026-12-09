"""Inventory tables: producer binding, kind ownership, and the append-only event log."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

pytestmark = pytest.mark.integration

HASH = "a" * 64


@pytest.fixture
def conn(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as connection:
        connection.execute(
            text(
                "INSERT INTO inventory_item (package_id, package_revision, artifact_type, "
                "created_by_producer) VALUES ('PH-1', '1', 'handoff', 'video_editorial')"
            )
        )
        connection.commit()
        yield connection


def add_event(conn: Connection, producer: str, event_id: str, kind: str) -> None:
    conn.execute(
        text(
            "INSERT INTO inventory_event (package_id, package_revision, producer, event_id, "
            "kind, occurred_at, payload_sha256, detail) "
            "VALUES ('PH-1', '1', :p, :e, :k, now(), :h, '{}')"
        ),
        {"p": producer, "e": event_id, "k": kind, "h": HASH},
    )


def expect_violation(conn: Connection, sql: str, message: str = "", **params: Any) -> None:
    with pytest.raises((IntegrityError, DBAPIError)) as caught:
        conn.execute(text(sql), params)
    conn.rollback()
    assert message in str(caught.value)


def test_producer_check_rejects_third_producer(conn: Connection) -> None:
    with pytest.raises(IntegrityError, match="producer"):
        add_event(conn, "agent", "e1", "editorial.status_changed")
    conn.rollback()
    expect_violation(
        conn,
        "INSERT INTO inventory_credential (producer, token_sha256) VALUES ('agent', :h)",
        "producer",
        h=HASH,
    )
    expect_violation(
        conn,
        "INSERT INTO inventory_item (package_id, package_revision, created_by_producer) "
        "VALUES ('PH-2', '1', 'agent')",
        "created_by_producer",
    )


def test_event_kind_must_match_producer(conn: Connection) -> None:
    with pytest.raises(IntegrityError, match="kind_matches_producer"):
        add_event(conn, "git_repository", "e1", "editorial.status_changed")
    conn.rollback()
    with pytest.raises(IntegrityError, match="kind_matches_producer"):
        add_event(conn, "video_editorial", "e2", "repository.scanned")
    conn.rollback()
    add_event(conn, "git_repository", "e3", "repository.scanned")
    add_event(conn, "video_editorial", "e4", "editorial.status_changed")
    conn.commit()


def test_event_is_append_only(conn: Connection) -> None:
    add_event(conn, "video_editorial", "e1", "editorial.status_changed")
    conn.commit()
    expect_violation(
        conn,
        "UPDATE inventory_event SET late = true WHERE event_id = 'e1'",
        "ve.inventory_event_immutable",
    )
    expect_violation(
        conn, "DELETE FROM inventory_event WHERE event_id = 'e1'", "ve.inventory_event_immutable"
    )
    expect_violation(conn, "TRUNCATE inventory_event", "ve.inventory_event_immutable")


def test_event_id_unique_per_producer(conn: Connection) -> None:
    add_event(conn, "video_editorial", "same", "editorial.status_changed")
    conn.commit()
    with pytest.raises(IntegrityError, match="uq_inventory_event_producer_event_id"):
        add_event(conn, "video_editorial", "same", "editorial.status_changed")
    conn.rollback()
    add_event(conn, "git_repository", "same", "repository.scanned")
    conn.commit()


def test_status_check_and_item_key(conn: Connection) -> None:
    expect_violation(
        conn,
        "UPDATE inventory_item SET editorial_status = 'published'",
        "editorial_status_valid",
    )
    expect_violation(
        conn,
        "INSERT INTO inventory_item (package_id, package_revision, artifact_type, "
        "created_by_producer) VALUES ('PH-1', '1', 'handoff', 'git_repository')",
        "pk_inventory_item",
    )
    expect_violation(
        conn,
        "UPDATE inventory_item SET artifact_type = 'video'",
        "artifact_type_valid",
    )
