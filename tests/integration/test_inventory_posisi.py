"""The pipeline position of an item, and the stage and Topic that group items."""

from __future__ import annotations

from typing import Any

import pytest
from invsupport import InventoryApi, inventory_api, request  # noqa: F401
from test_inventory_query import EDITORIAL, GIT, add, listing

from ve_api.inventory_query import posisi

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("status", "in_engine", "published", "repository", "expected"),
    [
        ("approved_for_handoff", True, True, False, "terbit"),
        ("approved_for_handoff", True, False, False, "di_engine"),
        (None, True, False, False, "di_engine"),
        ("approved_for_handoff", False, False, False, "siap_ke_engine"),
        ("in_review", False, False, False, "belum_direview"),
        ("revision_required", False, False, False, "belum_direview"),
        ("on_hold", False, False, False, "ditunda"),
        ("rejected", False, False, False, "ditunda"),
        ("superseded", False, False, False, "ditunda"),
        ("approved", False, False, False, "disetujui"),
        ("draft", False, False, False, "baru_dimulai"),
        ("in_research", False, False, False, "baru_dimulai"),
        (None, False, False, True, "hanya_di_git"),
        (None, False, False, False, "belum_dilaporkan"),
    ],
)
def test_posisi_rules(
    status: str | None, in_engine: bool, published: bool, repository: bool, expected: str
) -> None:
    assert (
        posisi(status, in_engine=in_engine, published=published, has_repository=repository)
        == expected
    )


def _register(api: InventoryApi, producer: str, **changes: Any) -> Any:
    return api.post(producer, request(**changes))


def test_stage_comes_from_the_id_prefix_or_the_request(inventory_api: InventoryApi) -> None:  # noqa: F811
    for package_id, kind in (
        ("TOP-A-001", "topic"),
        ("RES-A-001", "research"),
        ("PH-A-001", "handoff"),
    ):
        assert _register(inventory_api, "git_repository", package_id=package_id).status_code == 201
        (row,) = inventory_api.rows(
            "SELECT artifact_type FROM inventory_item WHERE package_id = :p", p=package_id
        )
        assert row.artifact_type == kind
    named = _register(inventory_api, "git_repository", package_id="X-1", artifact_type="concept")
    assert named.status_code == 201
    unknown = _register(inventory_api, "git_repository", package_id="X-2")
    assert (
        unknown.status_code == 422
        and unknown.json()["error"]["code"] == "inventory.invalid_request"
    )


def test_stage_and_topic_are_set_once(inventory_api: InventoryApi) -> None:  # noqa: F811
    ok = _register(inventory_api, "git_repository", package_id="DEL-A-1", topic_id="TOP-A")
    assert ok.status_code == 201
    # The other producer may repeat the same values, and may not change them.
    assert (
        _register(
            inventory_api, "video_editorial", package_id="DEL-A-1", topic_id="TOP-A"
        ).status_code
        == 200
    )
    wrong_type = _register(
        inventory_api, "video_editorial", package_id="DEL-A-1", artifact_type="topic"
    )
    assert (
        wrong_type.status_code == 409
        and wrong_type.json()["error"]["code"] == "inventory.link_conflict"
    )
    other_topic = _register(
        inventory_api, "video_editorial", package_id="DEL-A-1", topic_id="TOP-B"
    )
    assert other_topic.status_code == 409
    (row,) = inventory_api.rows("SELECT * FROM inventory_item WHERE package_id = 'DEL-A-1'")
    assert (row.artifact_type, row.topic_id) == ("deliverable", "TOP-A")


def test_a_topic_set_later_fills_an_empty_link(inventory_api: InventoryApi) -> None:  # noqa: F811
    _register(inventory_api, "git_repository", package_id="DEL-B-1")
    assert (
        _register(inventory_api, "video_editorial", package_id="DEL-B-1", topic_id="TOP-B").json()[
            "result"
        ]
        == "updated"
    )


def test_list_filters_by_stage_topic_and_position(engine) -> None:
    with engine.begin() as conn:
        add(
            conn,
            EDITORIAL,
            package_id="TOP-F-1",
            topic_id="TOP-F-1",
            title="Topic",
            events=[
                {
                    "event_id": "t1",
                    "kind": "editorial.status_changed",
                    "occurred_at": "2026-12-01T10:00:00Z",
                    "to_status": "in_research",
                }
            ],
        )
        add(
            conn,
            EDITORIAL,
            package_id="DEL-F-1",
            topic_id="TOP-F-1",
            title="Brief",
            events=[
                {
                    "event_id": "d1",
                    "kind": "editorial.status_changed",
                    "occurred_at": "2026-12-01T10:00:00Z",
                    "to_status": "in_review",
                }
            ],
        )
        add(conn, GIT, package_id="RES-F-1", repository={"url": "https://x/y", "path": "p"})
    assert [r.package_id for r in listing(engine, topic_id="TOP-F-1").items] == [
        "DEL-F-1",
        "TOP-F-1",
    ]
    assert [r.package_id for r in listing(engine, artifact_type="research").items] == ["RES-F-1"]
    by_position = {
        p: [r.package_id for r in listing(engine, posisi_filter=p).items]
        for p in ("baru_dimulai", "belum_direview", "hanya_di_git")
    }
    assert by_position == {
        "baru_dimulai": ["TOP-F-1"],
        "belum_direview": ["DEL-F-1"],
        "hanya_di_git": ["RES-F-1"],
    }
    page = listing(engine, posisi_filter="belum_direview")
    assert page.total == 1 and page.items[0].artifact_type == "deliverable"
