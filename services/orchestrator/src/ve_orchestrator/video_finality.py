"""A video is final at its first successful upload to its brand's YouTube destination.

Design: docs/architecture/video-finality.md. After that the video takes no new package revision and
no new content. One thing stays open: the owner may send the very bytes that were published, or a
protected copy of the same master, to a platform other than YouTube. A database trigger
(``ve.video_final``) refuses everything else whatever the code does, and the checks here answer
first with a clear code. Every check locks the video row, so a new revision and the upload that
makes the video final never pass each other.

Only packages sent with intake v2 have a video (``video_package``). Anything else is left as it
was: these functions return without effect.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from ve_orchestrator.errors import ConflictError
from ve_persistence import audit

PUBLISHER = audit.Actor("system", "publisher")

# A destination's brand matches the package's at approval (publication._require_brand), and
# there is one destination per platform and brand, so a YouTube destination here is the brand's.
FINAL_PLATFORM = "youtube"

_VIDEO_OF_INSTANCE = text(
    """
    SELECT vp.video_id, vp.package_revision FROM intake_record r
    JOIN video_package vp
      ON vp.package_id = r.package_id AND vp.package_revision = r.package_revision
    WHERE r.workflow_instance_id = :i
    """
)

_LOCK = text("SELECT finalized_at FROM video WHERE video_id = :v FOR UPDATE")

# A handoff of the video to the destination whose upload has not failed: queued, uploading,
# waiting to retry, uncertain, or published.
_HANDOFFS = """
    FROM publication p
    JOIN approval a ON a.id = p.approval_id
    JOIN intake_record r ON r.workflow_instance_id = a.workflow_instance_id
    JOIN video_package vp
      ON vp.package_id = r.package_id AND vp.package_revision = r.package_revision
    LEFT JOIN publication_attempt t ON t.publication_id = p.id
    WHERE vp.video_id = :v AND (t.state IS NULL OR t.state <> 'FAILED')
"""
_ACTIVE = text(f"SELECT p.id {_HANDOFFS} AND p.destination = :d")
_TAKEN = text(f"SELECT DISTINCT p.destination {_HANDOFFS}")


# The artifact is what made its video final, or a protected copy of the master that came from.
def final_bytes_sql(artifact: str) -> str:
    """The condition for one artifact; ``artifact`` is a column or a parameter, never a value."""
    return f"""EXISTS (
        SELECT 1 FROM video fv
        JOIN publication f ON f.id = fv.final_publication_id
        LEFT JOIN media_protection fm ON fm.protected_artifact_id = f.artifact_id
        LEFT JOIN media_protection am ON am.protected_artifact_id = {artifact}
        WHERE f.artifact_id = {artifact}
           OR am.source_artifact_id IN (f.artifact_id, fm.source_artifact_id))"""  # noqa: S608


_FINAL_BYTES = text(f"SELECT {final_bytes_sql('CAST(:a AS uuid)')}")
_PLATFORM = text("SELECT platform FROM publishing_destination WHERE id = :d")

# For candidate queries: true when the production's video may not get another handoff to ``d``.
# ``r`` is the production's intake record and ``d`` the destination row.
BLOCKED_SQL = """
    EXISTS (
        SELECT 1 FROM video_package vp JOIN video v ON v.video_id = vp.video_id
        WHERE vp.package_id = r.package_id AND vp.package_revision = r.package_revision
          AND (v.finalized_at IS NOT NULL OR EXISTS (
              SELECT 1 FROM publication p2
              JOIN approval a2 ON a2.id = p2.approval_id
              JOIN intake_record r2 ON r2.workflow_instance_id = a2.workflow_instance_id
              JOIN video_package vp2
                ON vp2.package_id = r2.package_id AND vp2.package_revision = r2.package_revision
              LEFT JOIN publication_attempt t2 ON t2.publication_id = p2.id
              WHERE vp2.video_id = v.video_id AND p2.destination = d.id
                AND (t2.state IS NULL OR t2.state <> 'FAILED')))
    )
"""


def video_of(conn: Connection, instance_id: UUID) -> Any | None:
    """The video and package revision a production was made for, if it came from intake v2."""
    return conn.execute(_VIDEO_OF_INSTANCE, {"i": instance_id}).one_or_none()


def is_final_bytes(conn: Connection, artifact_id: UUID) -> bool:
    """Whether this file is what a final video published, or a protected copy of its master."""
    return bool(conn.execute(_FINAL_BYTES, {"a": artifact_id}).scalar_one())


def taken(conn: Connection, instance_id: UUID) -> set[str]:
    """The destinations that already have a handoff of this video that did not fail."""
    found = video_of(conn, instance_id)
    if found is None:
        return set()
    return set(conn.execute(_TAKEN, {"v": found.video_id}).scalars())


def require_open(
    conn: Connection,
    instance_id: UUID,
    *,
    prefix: str,
    destination: str | None = None,
    artifact_id: UUID | None = None,
    exclusive: bool = True,
    exclude_publication: UUID | None = None,
) -> None:
    """Refuse with ``<prefix>.video_final`` when the video is final, and, with a destination,
    ``<prefix>.video_active`` when another handoff of the video there has not failed.

    A final video still goes to a platform other than YouTube when ``artifact_id`` is the
    published file or a protected copy of its master. ``exclusive=False`` skips the check for
    another handoff, for a decision that hands nothing off. Locks the video row until the
    transaction ends.
    """
    found = video_of(conn, instance_id)
    if found is None:
        return
    finalized_at = conn.execute(_LOCK, {"v": found.video_id}).scalar_one()
    elsewhere = (
        finalized_at is not None
        and artifact_id is not None
        and conn.execute(_PLATFORM, {"d": destination}).scalar() not in (None, FINAL_PLATFORM)
        and is_final_bytes(conn, artifact_id)
    )
    if finalized_at is not None and not elsewhere:
        raise ConflictError(
            "The video is already published and final",
            code=f"{prefix}.video_final",
            details={"video_id": found.video_id},
        )
    if destination is not None and exclusive:
        active = next(
            (
                item
                for item in conn.execute(_ACTIVE, {"v": found.video_id, "d": destination}).scalars()
                if item != exclude_publication
            ),
            None,
        )
        if active is not None:
            raise ConflictError(
                "Another handoff of this video to this destination has not failed",
                code=f"{prefix}.video_active",
                details={"video_id": found.video_id, "publication_id": str(active)},
            )


def on_published(conn: Connection, publication_id: UUID, actor: audit.Actor = PUBLISHER) -> bool:
    """Make the video final if this is its first upload to its brand's YouTube destination.

    Call it in the transaction that records the upload as published. Returns whether this call
    made the video final; a later success leaves finality as it is.
    """
    found = conn.execute(
        text(
            """
            SELECT d.platform, vp.video_id, vp.package_revision FROM publication p
            JOIN publishing_destination d ON d.id = p.destination
            JOIN approval a ON a.id = p.approval_id
            JOIN intake_record r ON r.workflow_instance_id = a.workflow_instance_id
            JOIN video_package vp
              ON vp.package_id = r.package_id AND vp.package_revision = r.package_revision
            WHERE p.id = :p
            """
        ),
        {"p": publication_id},
    ).one_or_none()
    if found is None or found.platform != FINAL_PLATFORM:
        return False
    if conn.execute(_LOCK, {"v": found.video_id}).scalar_one() is not None:
        return False
    conn.execute(
        text(
            "UPDATE video SET finalized_at = now(), final_publication_id = :p, "
            "final_package_revision = :r WHERE video_id = :v"
        ),
        {"p": publication_id, "r": found.package_revision, "v": found.video_id},
    )
    audit.record(
        conn,
        actor=actor,
        action="video.finalized",
        entity_type="video",
        entity_id=found.video_id,
        after={
            "video_id": found.video_id,
            "publication_id": str(publication_id),
            "package_revision": found.package_revision,
        },
    )
    return True
