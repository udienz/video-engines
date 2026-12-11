"""Studio scenes and the options for a scene's picture.

Revision ID: 0016
Revises: 0015
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STRATEGIES = (
    "'footage_evidence', 'footage_illustrative', 'archival_image', 'animation_scientific', "
    "'animation_explanatory', 'data_viz', 'motion_graphic', 'still_image'"
)


def upgrade() -> None:
    op.create_table(
        "studio_scene",
        sa.Column("family_id", sa.Text(), nullable=False),
        sa.Column("scene_id", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("visual_brief", sa.Text(), nullable=True),
        sa.Column("strategy", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            f"strategy IS NULL OR strategy IN ({STRATEGIES})",
            name=op.f("ck_studio_scene_strategy_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["family_id"],
            ["studio_family.family_id"],
            name=op.f("fk_studio_scene_family_id_studio_family"),
        ),
        sa.PrimaryKeyConstraint("family_id", "scene_id", name=op.f("pk_studio_scene")),
        comment="What a scene should show; the Videos of a Family share it",
    )
    op.add_column(
        "studio_asset",
        sa.Column(
            "scene_id",
            sa.Text(),
            nullable=True,
            comment="The scene this asset is the picture of, or a candidate for",
        ),
    )
    op.add_column(
        "studio_asset",
        sa.Column(
            "candidate_of",
            sa.Uuid(),
            nullable=True,
            comment="Set on an option that is not in use; the asset it could replace",
        ),
    )
    op.add_column(
        "studio_asset",
        sa.Column(
            "stale_upstream",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="The scene's visual brief changed after this asset was locked",
        ),
    )
    op.create_foreign_key(
        op.f("fk_studio_asset_candidate_of_studio_asset"),
        "studio_asset",
        "studio_asset",
        ["candidate_of"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_studio_asset_candidate_of_studio_asset"), "studio_asset", type_="foreignkey"
    )
    op.drop_column("studio_asset", "stale_upstream")
    op.drop_column("studio_asset", "candidate_of")
    op.drop_column("studio_asset", "scene_id")
    op.drop_table("studio_scene")
