"""Quarantine an artifact that failed QC and could not be repaired (decisions D15 and D30).

A quarantined artifact keeps its row, its bytes and its report; it is simply no longer a
usable output. Publication already requires ``PROMOTED``, so nothing is published from it.

Revision ID: 0021
Revises: 0020
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_artifact_state_valid"), "artifact", type_="check")
    op.create_check_constraint(
        op.f("ck_artifact_state_valid"),
        "artifact",
        "state IN ('PENDING', 'VALIDATED', 'PROMOTED', 'INVALID', 'QUARANTINED')",
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
