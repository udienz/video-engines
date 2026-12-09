"""The fingerprint of what a package asks the engine to render.

Revision ID: 0012
Revises: 0011
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "intake_record",
        sa.Column(
            "render_fingerprint",
            sa.Text(),
            nullable=True,
            comment="SHA-256 of the render inputs; null for a package accepted before this column. Never rewritten (the table is immutable)",
        ),
    )
    op.create_check_constraint(
        op.f("ck_intake_record_render_fingerprint_format"),
        "intake_record",
        "render_fingerprint IS NULL OR render_fingerprint ~ '^[0-9a-f]{64}$'",
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
