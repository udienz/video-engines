"""Per-account dashboard preferences (decision K-E3, E3-02).

A locale was a browser-only idea until now: the theme stays in local storage, but the owner asked
for a language that follows the account to another browser or device. This table is the storage
the API writes and every dashboard session reads; a missing row means the deployment default, so
no existing account changes behaviour.

Revision ID: 0028
Revises: 0027
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "owner_preference",
        sa.Column(
            "subject",
            sa.Text(),
            primary_key=True,
            comment="The OIDC subject of the account, as owner_session.subject holds it",
        ),
        sa.Column(
            "locale",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'id'"),
            comment="The dashboard language this account chose; the catalogs live in the dashboard",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("locale IN ('en', 'id')", name="locale_valid"),
        comment="Per-account dashboard preferences; a missing row means the deployment default",
    )


def downgrade() -> None:
    op.drop_table("owner_preference")
