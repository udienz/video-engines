"""The inventory by Video: registering the Video link and labels, and reading one row per Video."""

from __future__ import annotations

import pytest
from invsupport import OBSERVED, InventoryApi, inventory_api, request, status_event  # noqa: F401
from sqlalchemy import Connection, Engine, text

from ve_api import inventory_videos

pytestmark = pytest.mark.integration

FAMILY = "fam_01JF9Q3T6Z8M2K4N7P5R1V0WXY"
VIDEO_ID = "fractal-pola-alam_id_short_std"
VIDEO_EN = "fractal-pola-alam_en_short_std"
V2 = {"schema_version": 2}


def add_family(conn: Connection, *videos: str, final: str | None = None) -> None:
    """The engine's side: one family with videos, as intake v2 creates them."""
    conn.execute(
        text(
            "INSERT INTO video_family (family_id, family_slug, topic_id, series_id, "
            "episode_number) VALUES (:f, 'fractal-pola-alam', 'TOP-FRACTAL-001', "
            "'SER-FRACTAL-001', 3)"
        ),
        {"f": FAMILY},
    )
    for video_id in videos:
        _, lang, form, edition = video_id.split("_")
        conn.execute(
            text(
                "INSERT INTO video (video_id, family_id, lang, language, format, edition) "
                "VALUES (:v, :f, :l, :l, :fmt, :e)"
            ),
            {"v": video_id, "f": FAMILY, "l": lang, "fmt": form, "e": edition},
        )


def read(engine: Engine, **filters: object) -> inventory_videos.VideoPage:
    args: dict[str, object] = dict(
        topic_id=None, series_id=None, family_id=None, lang=None, format=None, final=None
    )
    args.update(filters)
    with engine.connect() as conn:
        return inventory_videos.list_videos(conn, page=1, page_size=100, **args)  # type: ignore[arg-type]


# --- registering -------------------------------------------------------------------------------


def test_version_1_refuses_video_id_and_labels(inventory_api: InventoryApi) -> None:  # noqa: F811
    for extra in (
        {"video_id": VIDEO_ID},
        {"labels": [{"kind": "topic", "id": "TOP-1", "title": "Fractal"}], "observed_at": OBSERVED},
    ):
        r = inventory_api.post("video_editorial", request(**extra))
        assert r.status_code == 422, r.text


def test_video_id_is_set_once(inventory_api: InventoryApi) -> None:  # noqa: F811
    body = request(**V2, video_id=VIDEO_ID)
    assert inventory_api.post("video_editorial", body).status_code == 201
    again = inventory_api.post("git_repository", body)
    assert again.status_code == 200 and again.json()["result"] == "unchanged"
    other = inventory_api.post("video_editorial", request(**V2, video_id=VIDEO_EN))
    assert other.status_code == 409 and other.json()["error"]["code"] == "inventory.link_conflict"


def test_only_video_editorial_writes_labels(inventory_api: InventoryApi) -> None:  # noqa: F811
    label = {"kind": "series", "id": "SER-FRACTAL-001", "title": "Fractal"}
    body = request(**V2, labels=[label], observed_at=OBSERVED)
    r = inventory_api.post("git_repository", body)
    assert r.status_code == 403 and r.json()["error"]["code"] == "inventory.field_not_authorized"
    assert inventory_api.post("video_editorial", body).status_code == 201
    assert [(x.kind, x.title) for x in inventory_api.rows("SELECT * FROM inventory_label")] == [
        ("series", "Fractal")
    ]


def test_an_older_label_is_ignored(inventory_api: InventoryApi) -> None:  # noqa: F811
    def send(title: str, at: str) -> None:
        label = {"kind": "topic", "id": "TOP-1", "title": title}
        r = inventory_api.post("video_editorial", request(**V2, labels=[label], observed_at=at))
        assert r.status_code in (200, 201), r.text

    send("New", "2026-12-02T08:00:00Z")
    send("Old", "2026-12-01T08:00:00Z")
    assert inventory_api.rows("SELECT title FROM inventory_label")[0].title == "New"


def test_labels_need_observed_at(inventory_api: InventoryApi) -> None:  # noqa: F811
    label = {"kind": "topic", "id": "TOP-1", "title": "Fractal"}
    assert inventory_api.post("video_editorial", request(**V2, labels=[label])).status_code == 422


# --- reading -----------------------------------------------------------------------------------


def test_two_producers_for_one_video_make_one_row(inventory_api: InventoryApi) -> None:  # noqa: F811
    for producer in ("video_editorial", "git_repository"):
        r = inventory_api.post(producer, request(**V2, video_id=VIDEO_ID, topic_id="TOP-1"))
        assert r.status_code in (200, 201)
    page = read(inventory_api.engine)
    assert [(v.video_id, v.package_count, v.topic_id) for v in page.items] == [
        (VIDEO_ID, 1, "TOP-1")
    ]
    assert (page.items[0].lang, page.items[0].format, page.items[0].edition) == (
        "id",
        "short",
        "std",
    )


def test_two_languages_of_one_family_are_two_rows_in_episode_order(engine: Engine) -> None:
    with engine.begin() as conn:
        add_family(conn, VIDEO_EN, VIDEO_ID)
        conn.execute(
            text(
                "INSERT INTO inventory_label (kind, label_id, title, observed_at) VALUES "
                "('topic', 'TOP-FRACTAL-001', 'Fractal', now()), "
                "('series', 'SER-FRACTAL-001', 'Pola alam', now()), "
                "('family', :f, 'Episode tiga', now())"
            ),
            {"f": FAMILY},
        )
    page = read(engine)
    assert [v.video_id for v in page.items] == [VIDEO_EN, VIDEO_ID]
    first = page.items[0]
    assert (first.topic_title, first.series_title, first.family_title, first.episode_number) == (
        "Fractal",
        "Pola alam",
        "Episode tiga",
        3,
    )
    assert [v.video_id for v in read(engine, lang="id").items] == [VIDEO_ID]
    assert read(engine, family_id=FAMILY).total == 2
    assert read(engine, series_id="SER-NONE").total == 0
    assert read(engine, format="long").total == 0


def test_package_count_and_current_artifact_follow_the_newest_item(engine: Engine) -> None:
    with engine.begin() as conn:
        add_family(conn, VIDEO_ID, VIDEO_EN)
        for rev in ("1", "2"):
            conn.execute(
                text(
                    "INSERT INTO inventory_item (package_id, package_revision, artifact_type, "
                    "video_id, title, created_by_producer) VALUES (:p, :r, 'handoff', :v, :t, "
                    "'video_editorial')"
                ),
                {"p": VIDEO_ID, "r": rev, "v": VIDEO_ID, "t": f"Judul {rev}"},
            )
    page = read(engine)
    by_id = {v.video_id: v for v in page.items}
    assert by_id[VIDEO_ID].package_count == 2
    # the newest artifact is the current one
    assert by_id[VIDEO_ID].title == "Judul 2"
    assert by_id[VIDEO_EN].package_count == 0 and by_id[VIDEO_EN].latest is None
    assert read(engine, final=False).total == 2
    assert read(engine, final=True).total == 0

    def ids(sort: str, descending: bool = False) -> list[str]:
        return [v.video_id for v in read(engine, sort=sort, descending=descending).items]

    assert ids("video") == sorted([VIDEO_ID, VIDEO_EN])
    assert ids("packages", descending=True) == [VIDEO_ID, VIDEO_EN]
    # A Video without a title stays last whichever way the titles run.
    assert ids("title") == ids("title", descending=True) == [VIDEO_ID, VIDEO_EN]
    assert ids("updated", descending=True) == [VIDEO_ID, VIDEO_EN]


def test_an_alias_joins_a_legacy_item_to_its_video(engine: Engine) -> None:
    with engine.begin() as conn:
        add_family(conn, VIDEO_ID)
        conn.execute(
            text(
                "INSERT INTO video_alias (alias_kind, alias_id, video_id) "
                "VALUES ('package_id', 'PH-FRACTAL-003-001', :v)"
            ),
            {"v": VIDEO_ID},
        )
        conn.execute(
            text(
                "INSERT INTO inventory_item (package_id, package_revision, artifact_type, "
                "created_by_producer) VALUES ('PH-FRACTAL-003-001', '1.3', 'handoff', "
                "'video_editorial')"
            )
        )
    (row,) = read(engine).items
    assert row.package_count == 1
    assert row.latest is not None and row.latest.package_id == "PH-FRACTAL-003-001"


def test_detail_has_revisions_and_the_timeline_of_every_artifact(
    inventory_api: InventoryApi,  # noqa: F811
) -> None:
    for rev, at in (("1", "2026-12-01T08:00:00Z"), ("2", "2026-12-02T08:00:00Z")):
        body = request(
            **V2,
            package_revision=rev,
            video_id=VIDEO_ID,
            events=[status_event(f"e{rev}", "approved_for_handoff", at)],
        )
        assert inventory_api.post("video_editorial", body).status_code == 201
    with inventory_api.engine.connect() as conn:
        detail = inventory_videos.get_video(conn, VIDEO_ID)
        assert inventory_videos.get_video(conn, "nope_id_short_std") is None
    assert detail is not None
    assert [r.item.package_revision for r in detail.revisions] == ["2", "1"]
    assert [(e.package_revision, e.kind) for e in detail.timeline] == [
        ("1", "editorial.status_changed"),
        ("2", "editorial.status_changed"),
    ]
