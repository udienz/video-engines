"""Studio schedules that fire themselves: the next occurrence, a shadow flag, and the link back.

Revision ID: 0015
Revises: 0014
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "studio_schedule",
        sa.Column(
            "shadow",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="Videos made by a shadow schedule stop at script_review and are never sent",
        ),
    )
    op.add_column(
        "studio_schedule",
        sa.Column(
            "next_fire_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="The next cron occurrence",
        ),
    )
    op.add_column("studio_request", sa.Column("schedule_key", sa.Text(), nullable=True))
    op.add_column(
        "studio_request",
        sa.Column("shadow", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_foreign_key(
        op.f("fk_studio_request_schedule_key_studio_schedule"),
        "studio_request",
        "studio_schedule",
        ["schedule_key"],
        ["schedule_key"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_studio_request_schedule_key_studio_schedule"), "studio_request", type_="foreignkey"
    )
    op.drop_column("studio_request", "shadow")
    op.drop_column("studio_request", "schedule_key")
    op.drop_column("studio_schedule", "next_fire_at")
    op.drop_column("studio_schedule", "shadow")
