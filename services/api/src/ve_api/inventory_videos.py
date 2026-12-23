"""The inventory by Video: one row per Video, grouped by Topic, Series, and Episode.

A Video is known to the engine (``video``, with its family) and, before intake, only to a
producer (``inventory_item.video_id``). Both end up as one row. An artifact belongs to a Video
when a producer said so, when intake accepted it as a package of that Video, or when its
package or deliverable ID is an old alias of that Video; the three are merged on the key
``(package_id, package_revision)``, so an artifact two producers know is counted once. Items
with no Video stay in the package list (``inventory_query``). Nothing here writes.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Connection, text

from ve_api import inventory_query
from ve_api.inventory_query import ItemRow, TimelineEvent

_LINKS = """
SELECT l.video_id, l.package_id, l.package_revision, vp.video_revision,
       coalesce(i.created_at, r.created_at) AS at
FROM (
    SELECT package_id, package_revision, video_id FROM inventory_item WHERE video_id IS NOT NULL
    UNION
    SELECT package_id, package_revision, video_id FROM video_package
    UNION
    SELECT i.package_id, i.package_revision, a.video_id
    FROM inventory_item i JOIN video_alias a ON a.alias_id = i.package_id
    UNION
    SELECT r.package_id, r.package_revision, a.video_id
    FROM intake_record r JOIN video_alias a ON a.alias_id = r.package_id
) l
LEFT JOIN video_package vp
  ON vp.package_id = l.package_id AND vp.package_revision = l.package_revision
LEFT JOIN inventory_item i
  ON i.package_id = l.package_id AND i.package_revision = l.package_revision
LEFT JOIN intake_record r
  ON r.package_id = l.package_id AND r.package_revision = l.package_revision
"""


class VideoRow(BaseModel):
    video_id: str
    family_id: str | None
    topic_id: str | None
    topic_title: str | None
    series_id: str | None
    series_title: str | None
    episode_number: int | None
    family_title: str | None
    lang: str | None
    language: str | None
    format: str | None
    edition: str | None
    finalized_at: datetime | None
    final_publication_id: UUID | None  # the upload that made it final; metadata changes go there
    package_count: int
    title: str | None  # the title of its current artifact
    latest: ItemRow | None  # the current artifact: the highest video revision, else the newest


class VideoPage(BaseModel):
    items: list[VideoRow]
    total: int
    page: int
    page_size: int


class VideoRevision(BaseModel):
    video_revision: int | None
    item: ItemRow
    render_fingerprint: str | None  # what the revision asks the engine to render from
    same_render_input_as: str | None  # the latest earlier revision with the same inputs


class VideoTimelineEvent(TimelineEvent):
    package_id: str
    package_revision: str


class VideoDetail(BaseModel):
    video: VideoRow
    revisions: list[VideoRevision]
    timeline: list[VideoTimelineEvent]


class _Base(BaseModel):
    video_id: str
    family_id: str | None = None
    topic_id: str | None = None
    series_id: str | None = None
    episode_number: int | None = None
    lang: str | None = None
    language: str | None = None
    format: str | None = None
    edition: str | None = None
    finalized_at: datetime | None = None
    final_publication_id: UUID | None = None


def _bases(conn: Connection, links: dict[str, list[Any]]) -> dict[str, _Base]:
    """Every Video the engine or a producer knows, with the fields that group and filter."""
    out: dict[str, _Base] = {}
    for row in conn.execute(
        text(
            "SELECT v.video_id, v.family_id, f.topic_id, f.series_id, f.episode_number, v.lang, "
            "v.language, v.format, v.edition, v.finalized_at, v.final_publication_id FROM video v "
            "JOIN video_family f ON f.family_id = v.family_id"
        )
    ):
        out[row.video_id] = _Base(**row._mapping)
    topics = {
        row.video_id: row.topic_id
        for row in conn.execute(
            text(
                "SELECT video_id, min(topic_id) AS topic_id FROM inventory_item "
                "WHERE video_id IS NOT NULL AND topic_id IS NOT NULL GROUP BY video_id"
            )
        )
    }
    for video_id in set(links) | set(topics):
        if video_id not in out:
            # Known only to a producer: the ID is <slug>_<lang>_<format>_<edition>.
            parts = video_id.split("_")
            lang, form, edition = (parts[1], parts[2], parts[3]) if len(parts) == 4 else (None,) * 3
            out[video_id] = _Base(video_id=video_id, lang=lang, format=form, edition=edition)
        if out[video_id].topic_id is None:
            out[video_id].topic_id = topics.get(video_id)
    return out


def _links(conn: Connection, only: str | None = None) -> dict[str, list[Any]]:
    """The artifacts of each Video, current one last."""
    sql = f"SELECT * FROM ({_LINKS}) x " + ("WHERE x.video_id = :v " if only else "")  # noqa: S608
    found: dict[str, list[Any]] = defaultdict(list)
    for row in conn.execute(text(sql), {"v": only} if only else {}):
        found[row.video_id].append(row)
    for rows in found.values():
        rows.sort(key=lambda r: (r.video_revision or 0, r.at, r.package_id, r.package_revision))
    return found


def _labels(conn: Connection) -> dict[tuple[str, str], str]:
    return {
        (row.kind, row.label_id): row.title
        for row in conn.execute(text("SELECT kind, label_id, title FROM inventory_label"))
    }


def _row(
    base: _Base, links: list[Any], latest: ItemRow | None, labels: dict[tuple[str, str], str]
) -> VideoRow:
    return VideoRow(
        **base.model_dump(),
        topic_title=labels.get(("topic", base.topic_id or "")),
        series_title=labels.get(("series", base.series_id or "")),
        family_title=labels.get(("family", base.family_id or "")),
        package_count=len(links),
        title=latest.title if latest else None,
        latest=latest,
    )


def _sort_key(base: _Base) -> tuple[Any, ...]:
    return (
        base.topic_id or "",
        base.series_id or "",
        base.episode_number if base.episode_number is not None else 0,
        base.video_id,
    )


def _sorted(
    conn: Connection,
    videos: list[_Base],
    links: dict[str, list[Any]],
    sort: str,
    descending: bool,
) -> list[_Base]:
    """Every Video ordered by one column; a Video without a value stays last either way."""
    heads = inventory_query.headlines(conn) if sort in ("title", "updated") else {}

    def value(video: _Base) -> Any:
        rows = links.get(video.video_id, [])
        if sort == "video":
            return video.video_id
        if sort == "packages":
            return len(rows)
        if not rows:
            return None
        head = heads.get((rows[-1].package_id, rows[-1].package_revision))
        if head is None:
            return None
        title, updated = head
        return (title.lower() if title else None) if sort == "title" else updated

    values = {v.video_id: value(v) for v in videos}
    known = sorted(
        (v for v in videos if values[v.video_id] is not None),
        key=lambda v: (values[v.video_id], v.video_id),
        reverse=descending,
    )
    return known + [v for v in videos if values[v.video_id] is None]


def list_videos(
    conn: Connection,
    *,
    topic_id: str | None,
    series_id: str | None,
    family_id: str | None,
    lang: str | None,
    format: str | None,
    final: bool | None,
    page: int,
    page_size: int,
    sort: str | None = None,
    descending: bool = True,
) -> VideoPage:
    """One page of Videos, filtered: in Topic, Series, Episode order unless ``sort`` asks."""
    links = _links(conn)
    bases = _bases(conn, links)

    def keep(b: _Base) -> bool:
        return (
            (topic_id is None or b.topic_id == topic_id)
            and (series_id is None or b.series_id == series_id)
            and (family_id is None or b.family_id == family_id)
            and (lang is None or b.lang == lang)
            and (format is None or b.format == format)
            and (final is None or (b.finalized_at is not None) == final)
        )

    chosen = sorted((b for b in bases.values() if keep(b)), key=_sort_key)
    if sort is not None:
        chosen = _sorted(conn, chosen, links, sort, descending)
    skip = (page - 1) * page_size
    labels = _labels(conn)
    items = []
    for base in chosen[skip : skip + page_size]:
        rows = links.get(base.video_id, [])
        latest = (
            inventory_query.get_item(conn, rows[-1].package_id, rows[-1].package_revision)
            if rows
            else None
        )
        items.append(_row(base, rows, latest, labels))
    return VideoPage(items=items, total=len(chosen), page=page, page_size=page_size)


def get_video(conn: Connection, video_id: str) -> VideoDetail | None:
    """One Video with its artifacts (one per revision) and the timeline of all of them."""
    links = _links(conn, only=video_id)
    base = _bases(conn, links).get(video_id)
    if base is None:
        return None
    rows = links.get(video_id, [])
    revisions: list[VideoRevision] = []
    timeline: list[VideoTimelineEvent] = []
    seen: dict[str, str] = {}
    for link in rows:
        item = inventory_query.get_item(conn, link.package_id, link.package_revision)
        if item is None:
            continue
        fingerprint = conn.execute(
            text(
                "SELECT render_fingerprint FROM intake_record "
                "WHERE package_id = :p AND package_revision = :r"
            ),
            {"p": link.package_id, "r": link.package_revision},
        ).scalar_one_or_none()
        revisions.append(
            VideoRevision(
                video_revision=link.video_revision,
                item=item,
                render_fingerprint=fingerprint,
                same_render_input_as=seen.get(fingerprint) if fingerprint else None,
            )
        )
        if fingerprint:
            seen[fingerprint] = link.package_revision
        timeline += [
            VideoTimelineEvent(
                **event.model_dump(),
                package_id=link.package_id,
                package_revision=link.package_revision,
            )
            for event in inventory_query.timeline(conn, link.package_id, link.package_revision)
        ]
    timeline.sort(key=lambda e: (e.occurred_at, e.id))
    latest = revisions[-1].item if revisions else None
    return VideoDetail(
        video=_row(base, rows, latest, _labels(conn)),
        revisions=list(reversed(revisions)),  # newest first
        timeline=timeline,
    )
