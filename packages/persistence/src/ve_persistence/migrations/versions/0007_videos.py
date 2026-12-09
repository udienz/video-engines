"""Videos: the family (one episode), the video, and the package revisions of each video.

Revision ID: 0007
Revises: 0006
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "video_family",
        sa.Column("family_id", sa.Text(), nullable=False, comment="fam_<ULID>, opaque"),
        sa.Column(
            "family_slug", sa.Text(), nullable=False, comment="First segment of every video_id"
        ),
        sa.Column("topic_id", sa.Text(), nullable=False),
        sa.Column("series_id", sa.Text(), nullable=True),
        sa.Column("episode_number", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "family_id ~ '^fam_[0-9A-HJKMNP-TV-Z]{26}$'",
            name=op.f("ck_video_family_family_id_format"),
        ),
        sa.CheckConstraint(
            "(series_id IS NULL) = (episode_number IS NULL)",
            name=op.f("ck_video_family_series_has_episode"),
        ),
        sa.PrimaryKeyConstraint("family_id", name=op.f("pk_video_family")),
        sa.UniqueConstraint("family_slug", name=op.f("uq_video_family_family_slug")),
        sa.UniqueConstraint(
            "series_id", "episode_number", name=op.f("uq_video_family_series_id_episode_number")
        ),
        comment="One episode. Immutable: UPDATE, DELETE, and TRUNCATE are rejected",
    )
    op.create_table(
        "video",
        sa.Column(
            "video_id", sa.Text(), nullable=False, comment="<family_slug>_<lang>_<format>_<edition>"
        ),
        sa.Column("family_id", sa.Text(), nullable=False),
        sa.Column(
            "lang",
            sa.Text(),
            nullable=False,
            comment="Primary subtag of language; part of video_id",
        ),
        sa.Column(
            "language", sa.Text(), nullable=False, comment="BCP 47, as the first package stated it"
        ),
        sa.Column("format", sa.Text(), nullable=False),
        sa.Column("edition", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("format IN ('short', 'long')", name=op.f("ck_video_format_valid")),
        sa.ForeignKeyConstraint(
            ["family_id"], ["video_family.family_id"], name=op.f("fk_video_family_id_video_family")
        ),
        sa.PrimaryKeyConstraint("video_id", name=op.f("pk_video")),
        sa.UniqueConstraint(
            "family_id",
            "lang",
            "format",
            "edition",
            name=op.f("uq_video_family_id_lang_format_edition"),
        ),
        comment="One language, format, and edition of an episode. Immutable like video_family",
    )
    op.create_table(
        "video_package",
        sa.Column("package_id", sa.Text(), nullable=False),
        sa.Column("package_revision", sa.Text(), nullable=False),
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column(
            "video_revision",
            sa.Integer(),
            nullable=False,
            comment="Content version; never goes down",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "video_revision >= 1", name=op.f("ck_video_package_video_revision_positive")
        ),
        sa.ForeignKeyConstraint(
            ["package_id", "package_revision"],
            ["intake_record.package_id", "intake_record.package_revision"],
            name=op.f("fk_video_package_package_id_package_revision_intake_record"),
        ),
        sa.ForeignKeyConstraint(
            ["video_id"], ["video.video_id"], name=op.f("fk_video_package_video_id_video")
        ),
        sa.PrimaryKeyConstraint("package_id", "package_revision", name=op.f("pk_video_package")),
        comment="Which video an accepted package revision belongs to. Immutable like video_family",
    )
    op.create_index(
        op.f("ix_video_package_video_id_video_revision"),
        "video_package",
        ["video_id", "video_revision"],
        unique=False,
    )

    for table in ("video_family", "video", "video_package"):
        op.execute(
            f"""
            CREATE TRIGGER {table}_immutable
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION ve_reject_change('ve.video_identity_immutable: {table} rows cannot change or be deleted')
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER {table}_no_truncate
            BEFORE TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION ve_reject_change('ve.video_identity_immutable: {table} cannot be truncated')
            """
        )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
