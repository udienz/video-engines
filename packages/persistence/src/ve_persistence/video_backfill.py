"""Link the videos editorial made before ``video_id`` existed to Family and Video rows.

    python -m ve_persistence.video_backfill --map legacy-video-map.json            # dry run
    python -m ve_persistence.video_backfill --map legacy-video-map.json --apply    # commit

The map is ``scripts/map_legacy_videos.py --output`` from ``udienz/video-editorial``. For each
video in it this creates the family, the video, its aliases (the old package and deliverable
IDs), and a ``video_package`` row for every accepted package revision under the old package ID.
A video that already has a successful YouTube upload then becomes final, at the time of its
first one (DM11). Nothing in the history is changed: ``intake_record``, ``approval``,
``publication``, and ``audit_event`` are only read.

The whole run is one transaction. A dry run does the same writes and rolls them back, so the
triggers and constraints judge it as they would the real run. Running it again creates no rows
except one more ``video.backfilled`` audit event, which records that run.
Design: docs/architecture/video-finality.md. Reads VE_DATABASE_URL.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging

ACTOR = audit.Actor("system", "video-backfill")
FINAL_PLATFORM = "youtube"
TABLES = ("video_family", "video", "video_alias", "video_package")


class MapError(ValueError):
    pass


@dataclass
class Report:
    videos: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    unmapped_packages: list[str] = field(default_factory=list)
    unmapped_published: list[str] = field(default_factory=list)
    intake_records: int = 0
    created: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TABLES, 0))
    finalized: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "videos": self.videos,
            "problems": self.problems,
            "unmapped_packages": self.unmapped_packages,
            "unmapped_published": self.unmapped_published,
            "intake_records": self.intake_records,
            "created": self.created,
            "finalized": self.finalized,
        }


def read_map(path: Path) -> list[dict[str, Any]]:
    """The videos of a map file, with the fields the backfill needs checked."""
    rows: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))["videos"]
    need = (
        "video_id",
        "family_id",
        "family_slug",
        "topic_id",
        "language",
        "format",
        "edition",
        "aliases",
    )
    for row in rows:
        gone = [k for k in need if not row.get(k)]
        if gone or len(row["aliases"]) < 1:
            raise MapError(f"{row.get('video_id')}: missing {', '.join(gone) or 'aliases'}")
    return rows


def _count(conn: Connection, table: str) -> int:
    return int(conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # noqa: S608


def _video_revision(package_revision: str) -> int | None:
    head = package_revision.split(".")[0]
    return int(head) if head.isdigit() and int(head) >= 1 else None


_PUBLISHED = text(
    """
    SELECT p.id AS publication_id, r.package_id, r.package_revision, t.remote_id,
           coalesce(
               (SELECT min(e.occurred_at) FROM audit_event e
                WHERE e.action = 'publication.published' AND e.entity_id = p.id::text),
               t.updated_at) AS published_at
    FROM publication_attempt t
    JOIN publication p ON p.id = t.publication_id
    JOIN publishing_destination d ON d.id = p.destination
    JOIN approval a ON a.id = p.approval_id
    JOIN intake_record r ON r.workflow_instance_id = a.workflow_instance_id
    WHERE t.state = 'PUBLISHED' AND d.platform = :platform
    ORDER BY published_at, p.id
    """
)


def run(conn: Connection, rows: list[dict[str, Any]]) -> Report:
    """Write everything the map says in the open transaction and report. The caller commits."""
    report = Report()
    report.intake_records = _count(conn, "intake_record")
    history = {
        t: _count(conn, t) for t in ("intake_record", "approval", "publication", "audit_event")
    }
    before = {t: _count(conn, t) for t in TABLES}
    seen: dict[str, str] = {}
    for row in rows:
        for key in (row["video_id"], row["family_slug"], row["family_id"], *row["aliases"]):
            if key in seen:
                report.problems.append(
                    f"{key} appears in the map for {seen[key]} and {row['video_id']}"
                )
            seen[key] = row["video_id"]
    if report.problems:
        return report

    published = conn.execute(_PUBLISHED, {"platform": FINAL_PLATFORM}).all()
    mapped_packages = {a for row in rows for a in row["aliases"]}
    for item in published:
        if item.package_id not in mapped_packages:
            report.unmapped_published.append(f"{item.package_id} {item.package_revision}")
    report.unmapped_packages = sorted(
        conn.execute(
            text("SELECT DISTINCT package_id FROM intake_record WHERE NOT (package_id = ANY(:m))"),
            {"m": sorted(mapped_packages)},
        ).scalars()
    )

    for row in rows:
        entry = {
            "video_id": row["video_id"],
            "aliases": row["aliases"],
            "packages": [],
            "final": None,
        }
        report.videos.append(entry)
        family = conn.execute(
            text("SELECT family_slug FROM video_family WHERE family_id = :f"),
            {"f": row["family_id"]},
        ).scalar_one_or_none()
        taken = conn.execute(
            text("SELECT family_id FROM video_family WHERE family_slug = :s"),
            {"s": row["family_slug"]},
        ).scalar_one_or_none()
        if (family is not None and family != row["family_slug"]) or (
            taken is not None and taken != row["family_id"]
        ):
            report.problems.append(
                f"{row['video_id']}: the family or its slug already exists differently"
            )
            continue
        if family is None:
            conn.execute(
                text(
                    "INSERT INTO video_family "
                    "(family_id, family_slug, topic_id, series_id, episode_number) "
                    "VALUES (:f, :s, :t, :si, :e)"
                ),
                {
                    "f": row["family_id"],
                    "s": row["family_slug"],
                    "t": row["topic_id"],
                    "si": row.get("series_id"),
                    "e": row.get("episode_number") if row.get("series_id") else None,
                },
            )
            report.created["video_family"] += 1
        known = conn.execute(
            text("SELECT family_id, language FROM video WHERE video_id = :v"),
            {"v": row["video_id"]},
        ).one_or_none()
        if known is not None and (
            known.family_id != row["family_id"] or known.language != row["language"]
        ):
            report.problems.append(f"{row['video_id']}: the video already exists differently")
            continue
        if known is None:
            conn.execute(
                text(
                    "INSERT INTO video (video_id, family_id, lang, language, format, edition) "
                    "VALUES (:v, :f, :l, :lang, :fmt, :e)"
                ),
                {
                    "v": row["video_id"],
                    "f": row["family_id"],
                    "l": row["language"].split("-")[0],
                    "lang": row["language"],
                    "fmt": row["format"],
                    "e": row["edition"],
                },
            )
            report.created["video"] += 1
        for alias_id, kind in zip(row["aliases"], ("package_id", "deliverable_id"), strict=False):
            other = conn.execute(
                text("SELECT video_id FROM video_alias WHERE alias_kind = :k AND alias_id = :a"),
                {"k": kind, "a": alias_id},
            ).scalar_one_or_none()
            if other not in (None, row["video_id"]):
                report.problems.append(f"alias {alias_id} already names {other}")
            elif other is None:
                conn.execute(
                    text(
                        "INSERT INTO video_alias (alias_kind, alias_id, video_id) "
                        "VALUES (:k, :a, :v)"
                    ),
                    {"k": kind, "a": alias_id, "v": row["video_id"]},
                )
                report.created["video_alias"] += 1
        old_id = row["aliases"][0]
        records = conn.execute(
            text(
                "SELECT r.package_revision, vp.video_id AS linked FROM intake_record r "
                "LEFT JOIN video_package vp ON vp.package_id = r.package_id "
                "AND vp.package_revision = r.package_revision "
                "WHERE r.package_id = :p ORDER BY r.created_at"
            ),
            {"p": old_id},
        ).all()
        for record in records:
            number = _video_revision(record.package_revision)
            entry["packages"].append(record.package_revision)
            if record.linked not in (None, row["video_id"]):
                report.problems.append(
                    f"{old_id} {record.package_revision} already belongs to {record.linked}"
                )
            elif record.linked is None and number is None:
                report.problems.append(
                    f"{old_id} {record.package_revision}: no video revision to take"
                )
            elif record.linked is None:
                conn.execute(
                    text(
                        "INSERT INTO video_package "
                        "(package_id, package_revision, video_id, video_revision) "
                        "VALUES (:p, :r, :v, :n)"
                    ),
                    {"p": old_id, "r": record.package_revision, "v": row["video_id"], "n": number},
                )
                report.created["video_package"] += 1
        firsts = [p for p in published if p.package_id == old_id]
        if firsts:
            first = firsts[0]
            entry["final"] = {
                "publication_id": str(first.publication_id),
                "package_revision": first.package_revision,
                "remote_id": first.remote_id,
                "published_at": first.published_at.isoformat(),
            }
            done = conn.execute(
                text(
                    "UPDATE video SET finalized_at = :t, final_publication_id = :p, "
                    "final_package_revision = :r WHERE video_id = :v AND finalized_at IS NULL"
                ),
                {
                    "t": first.published_at,
                    "p": first.publication_id,
                    "r": first.package_revision,
                    "v": row["video_id"],
                },
            ).rowcount
            report.finalized += done

    after = {t: _count(conn, t) for t in history}
    if after != history:
        report.problems.append(f"history changed: {history} became {after}")
    for table in TABLES:
        if _count(conn, table) != before[table] + report.created[table]:
            report.problems.append(f"{table}: row count does not match what was created")
    unlinked = conn.execute(
        text(
            "SELECT r.package_id, r.package_revision FROM intake_record r "
            "WHERE r.package_id = ANY(:m) AND NOT EXISTS (SELECT 1 FROM video_package vp "
            "WHERE vp.package_id = r.package_id AND vp.package_revision = r.package_revision)"
        ),
        {"m": sorted(mapped_packages)},
    ).all()
    report.problems += [f"{u.package_id} {u.package_revision} has no video" for u in unlinked]
    if not report.problems:
        audit.record(
            conn,
            actor=ACTOR,
            action="video.backfilled",
            entity_type="video",
            entity_id="legacy",
            after={"videos": len(rows), "created": report.created, "finalized": report.finalized},
        )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ve_persistence.video_backfill")
    parser.add_argument(
        "--map", type=Path, required=True, help="legacy-video-map.json from video-editorial"
    )
    parser.add_argument(
        "--apply", action="store_true", help="commit; without it the run is rolled back"
    )
    args = parser.parse_args(argv)
    configure_logging("video-backfill", fmt="console")
    try:
        settings = load_settings(DatabaseSettings)
        rows = read_map(args.map)
    except (ConfigurationError, MapError, OSError, ValueError, KeyError) as exc:
        logging.getLogger("video-backfill").error(str(exc))
        return 2
    engine = make_engine(settings.database_url.get_secret_value())
    with engine.connect() as conn:
        transaction = conn.begin()
        report = run(conn, rows)
        commit = args.apply and not report.problems
        transaction.commit() if commit else transaction.rollback()
    print(json.dumps(report.as_dict(), indent=2, ensure_ascii=False, default=str))
    state = (
        "committed"
        if commit
        else "rolled back" + (" (dry run)" if not args.apply else " (problems found)")
    )
    print(
        f"video backfill {state}: {len(rows)} videos, {report.created}, {report.finalized} final",
        file=sys.stderr,
    )
    for problem in report.problems:
        print(f"problem: {problem}", file=sys.stderr)
    return 1 if report.problems else 0


if __name__ == "__main__":
    sys.exit(main())
