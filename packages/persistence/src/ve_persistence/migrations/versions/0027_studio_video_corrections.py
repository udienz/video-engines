"""Let the owner correct a Video's visual style and publishing targets (RCV-01).

A Video held for ``studio.animation_2d_disabled`` or rejected for
``intake.contract_invalid (package.target_platforms.0)`` had no way out but a new Video: the style
came from the first request's overrides and the targets from the runner's report. These two
optional columns hold the owner's correction, so the same Video continues with the artifacts it
already has. Null keeps the value the Video derived before, which leaves every existing row
unchanged.

Revision ID: 0027
Revises: 0026
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "studio_video",
        sa.Column(
            "visual_style",
            sa.Text(),
            nullable=True,
            comment="The visual style the owner corrected for this Video; null means the style "
            "its first request asked for. Values are validated by the API "
            "(studio.preflight.STYLES)",
        ),
    )
    op.add_column(
        "studio_video",
        sa.Column(
            "target_platforms",
            postgresql.JSONB(),
            nullable=True,
            comment="The publishing platforms the owner corrected for this Video; null means the "
            "targets the package report carries",
        ),
    )


def downgrade() -> None:
    op.drop_column("studio_video", "target_platforms")
    op.drop_column("studio_video", "visual_style")
