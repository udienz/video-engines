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


KIND_CHECK = (
    "(producer {producers} AND kind LIKE 'editorial.%%') "
    "OR (producer = 'git_repository' AND kind LIKE 'repository.%%')"
)


def upgrade() -> None:
    for table, name, column in CHECKS:
        constraint = op.f(f"ck_{table}_{name}")
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(constraint, table, f"{column} IN {NEW}")
    kind = op.f("ck_inventory_event_kind_matches_producer")
    op.drop_constraint(kind, "inventory_event", type_="check")
    op.create_check_constraint(
        kind, "inventory_event", KIND_CHECK.format(producers="IN ('video_editorial', 'studio')")
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
