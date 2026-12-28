"""Protected deliverables, the shared logo, the description footer, and planned fan-out.

``protection_logo`` and ``publishing_footer`` keep every version the owner saved.
``media_protection`` ties a protected file to the clean master and the production it came from.
A destination gets the public address of its channel, and a handoff keeps the footer it was
approved with.

The finality guard gains one narrow case: a handoff of the very artifact that made the video
final, to a destination the owner had already approved before that moment. Nothing new can be
approved, and no other bytes can follow (docs/architecture/video-finality.md).

Revision ID: 0043
Revises: 0042
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UUID = postgresql.UUID(as_uuid=True)
_SHA = "~ '^[0-9a-f]{64}$'"

_FINAL_OF_INSTANCE = """
    SELECT v.video_id FROM intake_record r
    JOIN video_package vp
      ON vp.package_id = r.package_id AND vp.package_revision = r.package_revision
    JOIN video v ON v.video_id = vp.video_id
    WHERE r.workflow_instance_id = {instance} AND v.finalized_at IS NOT NULL
"""
_BY_APPROVAL = "(SELECT a.workflow_instance_id FROM approval a WHERE a.id = NEW.approval_id)"
# The one handoff a final video still takes: the same bytes, to a target approved beforehand.
_PLANNED = """
    AND NOT EXISTS (
        SELECT 1 FROM approval a
        JOIN publication f ON f.id = v.final_publication_id
        WHERE a.id = NEW.approval_id AND a.decision = 'APPROVED'
          AND a.artifact_id = f.artifact_id AND a.created_at <= v.finalized_at)
"""


def _guard(planned: str) -> str:
    by_instance = _FINAL_OF_INSTANCE.format(instance="NEW.workflow_instance_id")
    by_approval = _FINAL_OF_INSTANCE.format(instance=_BY_APPROVAL) + planned
    return f"""
        CREATE OR REPLACE FUNCTION ve_reject_final_video() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            final_video text;
        BEGIN
            IF TG_TABLE_NAME = 'video_package' THEN
                SELECT video_id INTO final_video FROM video
                WHERE video_id = NEW.video_id AND finalized_at IS NOT NULL;
            ELSIF TG_TABLE_NAME = 'approval' THEN
                IF NEW.decision NOT IN ('APPROVED', 'AUTO_APPROVED') THEN
                    RETURN NEW;
                END IF;
                {by_instance} INTO final_video;
            ELSE
                {by_approval} INTO final_video;
            END IF;
            IF final_video IS NOT NULL THEN
                RAISE EXCEPTION USING ERRCODE = '23000',
                    MESSAGE = 've.video_final: video ' || final_video || ' is final';
            END IF;
            RETURN NEW;
        END
        $$
    """  # noqa: S608 - fixed fragments only


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "protection_logo",
        sa.Column("version", sa.Integer(), sa.Identity(always=True), primary_key=True),
        sa.Column("artifact_id", _UUID, sa.ForeignKey("artifact.id"), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        _created_at(),
        sa.CheckConstraint(f"sha256 {_SHA}", name="sha256_format"),
        comment="Every shared logo the owner saved; the newest is the one in use",
    )
    op.create_table(
        "media_protection",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("source_artifact_id", _UUID, sa.ForeignKey("artifact.id"), nullable=False),
        sa.Column(
            "production_instance_id", _UUID, sa.ForeignKey("workflow_instance.id"), nullable=False
        ),
        sa.Column(
            "protection_instance_id", _UUID, sa.ForeignKey("workflow_instance.id"), nullable=False
        ),
        sa.Column(
            "logo_version",
            sa.Integer(),
            sa.ForeignKey("protection_logo.version"),
            nullable=False,
        ),
        sa.Column("brand_id", sa.Text()),
        sa.Column("protected_artifact_id", _UUID, sa.ForeignKey("artifact.id")),
        sa.Column("protected_sha256", sa.Text()),
        sa.Column("fingerprint", postgresql.JSONB()),
        sa.Column("created_by", sa.Text(), nullable=False),
        _created_at(),
        sa.UniqueConstraint("protection_instance_id"),
        sa.UniqueConstraint("protected_artifact_id"),
        sa.CheckConstraint(
            "(protected_artifact_id IS NULL) = (protected_sha256 IS NULL)",
            name="protected_complete",
        ),
        comment="One protection run of a clean master; the master itself is never published",
    )
    op.create_index(
        op.f("ix_media_protection_source_artifact_id_id"),
        "media_protection",
        ["source_artifact_id", "id"],
    )
    op.create_table(
        "publishing_footer",
        sa.Column("version", sa.Integer(), sa.Identity(always=True), primary_key=True),
        sa.Column("document", postgresql.JSONB(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        _created_at(),
        sa.CheckConstraint("jsonb_typeof(document) = 'object'", name="document_object"),
        comment="Every description footer the owner saved; the newest is the one in use",
    )
    op.add_column(
        "publishing_destination",
        sa.Column("profile_url", sa.Text(), comment="Public address of the official channel"),
    )
    op.add_column(
        "publishing_destination",
        sa.Column("profile_label", sa.Text(), comment="Public name of the official channel"),
    )
    op.add_column(
        "publication_plan",
        sa.Column("footer", postgresql.JSONB(), comment="The description footer as approved"),
    )
    op.execute(_guard(_PLANNED))


def downgrade() -> None:
    op.execute(_guard(""))
    op.drop_column("publication_plan", "footer")
    op.drop_column("publishing_destination", "profile_label")
    op.drop_column("publishing_destination", "profile_url")
    op.drop_table("publishing_footer")
    op.drop_table("media_protection")
    op.drop_table("protection_logo")
