"""POST /v1/inventory against a real PostgreSQL: field authority, replay, ordering, races."""

from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from invsupport import InventoryApi, inventory_api, request, status_event  # noqa: F401

pytestmark = pytest.mark.integration

T1, T2, T3 = ("2026-12-01T10:00:00Z", "2026-12-01T11:00:00Z", "2026-12-01T12:00:00Z")
REPO = {"url": "https://github.com/udienz/video-editorial", "path": "topics/x", "commit": "abc123"}


def item(api: InventoryApi, revision: str = "1") -> Any:
    (row,) = api.rows(
        "SELECT * FROM inventory_item WHERE package_id = 'PH-1' AND package_revision = :r",
        r=revision,
    )
    return row


def events(api: InventoryApi) -> list[Any]:
    return api.rows("SELECT * FROM inventory_event ORDER BY id")


def accepted(response: Any, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    result: dict[str, Any] = response.json()
    return result


# --- who may call and what the body may say --------------------------------------------------


def test_no_credential_is_401(inventory_api: InventoryApi) -> None:  # noqa: F811
    for headers in ({}, {"Authorization": "Bearer nope"}):
        r = inventory_api.client.post("/v1/inventory", json=request(), headers=headers)
        assert r.status_code == 401
    assert inventory_api.rows("SELECT * FROM inventory_item") == []


def test_agent_style_body_with_source_field_is_422(inventory_api: InventoryApi) -> None:  # noqa: F811
    r = inventory_api.post("video_editorial", request(source="ai_agent", title="T"))
    assert r.status_code == 422
    assert inventory_api.rows("SELECT * FROM inventory_item") == []


def test_git_producer_registers_item_with_repository_metadata(
    inventory_api: InventoryApi,  # noqa: F811
) -> None:
    body = accepted(
        inventory_api.post("git_repository", request(repository=REPO)),
        201,
    )
    assert body["result"] == "created"
    row = item(inventory_api)
    assert row.editorial_status is None and row.title is None
    assert row.repository == {**REPO, "branch": None}
    assert row.repository_synced_at is not None and row.editorial_synced_at is None
    assert row.created_by_producer == "git_repository"


def test_two_producers_same_key_one_row(inventory_api: InventoryApi) -> None:  # noqa: F811
    accepted(inventory_api.post("git_repository", request(repository=REPO)), 201)
    accepted(inventory_api.post("video_editorial", request(title="Fractal")))
    (count,) = inventory_api.rows("SELECT count(*) AS n FROM inventory_item")
    assert count.n == 1
    row = item(inventory_api)
    assert row.title == "Fractal" and row.repository["commit"] == "abc123"
    assert row.created_by_producer == "git_repository"


def test_git_cannot_send_title_or_editorial_event(inventory_api: InventoryApi) -> None:  # noqa: F811
    accepted(inventory_api.post("video_editorial", request(title="Keep")), 201)
    before = item(inventory_api)
    for changes in (
        {"title": "Changed"},
        {"events": [status_event("e1", "approved", T1)]},
        {
            "events": [
                {
                    "event_id": "e2",
                    "kind": "repository.scanned",
                    "occurred_at": T1,
                    "to_status": "approved",
                }
            ]
        },
    ):
        r = inventory_api.post("git_repository", request(**changes))
        assert r.status_code == 403, changes
        assert r.json()["error"]["code"] == "inventory.field_not_authorized"
    assert item(inventory_api) == before
    assert events(inventory_api) == []


def test_editorial_cannot_send_repository_or_repository_event(
    inventory_api: InventoryApi,  # noqa: F811
) -> None:
    for changes in (
        {"repository": REPO},
        {"events": [{"event_id": "e1", "kind": "repository.scanned", "occurred_at": T1}]},
    ):
        r = inventory_api.post("video_editorial", request(**changes))
        assert r.status_code == 403
    assert inventory_api.rows("SELECT * FROM inventory_item") == []


def test_status_event_shape_is_validated(inventory_api: InventoryApi) -> None:  # noqa: F811
    missing = {"event_id": "e1", "kind": "editorial.status_changed", "occurred_at": T1}
    stray = {"event_id": "e2", "kind": "editorial.note", "occurred_at": T1, "to_status": "approved"}
    unknown = status_event("e3", "published", T1)
    for event in (missing, stray, unknown):
        r = inventory_api.post("video_editorial", request(events=[event]))
        assert r.status_code == 422, event
    assert inventory_api.rows("SELECT * FROM inventory_item") == []


# --- replay, ordering, and history -----------------------------------------------------------


def test_replayed_event_is_duplicate(inventory_api: InventoryApi) -> None:  # noqa: F811
    body = request(events=[status_event("e1", "approved", T1)])
    first = accepted(inventory_api.post("video_editorial", body), 201)
    assert first["events"] == [{"event_id": "e1", "outcome": "recorded"}]
    again = accepted(inventory_api.post("video_editorial", body))
    assert again["result"] == "duplicate_event"
    assert again["events"] == [{"event_id": "e1", "outcome": "duplicate"}]
    assert len(events(inventory_api)) == 1


def test_same_event_id_other_payload_is_409(inventory_api: InventoryApi) -> None:  # noqa: F811
    accepted(
        inventory_api.post("video_editorial", request(events=[status_event("e1", "approved", T1)])),
        201,
    )
    r = inventory_api.post(
        "video_editorial",
        request(
            title="New",
            events=[status_event("e1", "draft", T1), status_event("e9", "approved", T3)],
        ),
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "inventory.event_conflict"
    assert [e.event_id for e in events(inventory_api)] == ["e1"]
    assert item(inventory_api).title is None


def test_same_event_id_under_other_producer_is_independent(
    inventory_api: InventoryApi,  # noqa: F811
) -> None:
    accepted(
        inventory_api.post(
            "video_editorial", request(events=[status_event("same", "approved", T1)])
        ),
        201,
    )
    scan = {"event_id": "same", "kind": "repository.scanned", "occurred_at": T1}
    accepted(inventory_api.post("git_repository", request(events=[scan])))
    assert len(events(inventory_api)) == 2


def test_older_event_is_late_and_does_not_override(inventory_api: InventoryApi) -> None:  # noqa: F811
    accepted(
        inventory_api.post("video_editorial", request(events=[status_event("e2", "approved", T2)])),
        201,
    )
    body = accepted(
        inventory_api.post("video_editorial", request(events=[status_event("e1", "draft", T1)]))
    )
    assert body["events"] == [{"event_id": "e1", "outcome": "late"}]
    row = item(inventory_api)
    assert (row.editorial_status, row.editorial_status_event_id) == ("approved", "e2")
    late = next(e for e in events(inventory_api) if e.event_id == "e1")
    assert late.late is True and late.from_status == "approved" and late.to_status == "draft"


def test_status_can_go_back_and_history_stays(inventory_api: InventoryApi) -> None:  # noqa: F811
    accepted(
        inventory_api.post("video_editorial", request(events=[status_event("e1", "approved", T1)])),
        201,
    )
    accepted(
        inventory_api.post("video_editorial", request(events=[status_event("e2", "draft", T2)]))
    )
    assert item(inventory_api).editorial_status == "draft"
    history = [(e.from_status, e.to_status, e.late) for e in events(inventory_api)]
    assert history == [(None, "approved", False), ("approved", "draft", False)]


@pytest.mark.parametrize("order", [("a", "b"), ("b", "a")])
def test_equal_occurred_at_resolves_by_event_id(
    inventory_api: InventoryApi,  # noqa: F811
    order: tuple[str, str],
) -> None:
    sent = {"a": status_event("a", "approved", T1), "b": status_event("b", "draft", T1)}
    for key in order:
        inventory_api.post("video_editorial", request(events=[sent[key]]))
    assert item(inventory_api).editorial_status == "draft"  # "b" sorts after "a", either order


def test_events_in_one_request_apply_in_order(inventory_api: InventoryApi) -> None:  # noqa: F811
    body = accepted(
        inventory_api.post(
            "video_editorial",
            request(events=[status_event("e2", "approved", T2), status_event("e1", "draft", T1)]),
        ),
        201,
    )
    assert [e["outcome"] for e in body["events"]] == ["recorded", "late"]
    assert item(inventory_api).editorial_status == "approved"


# --- ids, timestamps, and size limits ---------------------------------------------------------


def test_revision_1_1_and_1_10_are_separate_items(inventory_api: InventoryApi) -> None:  # noqa: F811
    for revision in ("1.1", "1.10", "1.1 "):
        accepted(inventory_api.post("video_editorial", request(package_revision=revision)), 201)
    (count,) = inventory_api.rows("SELECT count(*) AS n FROM inventory_item")
    assert count.n == 3


def test_naive_timestamp_is_422(inventory_api: InventoryApi) -> None:  # noqa: F811
    r = inventory_api.post(
        "video_editorial", request(events=[status_event("e1", "approved", "2026-12-01T10:00:00")])
    )
    assert r.status_code == 422


def test_future_event_beyond_5_minutes_is_422(inventory_api: InventoryApi) -> None:  # noqa: F811
    now = datetime.now(UTC)
    far = (now + timedelta(minutes=10)).isoformat()
    near = (now + timedelta(minutes=2)).isoformat()
    assert (
        inventory_api.post(
            "video_editorial", request(events=[status_event("e1", "approved", far)])
        ).status_code
        == 422
    )
    accepted(
        inventory_api.post(
            "video_editorial", request(events=[status_event("e2", "approved", near)])
        ),
        201,
    )


def test_101_events_is_422_and_nothing_applied(inventory_api: InventoryApi) -> None:  # noqa: F811
    many = [status_event(f"e{i}", "approved", T1) for i in range(101)]
    assert inventory_api.post("video_editorial", request(events=many)).status_code == 422
    assert inventory_api.rows("SELECT * FROM inventory_item") == []
    accepted(inventory_api.post("video_editorial", request(events=many[:100])), 201)
    assert len(events(inventory_api)) == 100


def test_oversized_detail_is_422(inventory_api: InventoryApi) -> None:  # noqa: F811
    big = status_event("e1", "approved", T1, detail={"note": "x" * 9000})
    assert inventory_api.post("video_editorial", request(events=[big])).status_code == 422
    assert inventory_api.rows("SELECT * FROM inventory_item") == []
    long_id = request(package_id="P" * 201)
    assert inventory_api.post("video_editorial", long_id).status_code == 422


# --- title and repository follow the time they were observed ---------------------------------


def test_older_title_does_not_replace_a_newer_one(inventory_api: InventoryApi) -> None:  # noqa: F811
    ed = lambda **c: inventory_api.post("video_editorial", request(**c))  # noqa: E731
    accepted(ed(title="New", observed_at="2026-12-01T09:00:00Z"), 201)
    assert accepted(ed(title="Old", observed_at="2026-12-01T08:00:00Z"))["result"] == "unchanged"
    assert accepted(ed(title="Tie", observed_at="2026-12-01T09:00:00Z"))["result"] == "unchanged"
    assert item(inventory_api).title == "New"
    assert accepted(ed(title="Newer", observed_at="2026-12-01T09:00:01Z"))["result"] == "updated"
    assert item(inventory_api).title == "Newer"


def test_older_repository_does_not_replace_a_newer_one(
    inventory_api: InventoryApi,  # noqa: F811
) -> None:
    git = lambda **c: inventory_api.post("git_repository", request(**c))  # noqa: E731
    newer = {**REPO, "commit": "new"}
    accepted(git(repository=newer, observed_at="2026-12-01T09:00:00Z"), 201)
    result = git(repository={**REPO, "commit": "old"}, observed_at="2026-12-01T08:00:00Z")
    assert accepted(result)["result"] == "unchanged"
    assert item(inventory_api).repository["commit"] == "new"


def test_observed_at_goes_with_title_or_repository_only(
    inventory_api: InventoryApi,  # noqa: F811
) -> None:
    base = {"schema_version": 1, "package_id": "PH-1", "package_revision": "1"}
    bad = [
        {**base, "title": "T"},
        {**base, "repository": REPO},
        {**base, "observed_at": "2026-12-01T08:00:00Z"},
        {**base, "title": "T", "observed_at": "2026-12-01T08:00:00"},
        {**base, "title": "T", "observed_at": "2099-01-01T00:00:00Z"},
    ]
    for body in bad:
        assert inventory_api.post("video_editorial", body).status_code == 422, body
    assert inventory_api.rows("SELECT * FROM inventory_item") == []


# --- results, audit, and concurrency -----------------------------------------------------------


def test_result_values(inventory_api: InventoryApi) -> None:  # noqa: F811
    ed = lambda **c: inventory_api.post("video_editorial", request(**c))  # noqa: E731
    assert accepted(ed(title="A"), 201)["result"] == "created"
    assert accepted(ed(title="B", observed_at="2026-12-01T09:00:00Z"))["result"] == "updated"
    assert accepted(ed(title="B", observed_at="2026-12-01T10:00:00Z"))["result"] == "unchanged"
    assert accepted(ed())["result"] == "unchanged"
    event = status_event("e1", "approved", T1)
    assert accepted(ed(events=[event]))["result"] == "updated"
    assert accepted(ed(events=[event]))["result"] == "duplicate_event"
    first = item(inventory_api).editorial_synced_at
    ed()
    assert item(inventory_api).editorial_synced_at > first


def test_each_accepted_request_writes_one_audit_event(inventory_api: InventoryApi) -> None:  # noqa: F811
    inventory_api.post("video_editorial", request(title="A"))
    inventory_api.post("git_repository", request(repository=REPO))
    inventory_api.post("git_repository", request(title="forbidden"))
    rows = inventory_api.rows(
        "SELECT actor_type, actor_id, entity_id FROM audit_event WHERE action = 'inventory.registered' "
        "ORDER BY id"
    )
    assert [(r.actor_type, r.actor_id) for r in rows] == [
        ("system", "inventory:video_editorial"),
        ("system", "inventory:git_repository"),
    ]


def test_concurrent_registration_one_row(inventory_api: InventoryApi) -> None:  # noqa: F811
    def send(i: int) -> int:
        producer = ("video_editorial", "git_repository")[i % 2]
        if producer == "video_editorial":
            body = request(title="T", events=[status_event(f"e{i}", "approved", T1)])
        else:
            scan = {"event_id": f"s{i}", "kind": "repository.scanned", "occurred_at": T1}
            body = request(repository=REPO, events=[scan])
        return int(inventory_api.post(producer, copy.deepcopy(body)).status_code)

    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(send, range(8)))
    assert sorted(set(codes)) == [200, 201] and codes.count(201) == 1
    (count,) = inventory_api.rows("SELECT count(*) AS n FROM inventory_item")
    assert count.n == 1
    assert len(events(inventory_api)) == 8
    assert len({(e.producer, e.event_id) for e in events(inventory_api)}) == 8
    assert item(inventory_api).editorial_status == "approved"


def test_ids_with_a_slash_or_nul_and_non_json_detail_are_422(inventory_api: InventoryApi) -> None:  # noqa: F811
    bad: list[dict[str, Any]] = [
        request(package_id="series/ep-1"),
        request(package_revision="v1/rc"),
        request(package_id="a\u0000b"),
        request(title="a\u0000b"),
        request(events=[status_event("e1", "approved", T1, detail={"x": "a\u0000b"})]),
    ]
    for body in bad:
        assert inventory_api.post("video_editorial", body).status_code == 422, body
    raw = (
        b'{"schema_version":1,"package_id":"P","package_revision":"1","events":[{"event_id":"e1",'
        b'"kind":"editorial.note","occurred_at":"2026-12-01T10:00:00Z","detail":{"x":NaN}}]}'
    )
    assert inventory_api.post("video_editorial", raw).status_code == 422
    assert inventory_api.rows("SELECT * FROM inventory_item") == []


def test_detail_size_counts_characters_as_utf8_bytes(inventory_api: InventoryApi) -> None:  # noqa: F811
    text_in_limit = "é" * 3500  # 7000 bytes as UTF-8, far more as escaped JSON
    event = status_event("e1", "approved", T1, detail={"note": text_in_limit})
    accepted(inventory_api.post("video_editorial", request(events=[event])), 201)
