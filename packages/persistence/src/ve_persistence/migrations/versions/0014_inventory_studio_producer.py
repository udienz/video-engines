"""Studio as an inventory producer, with the authority of video_editorial.

Revision ID: 0014
Revises: 0013
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "('video_editorial', 'git_repository')"
NEW = "('video_editorial', 'git_repository', 'studio')"
CHECKS = (
    ("inventory_credential", "producer_valid", "producer"),
    ("inventory_item", "created_by_valid", "created_by_producer"),
    ("inventory_event", "producer_valid", "producer"),
)


def upgrade() -> None:
    for table, name, column in CHECKS:
        constraint = op.f(f"ck_{table}_{name}")
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(constraint, table, f"{column} IN {NEW}")


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
