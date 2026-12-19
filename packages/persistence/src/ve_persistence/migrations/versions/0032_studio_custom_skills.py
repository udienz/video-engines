"""Add dashboard-managed custom skills and version pinning.

Revision ID: 0032
Revises: 0031
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "studio_skill",
        sa.Column(
            "name",
            sa.Text(),
            primary_key=True,
            comment="The skill identifier in .claude/skills",
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("current_version", sa.Integer()),
        sa.Column(
            "source",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("removed_at", sa.DateTime(timezone=True)),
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
        sa.CheckConstraint("name ~ '^[a-z][a-z0-9-]{1,63}$'", name="studio_skill_name_format"),
        sa.CheckConstraint(
            "current_version IS NULL OR current_version >= 1",
            name="studio_skill_version_positive",
        ),
    )
    op.create_table(
        "studio_skill_version",
        sa.Column("skill_name", sa.Text(), sa.ForeignKey("studio_skill.name"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column(
            "digest",
            sa.Text(),
            nullable=False,
            comment="SHA-256 of the canonical package manifest",
        ),
        sa.Column(
            "skill_md_sha256",
            sa.Text(),
            nullable=False,
            comment="SHA-256 of SKILL.md",
        ),
        sa.Column(
            "manifest",
            postgresql.JSONB(),
            nullable=False,
            comment="Every file of the version: path, sha256, bytes, artifact id",
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "validation",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
            comment="status, findings, validated_at, validated_by",
        ),
        sa.Column(
            "source",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "skill_name", "version", name="uq_studio_skill_version_skill_name_version"
        ),
        sa.CheckConstraint("version >= 1", name="studio_skill_version_positive"),
        sa.CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="studio_skill_version_digest_format"),
        sa.CheckConstraint(
            "skill_md_sha256 ~ '^[0-9a-f]{64}$'",
            name="studio_skill_version_skill_md_sha256_format",
        ),
    )
    op.add_column(
        "studio_video",
        sa.Column(
            "production_skill_version",
            sa.Integer(),
            nullable=True,
            comment="The pinned custom skill version; null for a system skill or Automatic",
        ),
    )


def downgrade() -> None:
    op.drop_column("studio_video", "production_skill_version")
    op.drop_table("studio_skill_version")
    op.drop_table("studio_skill")
