"""Preserve existing Studio schedules while adding editorial configuration and archive state."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "studio_schedule",
        sa.Column("configuration", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.add_column("studio_schedule", sa.Column("archived_at", sa.DateTime(timezone=True)))
