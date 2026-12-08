"""Footage worker: saved search hits, a claim generation, and two request states.

Revision ID: 0005
Revises: 0004
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATES = "'pending', 'running', 'searched', 'downloading', 'done', 'partial', 'failed'"


def upgrade() -> None:
    op.add_column(
        "footage_request",
        sa.Column(
            "hits",
            postgresql.JSONB(),
            nullable=True,
            comment="Per item: the ranked search hits a footage worker downloads; null until searched",
        ),
    )
    op.add_column(
        "footage_request",
        sa.Column(
            "generation",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
            comment="Counts the claims by a footage worker; a call with another value is stale",
        ),
    )
    op.alter_column(
        "footage_request",
        "claimed_at",
        existing_type=sa.DateTime(timezone=True),
        comment="When the loop or a footage worker took the request; the lease clock",
    )
    op.drop_constraint(op.f("ck_footage_request_state_valid"), "footage_request", type_="check")
    op.create_check_constraint(
        op.f("ck_footage_request_state_valid"), "footage_request", f"state IN ({STATES})"
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
