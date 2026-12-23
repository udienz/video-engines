"""Per-account list views (UX-07 with the storage part of UX-10).

Additive only: one row per account and dashboard list, holding the columns, page size, sort and
dropdown filters that account chose. A missing row means the defaults, so nothing changes for an
account that never chose.

Revision ID: 0037
Revises: 0036
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "owner_view",
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("view", sa.Text(), nullable=False),
        sa.Column("settings", JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("subject", "view", name="pk_owner_view"),
        comment="How one account wants one dashboard list; a missing row means the defaults",
    )


def downgrade() -> None:
    op.drop_table("owner_view")
