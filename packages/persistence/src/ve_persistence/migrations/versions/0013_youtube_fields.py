"""Destination defaults, the owner's plan for a handoff, and the thumbnail step.

Revision ID: 0013
Revises: 0012
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "publication_plan",
        sa.Column("publication_id", sa.UUID(), nullable=False),
        sa.Column(
            "overrides",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
            comment="What the owner edited at handoff; wins over the handoff and the defaults",
        ),
        sa.Column(
            "publish_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the platform should publish",
        ),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "jsonb_typeof(overrides) = 'object'", name=op.f("ck_publication_plan_overrides_object")
        ),
        sa.ForeignKeyConstraint(
            ["publication_id"],
            ["publication.id"],
            name=op.f("fk_publication_plan_publication_id_publication"),
        ),
        sa.PrimaryKeyConstraint("publication_id", name=op.f("pk_publication_plan")),
        comment="How the owner wants one handoff published. Written with the handoff",
    )
    op.add_column(
        "publication_attempt",
        sa.Column(
            "thumbnail_state",
            sa.Text(),
            nullable=True,
            comment="NULL when the handoff has no thumbnail",
        ),
    )
    op.add_column(
        "publication_attempt",
        sa.Column("thumbnail_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "publication_attempt",
        sa.Column("thumbnail_next_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "publication_attempt",
        sa.Column(
            "thumbnail_error",
            sa.Text(),
            nullable=True,
            comment="Stable code of the last thumbnail failure",
        ),
    )
    op.add_column(
        "publishing_destination",
        sa.Column(
            "defaults",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
            comment="Values for fields the handoff leaves empty (license, embeddable, and so on)",
        ),
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
