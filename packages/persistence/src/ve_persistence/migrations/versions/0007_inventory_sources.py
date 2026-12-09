"""Inventory sources: Git repositories the scanner reads, their credentials, and their runs.

Revision ID: 0007
Revises: 0006
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "inventory_source",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "name", sa.Text(), nullable=False, comment="Short unique label shown in the dashboard"
        ),
        sa.Column(
            "url",
            sa.Text(),
            nullable=False,
            comment="https:// or ssh git URL, without a credential",
        ),
        sa.Column("branch", sa.Text(), server_default=sa.text("'main'"), nullable=False),
        sa.Column("layout", sa.Text(), nullable=False, comment="Maps folders to artifact types"),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "interval_seconds",
            sa.Integer(),
            nullable=True,
            comment="Null means manual syncs only",
        ),
        sa.Column(
            "host_keys",
            sa.Text(),
            nullable=True,
            comment="known_hosts lines for an ssh source; not secret",
        ),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "sync_requested_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="A manual sync is waiting",
        ),
        sa.Column(
            "locked_until",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Lease so one runner takes a source",
        ),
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
            "layout IN ('video_editorial')", name=op.f("ck_inventory_source_layout_valid")
        ),
        sa.CheckConstraint(
            "interval_seconds IS NULL OR interval_seconds >= 300",
            name=op.f("ck_inventory_source_interval_minimum"),
        ),
        sa.CheckConstraint(
            "length(name) BETWEEN 1 AND 64", name=op.f("ck_inventory_source_name_length")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_source")),
        sa.UniqueConstraint("name", name=op.f("uq_inventory_source_name")),
        comment="A Git repository the inventory scanner reads, with its schedule",
    )
    op.create_table(
        "inventory_source_credential",
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column(
            "ciphertext",
            sa.LargeBinary(),
            nullable=False,
            comment="AES-GCM; never returned by an API",
        ),
        sa.Column("key_id", sa.Text(), nullable=False, comment="Which key sealed it; not secret"),
        sa.Column(
            "owner_label",
            sa.Text(),
            nullable=True,
            comment="The account the credential belongs to; not secret",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('https_token', 'ssh_key')",
            name=op.f("ck_inventory_source_credential_kind_valid"),
        ),
        sa.CheckConstraint(
            "owner_label IS NULL OR length(owner_label) <= 64",
            name=op.f("ck_inventory_source_credential_owner_label_length"),
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["inventory_source.id"],
            name=op.f("fk_inventory_source_credential_source_id_inventory_source"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("source_id", name=op.f("pk_inventory_source_credential")),
        comment="One credential per source; a public source has none",
    )
    op.create_table(
        "inventory_source_run",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column("commit", sa.Text(), nullable=True, comment="The commit that was read"),
        sa.Column(
            "found", sa.Integer(), nullable=True, comment="Artifacts found in the repository"
        ),
        sa.Column(
            "registered", sa.Integer(), nullable=True, comment="Artifacts sent to the inventory"
        ),
        sa.Column(
            "reason_code", sa.Text(), nullable=True, comment="Stable code when the run failed"
        ),
        sa.CheckConstraint(
            "trigger IN ('schedule', 'manual')", name=op.f("ck_inventory_source_run_trigger_valid")
        ),
        sa.CheckConstraint(
            "result IN ('running', 'ok', 'failed')",
            name=op.f("ck_inventory_source_run_result_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["inventory_source.id"],
            name=op.f("fk_inventory_source_run_source_id_inventory_source"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_source_run")),
        comment="One row per sync attempt; the newest rows are what the dashboard shows",
    )
    op.create_index(
        op.f("ix_inventory_source_run_source_id_started_at"),
        "inventory_source_run",
        ["source_id", "started_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("inventory_source_run")
    op.drop_table("inventory_source_credential")
    op.drop_table("inventory_source")
