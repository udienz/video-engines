"""Publishing destinations, encrypted credentials, and dashboard-managed settings.

Revision ID: 0010
Revises: 0009
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "app_setting",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "key ~ '^[a-z][a-z0-9_.]{0,62}$'", name=op.f("ck_app_setting_key_format")
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_app_setting")),
        comment="Non-secret settings edited in the dashboard; the database wins over the environment",
    )
    op.create_table(
        "credential",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "ciphertext",
            sa.LargeBinary(),
            nullable=False,
            comment="AES-GCM; never returned by an API",
        ),
        sa.Column("key_id", sa.Text(), nullable=False, comment="Which encryption key sealed it"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "name ~ '^[a-z][a-z0-9_.:-]{0,126}$'", name=op.f("ck_credential_name_format")
        ),
        sa.CheckConstraint(
            "length(ciphertext) BETWEEN 29 AND 16384", name=op.f("ck_credential_ciphertext_size")
        ),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_credential")),
        comment="Encrypted service credentials, entered in the dashboard",
    )
    op.create_table(
        "publishing_destination",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=False),
        sa.Column("brand_id", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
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
            "brand_id ~ '^[a-z][a-z0-9_-]{0,62}$'",
            name=op.f("ck_publishing_destination_brand_id_format"),
        ),
        sa.CheckConstraint(
            "id ~ '^[a-z][a-z0-9_-]{0,62}$'", name=op.f("ck_publishing_destination_id_format")
        ),
        sa.CheckConstraint(
            "platform IN ('youtube', 'instagram', 'tiktok')",
            name=op.f("ck_publishing_destination_platform_valid"),
        ),
        sa.CheckConstraint(
            "length(label) BETWEEN 1 AND 80", name=op.f("ck_publishing_destination_label_length")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_publishing_destination")),
        sa.UniqueConstraint(
            "platform", "brand_id", name=op.f("uq_publishing_destination_platform_brand_id")
        ),
        comment="Where a deliverable can be published. One per platform and brand",
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
