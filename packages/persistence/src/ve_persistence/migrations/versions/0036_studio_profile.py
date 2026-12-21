"""Owner-managed editorial profiles (VE-FUTURE-020).

Additive only: a new ``studio_profile`` table and nullable provenance columns on
``studio_request`` and ``studio_schedule``. Existing rows keep working with null provenance.
The resolved settings of a profile are snapshotted into ``studio_request.overrides`` and
``studio_schedule.configuration`` when the profile is used, so no backfill is needed.

Revision ID: 0036
Revises: 0035
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "studio_profile",
        sa.Column("profile_key", sa.Text(), nullable=False),
        sa.Column(
            "title",
            sa.Text(),
            nullable=False,
            comment="The owner's name for the profile; stable ids are profile_key, never the title",
        ),
        sa.Column("preset_key", sa.Text(), nullable=False),
        sa.Column(
            "configuration",
            JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
            comment="Editorial and production settings validated against the base preset; the "
            "request override keys and schedule configuration keys share these names",
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["preset_key"],
            ["studio_preset.preset_key"],
            name=op.f("fk_studio_profile_preset_key_studio_preset"),
        ),
        sa.PrimaryKeyConstraint("profile_key", name=op.f("pk_studio_profile")),
        sa.CheckConstraint(
            "profile_key ~ '^[a-z][a-z0-9_-]{0,62}$'",
            name=op.f("ck_studio_profile_profile_key_format"),
        ),
        comment="Owner-managed editorial profiles (VE-FUTURE-020); never touched by preset sync",
    )
    op.create_index(
        op.f("ix_studio_profile_preset_key"), "studio_profile", ["preset_key"], unique=False
    )
    op.add_column(
        "studio_request",
        sa.Column(
            "profile_key",
            sa.Text(),
            nullable=True,
            comment="The profile whose settings the request was created with; effective values "
            "are snapshotted in overrides, so editing the profile never rewrites this request",
        ),
    )
    op.create_foreign_key(
        op.f("fk_studio_request_profile_key_studio_profile"),
        "studio_request",
        "studio_profile",
        ["profile_key"],
        ["profile_key"],
    )
    op.add_column(
        "studio_schedule",
        sa.Column(
            "profile_key",
            sa.Text(),
            nullable=True,
            comment="The profile the schedule was last saved from; the resolved settings live "
            "in configuration and are only refreshed by an explicit reapply",
        ),
    )
    op.create_foreign_key(
        op.f("fk_studio_schedule_profile_key_studio_profile"),
        "studio_schedule",
        "studio_profile",
        ["profile_key"],
        ["profile_key"],
    )


def downgrade() -> None:
    """Manual rollback: drop the provenance column and the table. No row data is touched."""
    op.drop_constraint(
        op.f("fk_studio_schedule_profile_key_studio_profile"), "studio_schedule", type_="foreignkey"
    )
    op.drop_column("studio_schedule", "profile_key")
    op.drop_constraint(
        op.f("fk_studio_request_profile_key_studio_profile"), "studio_request", type_="foreignkey"
    )
    op.drop_column("studio_request", "profile_key")
    op.drop_index(op.f("ix_studio_profile_preset_key"), table_name="studio_profile")
    op.drop_table("studio_profile")
