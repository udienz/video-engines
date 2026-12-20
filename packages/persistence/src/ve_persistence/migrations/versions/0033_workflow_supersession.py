"""Record which production a later accepted package revision superseded.

Revision ID: 0033
Revises: 0032
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workflow_instance",
        sa.Column(
            "superseded_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Set when a later accepted package revision of the same Video won",
        ),
    )
    op.add_column(
        "workflow_instance",
        sa.Column(
            "superseded_by_instance_id",
            sa.UUID(as_uuid=True),
            nullable=True,
            comment="The active production of that later revision",
        ),
    )
    op.create_foreign_key(
        op.f("fk_workflow_instance_superseded_by_instance_id_workflow_instance"),
        "workflow_instance",
        "workflow_instance",
        ["superseded_by_instance_id"],
        ["id"],
    )
    op.create_check_constraint(
        op.f("ck_workflow_instance_superseded_pair_valid"),
        "workflow_instance",
        "(superseded_at IS NULL) = (superseded_by_instance_id IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_workflow_instance_superseded_pair_valid"), "workflow_instance", type_="check"
    )
    op.drop_constraint(
        op.f("fk_workflow_instance_superseded_by_instance_id_workflow_instance"),
        "workflow_instance",
        type_="foreignkey",
    )
    op.drop_column("workflow_instance", "superseded_by_instance_id")
    op.drop_column("workflow_instance", "superseded_at")
