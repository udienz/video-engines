#!/usr/bin/env python3
"""Persist the latest-accepted-revision rule on productions created before it existed.

Reads derive the active revision on their own (``ve_orchestrator.supersession.stale_sql``), so the
dashboard and the approval gate are already correct without this script. This script writes the
marker (``workflow_instance.superseded_at``) and cancels the unfinished productions that a later
accepted package revision of the same Video replaced, exactly as a new intake acceptance does.

It is deterministic and idempotent: a second run changes nothing. It runs as a dry run unless
``--apply`` is given, and it reports a conflict instead of guessing when the active revision of a
Video cannot be determined.

Usage:
    python scripts/reconcile_superseded_instances.py --dry-run
    python scripts/reconcile_superseded_instances.py --apply
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from ve_orchestrator import supersession
from ve_persistence import audit
from ve_persistence.db import make_engine

SECRET_FILE = Path("/run/secrets/ve_database_url")
ACTOR = audit.Actor("system", "superseded-reconciliation")


def _database_url(explicit: str | None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("VE_DATABASE_URL")
    if env:
        return env
    if SECRET_FILE.exists():
        return SECRET_FILE.read_text(encoding="utf-8").strip()
    raise SystemExit(
        "Set VE_DATABASE_URL, pass --database-url, or mount /run/secrets/ve_database_url"
    )


def _videos(conn: Connection) -> list[str]:
    return list(
        conn.execute(
            text(
                "SELECT DISTINCT vp.video_id FROM video_package vp "
                "JOIN intake_record ir ON ir.package_id = vp.package_id "
                "AND ir.package_revision = vp.package_revision "
                "WHERE ir.workflow_instance_id IS NOT NULL ORDER BY vp.video_id"
            )
        ).scalars()
    )


def plan(conn: Any, video_id: str) -> dict[str, Any]:
    """What reconciliation would do for one Video, without changing anything."""
    latest = supersession.latest_of_video(conn, video_id)
    if latest is None or latest.workflow_instance_id is None:
        return {"video_id": video_id, "conflict": "No active production for the accepted revision"}
    keep = latest.workflow_instance_id
    kept = conn.execute(
        text("SELECT superseded_at FROM workflow_instance WHERE id = :id"), {"id": keep}
    ).one_or_none()
    if kept is None or kept.superseded_at is not None:
        return {
            "video_id": video_id,
            "conflict": "The active revision's production is itself superseded",
            "keep_instance_id": str(keep),
        }
    rows = conn.execute(
        text(
            "SELECT i.id, i.state FROM workflow_instance i "
            "JOIN intake_record ir ON ir.workflow_instance_id = i.id "
            "JOIN video_package vp ON vp.package_id = ir.package_id "
            "AND vp.package_revision = ir.package_revision "
            "WHERE vp.video_id = :video_id AND i.id <> :keep "
            "AND i.superseded_at IS NULL ORDER BY i.created_at, i.id"
        ),
        {"video_id": video_id, "keep": keep},
    ).all()
    return {
        "video_id": video_id,
        "keep_instance_id": str(keep),
        "keep_package_revision": latest.package_revision,
        "supersede": [
            {
                "instance_id": str(row.id),
                "state": row.state,
                "cancel": row.state not in ("SUCCEEDED", "FAILED", "CANCELLED"),
            }
            for row in rows
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Report only (default)")
    mode.add_argument("--apply", action="store_true", help="Write the markers and cancel")
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)
    apply = bool(args.apply)

    engine = make_engine(_database_url(args.database_url))
    report: dict[str, Any] = {"dry_run": not apply, "videos": [], "conflicts": []}
    marked = cancelled = 0
    try:
        with engine.connect() as conn:
            videos = _videos(conn)
        for video_id in videos:
            with engine.begin() as conn:
                entry = plan(conn, video_id)
                if "conflict" in entry:
                    report["conflicts"].append(entry)
                    continue
                if apply and entry["supersede"]:
                    supersession.supersede_earlier(
                        conn, video_id, UUID(entry["keep_instance_id"]), actor=ACTOR
                    )
                marked += len(entry["supersede"])
                cancelled += sum(1 for s in entry["supersede"] if s["cancel"])
                if entry["supersede"]:
                    report["videos"].append(entry)
    finally:
        engine.dispose()
    report["would_mark_or_marked"] = marked
    report["would_cancel_or_cancelled"] = cancelled
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
