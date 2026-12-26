"""The search record of a demand.

``visual_demand.search`` keeps what the automatic search learned (the names of the object, the
catalog entries it already tried and why it stopped). Open demands the earlier search gave up on, or
left for a person to review, are searched again.

Revision ID: 0041
Revises: 0040
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "visual_demand",
        sa.Column(
            "search",
            JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
            comment="What the automatic search learned: names, tried catalog entries, why it stopped",
        ),
    )
    op.execute(
        "UPDATE visual_demand SET waiting_reason = 'no_compatible_asset' WHERE state = 'open' "
        "AND waiting_reason IN ('no_catalog_model', 'catalog_search_failed', "
        "'candidate_waits_for_review')"
    )


def downgrade() -> None:
    op.drop_column("visual_demand", "search")
