"""Allow the resolution a requirement takes when demands are off (Visual Asset Studio E00).

``studio.visuals.resolve_requirement`` records ``capability_gap`` for a required visual it cannot
satisfy while ``VE_VISUAL_ASSET_DEMANDS_ENABLED`` is off: the requirement keeps waiting, and its
reason names the capability it lacks. ``0025`` did not list that value, so the update raised a check
violation instead of recording the gap. This revision widens the constraint to the values the
resolver actually writes.

Revision ID: 0026
Revises: 0025
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT = "resolution_valid"
TABLE = "visual_requirement"
OLD = "('unresolved', 'reusable', 'demand', 'satisfied', 'optional_missing', 'cancelled')"
NEW = (
    "('unresolved', 'reusable', 'demand', 'satisfied', 'optional_missing', 'cancelled', "
    "'capability_gap')"
)


def upgrade() -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint("resolution_valid", TABLE, f"resolution IN {NEW}")


def downgrade() -> None:
    # A row still in the newer state would break the narrower constraint, so it goes back to the
    # state it had before demands were distinguished from a capability gap.
    # Both fragments are module constants, not input; the noqa is about the literal query.
    op.execute(
        f"UPDATE {TABLE} SET resolution = 'unresolved' WHERE resolution = 'capability_gap'"  # noqa: S608
    )
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint("resolution_valid", TABLE, f"resolution IN {OLD}")
