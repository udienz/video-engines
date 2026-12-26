"""Remember the playlist a published video is added to, and how that went.

Additive: every existing upload keeps a null playlist and is left alone.

Revision ID: 0040
Revises: 0039
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "publication_attempt"
CONSTRAINT = "playlist_state_valid"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("playlist_id", sa.Text, comment="Playlist the video goes into"))
    op.add_column(
        TABLE, sa.Column("playlist_state", sa.Text, comment="NULL when no playlist is chosen")
    )
    op.add_column(
        TABLE,
        sa.Column("playlist_attempts", sa.Integer, nullable=False, server_default=sa.text("0")),
    )
    op.add_column(TABLE, sa.Column("playlist_next_at", sa.DateTime(timezone=True)))
    op.add_column(
        TABLE,
        sa.Column("playlist_error", sa.Text, comment="Stable code of the last playlist failure"),
    )
    op.create_check_constraint(
        CONSTRAINT,
        TABLE,
        "playlist_state IS NULL OR playlist_state IN ('PENDING', 'ADDED', 'FAILED')",
    )


def downgrade() -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    for column in ("error", "next_at", "attempts", "state", "id"):
        op.drop_column(TABLE, f"playlist_{column}")
