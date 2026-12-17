"""Record which engine spent the money, and how sure we are about the amount (decision D24).

``engine`` is null for rows written before this migration and for the image generator.
``basis`` says whether the amount was reported by the session (``actual``), derived from
measured history (``estimated``), or missing altogether (``unknown``, stored as zero so the
attempt is still visible in the ledger).

Revision ID: 0022
Revises: 0021
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("studio_cost", sa.Column("engine", sa.Text(), nullable=True))
    op.add_column(
        "studio_cost",
        sa.Column("basis", sa.Text(), server_default="actual", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_studio_cost_basis_valid"),
        "studio_cost",
        sa.text("basis IN ('actual', 'estimated', 'unknown')"),
    )
    op.create_index("ix_studio_cost_engine", "studio_cost", ["engine"])


def downgrade() -> None:
    op.drop_index("ix_studio_cost_engine", table_name="studio_cost")
    op.drop_constraint(op.f("ck_studio_cost_basis_valid"), "studio_cost", type_="check")
    op.drop_column("studio_cost", "basis")
    op.drop_column("studio_cost", "engine")
