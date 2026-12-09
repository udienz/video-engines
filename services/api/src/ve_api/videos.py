"""What any submitter may learn about a video: its identity and every package revision of it.

A video is named by intake contract v2 (``ve_api.intake``). Unlike ``GET /v1/intake/...``, this
read is not limited to the credential that sent a package: an editorial tool that checks whether
a video was already published must see the packages another credential sent. For that reason
it shows only where each package stands, never its workflow instance, reason code, or output
artifact: those stay with ``GET /v1/intake/...`` and the credential that sent the package.
"""

from __future__ import annotations

from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import Connection, select

from ve_api import intake_status
from ve_orchestrator.errors import NotFoundError
from ve_persistence.schema import (
    intake_record,
    video,
    video_alias,
    video_family,
    video_package,
)

MAX_PACKAGES = 100  # a video has a handful; the bound keeps one read cheap


class Family(BaseModel):
    family_id: str
    family_slug: str
    topic_id: str
    series_id: str | None = None
    episode_number: int | None = None


class VideoPackage(BaseModel):
    package_revision: str
    video_revision: int
    status: intake_status.Status
    stages: intake_status.Stages
    accepted_at: AwareDatetime
    # The hash of the render inputs stays out of this reply: any submitter reads it, and a plain
    # hash of asset hashes would let one confirm a guess about another's assets. Only the
    # match is shown.
    render_fingerprint: str | None = Field(default=None, exclude=True)
    # The latest earlier revision of this video with the same render inputs.
    same_render_input_as: str | None = None


def _package(
    conn: Connection, package_id: str, package_revision: str, video_revision: int
) -> VideoPackage:
    full = intake_status.read(conn, package_id, package_revision, None)
    return VideoPackage(
        package_revision=package_revision,
        video_revision=video_revision,
        status=full.status,
        stages=full.stages,
        accepted_at=full.accepted_at,
        render_fingerprint=conn.execute(
            select(intake_record.c.render_fingerprint).where(
                intake_record.c.package_id == package_id,
                intake_record.c.package_revision == package_revision,
            )
        ).scalar_one_or_none(),
    )


class VideoStatus(BaseModel):
    """The ``GET /v1/videos/{video_id}`` reply."""

    video_id: str
    family: Family
    language: str
    format: str
    edition: str
    # Set once, at the first upload to the brand's YouTube destination; then nothing is sent again.
    finalized_at: AwareDatetime | None = None
    final_package_revision: str | None = None
    packages: list[VideoPackage]


def same_inputs(packages: list[VideoPackage]) -> list[VideoPackage]:
    """Name, for each revision, the latest earlier one that asks for the same render."""
    seen: dict[str, str] = {}
    for package in packages:
        fingerprint = package.render_fingerprint
        if fingerprint is not None:
            package.same_render_input_as = seen.get(fingerprint)
            seen[fingerprint] = package.package_revision
    return packages


def read(conn: Connection, video_id: str) -> VideoStatus:
    """The video, by its ID or by an old package or deliverable ID that names it."""
    alias = conn.execute(
        select(video_alias.c.video_id).where(video_alias.c.alias_id == video_id)
    ).scalar_one_or_none()
    video_id = alias or video_id
    found = conn.execute(
        select(video, video_family)
        .join(video_family, video_family.c.family_id == video.c.family_id)
        .where(video.c.video_id == video_id)
    ).one_or_none()
    if found is None:
        raise NotFoundError("No such video", code="video.not_found")
    rows = conn.execute(
        select(
            video_package.c.package_id,
            video_package.c.package_revision,
            video_package.c.video_revision,
        )
        .where(video_package.c.video_id == video_id)
        .order_by(video_package.c.created_at, video_package.c.package_revision)
        .limit(MAX_PACKAGES)
    ).all()
    return VideoStatus(
        video_id=found.video_id,
        family=Family(
            family_id=found.family_id,
            family_slug=found.family_slug,
            topic_id=found.topic_id,
            series_id=found.series_id,
            episode_number=found.episode_number,
        ),
        language=found.language,
        format=found.format,
        edition=found.edition,
        finalized_at=found.finalized_at,
        final_package_revision=found.final_package_revision,
        packages=same_inputs(
            [
                _package(conn, row.package_id, row.package_revision, row.video_revision)
                for row in rows
            ]
        ),
    )
