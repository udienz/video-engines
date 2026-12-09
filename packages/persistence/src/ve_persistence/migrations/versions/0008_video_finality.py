"""Video finality, uncertain uploads, and one record per platform video.

Revision ID: 0008
Revises: 0007
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The video a production, an approval, or a handoff belongs to, when it came from intake v2.
_VIDEO_OF_INSTANCE = """
    SELECT v.video_id FROM intake_record r
    JOIN video_package vp
      ON vp.package_id = r.package_id AND vp.package_revision = r.package_revision
    JOIN video v ON v.video_id = vp.video_id
    WHERE r.workflow_instance_id = {instance} AND v.finalized_at IS NOT NULL
"""


def upgrade() -> None:
    op.add_column(
        "video",
        sa.Column(
            "finalized_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Set once, at the first upload to the brand's YouTube destination",
        ),
    )
    op.add_column(
        "video", sa.Column("final_publication_id", postgresql.UUID(as_uuid=True), nullable=True)
    )
    op.add_column("video", sa.Column("final_package_revision", sa.Text(), nullable=True))
    op.create_foreign_key(
        op.f("fk_video_final_publication_id_publication"),
        "video",
        "publication",
        ["final_publication_id"],
        ["id"],
    )
    op.create_check_constraint(
        op.f("ck_video_finality_complete"),
        "video",
        "(finalized_at IS NULL) = (final_publication_id IS NULL) "
        "AND (finalized_at IS NULL) = (final_package_revision IS NULL)",
    )
    op.create_table_comment(
        "video",
        "One language, format, and edition of an episode. Identity never changes; finality is "
        "set once (ve.video_final)",
        existing_comment=(
            "One language, format, and edition of an episode. Immutable like video_family"
        ),
    )

    op.drop_constraint(
        op.f("ck_publication_attempt_state_valid"), "publication_attempt", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_publication_attempt_state_valid"),
        "publication_attempt",
        "state IN ('UPLOADING', 'RETRY_WAIT', 'PUBLISHED', 'FAILED', 'UNCERTAIN')",
    )
    op.create_index(
        op.f("ix_publication_attempt_remote_id"),
        "publication_attempt",
        ["remote_id"],
        unique=True,
        postgresql_where=sa.text("remote_id IS NOT NULL"),
    )

    # A video row: identity never changes, finality is written once, nothing is deleted.
    op.execute("DROP TRIGGER video_immutable ON video")
    op.execute(
        """
        CREATE FUNCTION ve_video_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE'
               OR (NEW.video_id, NEW.family_id, NEW.lang, NEW.language, NEW.format, NEW.edition,
                   NEW.created_at)
                  IS DISTINCT FROM
                  (OLD.video_id, OLD.family_id, OLD.lang, OLD.language, OLD.format, OLD.edition,
                   OLD.created_at) THEN
                RAISE EXCEPTION USING ERRCODE = '23000',
                    MESSAGE = 've.video_identity_immutable: video rows cannot change or be deleted';
            END IF;
            IF OLD.finalized_at IS NOT NULL THEN
                RAISE EXCEPTION USING ERRCODE = '23000',
                    MESSAGE = 've.video_final: the finality of a video is written once';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER video_guard
        BEFORE UPDATE OR DELETE ON video
        FOR EACH ROW EXECUTE FUNCTION ve_video_guard()
        """
    )

    # A final video takes no new package revision, approval, or handoff. The application checks
    # first and answers with a clear code; this is the guard no code path can skip.
    by_instance = _VIDEO_OF_INSTANCE.format(instance="NEW.workflow_instance_id")
    by_approval = _VIDEO_OF_INSTANCE.format(
        instance="(SELECT a.workflow_instance_id FROM approval a WHERE a.id = NEW.approval_id)"
    )
    guard = """
        CREATE FUNCTION ve_reject_final_video() RETURNS trigger LANGUAGE plpgsql AS $$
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
        """
    op.execute(guard.replace("{by_instance}", by_instance).replace("{by_approval}", by_approval))
    for table in ("video_package", "approval", "publication"):
        op.execute(
            f"""
            CREATE TRIGGER {table}_not_final_video
            BEFORE INSERT ON {table}
            FOR EACH ROW EXECUTE FUNCTION ve_reject_final_video()
            """
        )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
