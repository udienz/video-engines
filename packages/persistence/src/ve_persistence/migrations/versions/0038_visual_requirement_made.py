"""Allow the resolution of a visual need that the Video's own scenes draw.

``studio.visuals`` used to turn such a need into an optional one that was "not present yet",
although its scenes show it. It now records ``made``, and the rows the old rule demoted (their
reason starts with ``advisory:``) are corrected here. Every such row on production was checked
against its storyboard first: each of its scenes draws something of its own.

Revision ID: 0038
Revises: 0037
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT = "resolution_valid"
TABLE = "visual_requirement"
OLD = (
    "('unresolved', 'reusable', 'demand', 'satisfied', 'optional_missing', 'cancelled', "
    "'capability_gap')"
)
NEW = (
    "('unresolved', 'reusable', 'demand', 'satisfied', 'optional_missing', 'cancelled', "
    "'capability_gap', 'made')"
)


def upgrade() -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, f"resolution IN {NEW}")
    op.execute(
        f"UPDATE {TABLE} SET resolution = 'made', required = true, "  # noqa: S608
        "resolution_reason = 'its scenes have their own drawing or picture' "
        "WHERE resolution = 'optional_missing' AND resolution_reason LIKE 'advisory:%'"
    )


def downgrade() -> None:
    # Both fragments are module constants, not input; the noqa is about the literal query.
    op.execute(
        f"UPDATE {TABLE} SET resolution = 'optional_missing', demand_id = NULL "  # noqa: S608
        "WHERE resolution = 'made'"
    )
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, f"resolution IN {OLD}")
