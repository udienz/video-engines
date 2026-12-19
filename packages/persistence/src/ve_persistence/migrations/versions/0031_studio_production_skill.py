"""Persist the production skill a Video and a schedule chose.

The selection is made once (Studio Create or a schedule) and has to survive revision, packaging
and retry, so it lives on the Video next to the style. The digest pins the exact SKILL.md that
was verified when the Video was accepted. A null skill means Automatic (the existing video-write
and video-rewrite workflow).

Revision ID: 0031
Revises: 0030
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "studio_video",
        sa.Column(
            "production_skill",
            sa.Text(),
            nullable=True,
            comment="The production skill the Video was created with; null means Automatic "
            "(video-write)",
        ),
    )
    op.add_column(
        "studio_video",
        sa.Column(
            "production_skill_digest",
            sa.Text(),
            nullable=True,
            comment="SHA-256 of the selected production skill's SKILL.md at creation, pinned "
            "by runner/provenance.json",
        ),
    )
    op.add_column(
        "studio_schedule",
        sa.Column(
            "production_skill",
            sa.Text(),
            nullable=True,
            comment="The production skill a fired schedule requests; null means Automatic",
        ),
    )


def downgrade() -> None:
    op.drop_column("studio_schedule", "production_skill")
    op.drop_column("studio_video", "production_skill_digest")
    op.drop_column("studio_video", "production_skill")
