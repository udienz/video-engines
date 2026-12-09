"""Old package and deliverable IDs that name a video.

Revision ID: 0009
Revises: 0008
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "video_alias",
        sa.Column("alias_kind", sa.Text(), nullable=False),
        sa.Column(
            "alias_id",
            sa.Text(),
            nullable=False,
            comment="An ID editorial used before video_id existed",
        ),
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "alias_kind IN ('package_id', 'deliverable_id')",
            name=op.f("ck_video_alias_alias_kind_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["video_id"], ["video.video_id"], name=op.f("fk_video_alias_video_id_video")
        ),
        sa.PrimaryKeyConstraint("alias_kind", "alias_id", name=op.f("pk_video_alias")),
        comment="Old package and deliverable IDs that name a video. Immutable like video_family",
    )
    op.create_index(op.f("ix_video_alias_video_id"), "video_alias", ["video_id"], unique=False)

    op.execute(
        """
        CREATE TRIGGER video_alias_immutable
        BEFORE UPDATE OR DELETE ON video_alias
        FOR EACH ROW EXECUTE FUNCTION ve_reject_change('ve.video_identity_immutable: video_alias rows cannot change or be deleted')
        """
    )
    op.execute(
        """
        CREATE TRIGGER video_alias_no_truncate
        BEFORE TRUNCATE ON video_alias
        FOR EACH STATEMENT EXECUTE FUNCTION ve_reject_change('ve.video_identity_immutable: video_alias cannot be truncated')
        """
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
