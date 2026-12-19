"""Acquisition job kind for the bounded Wave F pipeline.

The acquisition lifecycle is the existing ``visual_asset_job`` row. This migration only widens the
``kind_valid`` check with ``acquire``; the checkpoint, budget and step log stay in ``result`` and the
audit events, so no run/step table and no new status are added.

Revision ID: 0030
Revises: 0029
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS_BEFORE = "('import', 'preview', 'validate')"
KINDS_AFTER = "('import', 'preview', 'validate', 'acquire')"


def upgrade() -> None:
    op.drop_constraint("kind_valid", "visual_asset_job", type_="check")
    op.create_check_constraint("kind_valid", "visual_asset_job", f"kind IN {KINDS_AFTER}")


def downgrade() -> None:
    # Refuse to hide acquisition rows behind a stale check; the rows must go first.
    op.execute("DELETE FROM visual_asset_job WHERE kind = 'acquire'")
    op.drop_constraint("kind_valid", "visual_asset_job", type_="check")
    op.create_check_constraint("kind_valid", "visual_asset_job", f"kind IN {KINDS_BEFORE}")
