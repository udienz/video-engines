"""Keep the name authentik gave at sign-in with the owner session.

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
    op.add_column(
        "owner_session",
        sa.Column(
            "display_name",
            sa.Text(),
            nullable=True,
            comment="The name authentik gave at sign-in, if any",
        ),
    )
    op.create_check_constraint(
        op.f("ck_owner_session_display_name_length"),
        "owner_session",
        "display_name IS NULL OR length(display_name) BETWEEN 1 AND 64",
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
