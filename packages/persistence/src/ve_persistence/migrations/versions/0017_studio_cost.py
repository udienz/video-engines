"""Studio cost ledger.

Revision ID: 0017
Revises: 0016
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "studio_cost",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("video_id", sa.Text(), nullable=True),
        sa.Column("preset_key", sa.Text(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("usd", sa.Numeric(12, 6), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("usd >= 0", name=op.f("ck_studio_cost_usd_non_negative")),
        sa.CheckConstraint(
            "source IN ('session', 'image')", name=op.f("ck_studio_cost_source_valid")
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["studio_task_attempt.attempt_id"],
            name=op.f("fk_studio_cost_attempt_id_studio_task_attempt"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["studio_task.task_id"], name=op.f("fk_studio_cost_task_id_studio_task")
        ),
        sa.ForeignKeyConstraint(
            ["video_id"],
            ["studio_video.video_id"],
            name=op.f("fk_studio_cost_video_id_studio_video"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_cost")),
        sa.UniqueConstraint("attempt_id", "source", name=op.f("uq_studio_cost_attempt_id_source")),
        comment="What a finished attempt cost, as the session or the image generator reported it",
    )
    op.create_index("ix_studio_cost_created_at", "studio_cost", ["created_at"])
    op.create_index("ix_studio_cost_video_id", "studio_cost", ["video_id"])
    op.execute(
        "CREATE TRIGGER studio_cost_append_only BEFORE UPDATE OR DELETE ON studio_cost "
        "FOR EACH ROW EXECUTE FUNCTION ve_reject_change("
        "'ve.studio_cost_append_only: a cost is recorded once and never changed')"
    )


def downgrade() -> None:
    op.drop_table("studio_cost")
