"""The voice the owner chose for one Studio Video.

Revision ID: 0019
Revises: 0018
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "studio_video",
        sa.Column(
            "tts_override",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="The voice profile (engine, model, voice or nfe) the owner chose for this "
            "Video; null means the global studio.tts.* settings",
        ),
    )


def downgrade() -> None:
    op.drop_column("studio_video", "tts_override")
