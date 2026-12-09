"""What any submitter may learn about a video: its identity and every package revision of it.

A video is named by intake contract v2 (``ve_api.intake``). Unlike ``GET /v1/intake/...``, this
read is not limited to the credential that sent a package: an editorial tool that checks whether
a video was already published must see the packages another credential sent.
"""

from __future__ import annotations

from pydantic import BaseModel
from sqlalchemy import Connection, select

from ve_api import intake_status
from ve_orchestrator.errors import NotFoundError
from ve_persistence.schema import video, video_family, video_package

MAX_PACKAGES = 100  # a video has a handful; the bound keeps one read cheap


class Family(BaseModel):
    family_id: str
    family_slug: str
    topic_id: str
    series_id: str | None = None
    episode_number: int | None = None


class VideoPackage(BaseModel):
    video_revision: int
    status: intake_status.IntakeStatus


class VideoStatus(BaseModel):
    """The ``GET /v1/videos/{video_id}`` reply."""

    video_id: str
    family: Family
    language: str
    format: str
    edition: str
    packages: list[VideoPackage]


def read(conn: Connection, video_id: str) -> VideoStatus:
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
        packages=[
            VideoPackage(
                video_revision=row.video_revision,
                status=intake_status.read(conn, row.package_id, row.package_revision, None),
            )
            for row in rows
        ],
    )
