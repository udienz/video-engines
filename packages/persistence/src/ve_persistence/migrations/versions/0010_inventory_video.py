"""Inventory by Video: the video an artifact belongs to, and titles for Topic, Series, Family.

Revision ID: 0010
Revises: 0009
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "inventory_item",
        sa.Column(
            "video_id",
            sa.Text(),
            nullable=True,
            comment="The Video this artifact belongs to; set once when known. Not a foreign key: a producer may know the Video before intake does",
        ),
    )
    op.create_index(op.f("ix_inventory_item_video_id"), "inventory_item", ["video_id"])
    op.create_table(
        "inventory_label",
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("label_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False, comment="Written by video_editorial only"),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="observed_at of the request that set the title; an older value is ignored",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('topic', 'series', 'family')", name=op.f("ck_inventory_label_kind_valid")
        ),
        sa.PrimaryKeyConstraint("kind", "label_id", name=op.f("pk_inventory_label")),
        comment="A readable title for a Topic, Series, or Family id; the id stays the key",
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
