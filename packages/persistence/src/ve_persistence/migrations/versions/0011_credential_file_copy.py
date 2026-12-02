"""Track the file copy and the owner confirmation of a credential.

Revision ID: 0011
Revises: 0010
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "credential",
        sa.Column(
            "exported_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the plain value was last written to a file on the host, if it needs one",
        ),
    )
    op.add_column(
        "credential",
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the owner last confirmed a copy outside the server",
        ),
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
