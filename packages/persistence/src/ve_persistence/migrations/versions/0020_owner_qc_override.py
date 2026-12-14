"""Record explicit owner overrides for failed QC.

Revision ID: 0020
Revises: 0019
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "approval",
        sa.Column(
            "qc_override",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="The owner explicitly approved despite failed QC",
        ),
    )
    op.create_check_constraint(
        op.f("ck_approval_qc_override_requires_reason"),
        "approval",
        "NOT qc_override OR (decision = 'APPROVED' AND length(btrim(coalesce(reason, ''))) > 0 "
        "AND jsonb_array_length(qc_result_ids) > 0)",
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
