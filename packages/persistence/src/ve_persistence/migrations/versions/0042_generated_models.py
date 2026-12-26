"""The job kind of a generated 3D model.

A recipe that becomes a model is one ``visual_asset_job`` of kind ``generate``; this migration
widens the ``kind_valid`` check. Open demands for which no catalog had a model are searched again,
so they reach generation without a new need.

Revision ID: 0042
Revises: 0041
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS_BEFORE = "('import', 'preview', 'validate', 'acquire')"
KINDS_AFTER = "('import', 'preview', 'validate', 'acquire', 'generate')"


def upgrade() -> None:
    op.drop_constraint("kind_valid", "visual_asset_job", type_="check")
    op.create_check_constraint("kind_valid", "visual_asset_job", f"kind IN {KINDS_AFTER}")
    op.execute(
        "UPDATE visual_demand SET waiting_reason = 'no_compatible_asset' WHERE state = 'open' "
        "AND waiting_reason IN ('no_catalog_model', 'catalog_search_failed')"
    )


def downgrade() -> None:
    # The generation rows must go before the narrower check returns; registered models stay.
    op.execute("DELETE FROM visual_asset_job WHERE kind = 'generate'")
    op.drop_constraint("kind_valid", "visual_asset_job", type_="check")
    op.create_check_constraint("kind_valid", "visual_asset_job", f"kind IN {KINDS_BEFORE}")
