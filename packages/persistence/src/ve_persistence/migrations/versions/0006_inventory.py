"""Inventory: producer credentials, the item register, and its append-only event log.

Revision ID: 0006
Revises: 0005
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "inventory_credential",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "producer", sa.Text(), nullable=False, comment="The one producer this token speaks for"
        ),
        sa.Column(
            "token_sha256",
            sa.Text(),
            nullable=False,
            comment="SHA-256 of the token; never the token",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "producer IN ('video_editorial', 'git_repository')",
            name=op.f("ck_inventory_credential_producer_valid"),
        ),
        sa.CheckConstraint(
            "token_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_inventory_credential_token_sha256_format"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_credential")),
        sa.UniqueConstraint("token_sha256", name=op.f("uq_inventory_credential_token_sha256")),
        comment="Separate from submitter_credential: an intake token is not an inventory token",
    )
    op.create_index(
        op.f("ix_inventory_credential_producer"), "inventory_credential", ["producer"], unique=False
    )
    op.create_table(
        "inventory_item",
        sa.Column("package_id", sa.Text(), nullable=False),
        sa.Column("package_revision", sa.Text(), nullable=False, comment="Compared as exact text"),
        sa.Column(
            "artifact_type",
            sa.Text(),
            nullable=False,
            comment="Pipeline stage; set once, never changed",
        ),
        sa.Column(
            "topic_id",
            sa.Text(),
            nullable=True,
            comment="The Topic this artifact belongs to; set once when known",
        ),
        sa.Column("title", sa.Text(), nullable=True, comment="Written by video_editorial only"),
        sa.Column(
            "title_observed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="observed_at of the request that set the title; an older value is ignored",
        ),
        sa.Column(
            "editorial_status",
            sa.Text(),
            nullable=True,
            comment="Null until video_editorial reports one",
        ),
        sa.Column(
            "editorial_status_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="occurred_at of the event that set the status",
        ),
        sa.Column(
            "editorial_status_event_id",
            sa.Text(),
            nullable=True,
            comment="event_id of that event; breaks ties",
        ),
        sa.Column("editorial_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "repository",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="url, path, branch, commit; written by git_repository",
        ),
        sa.Column("repository_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "repository_observed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="observed_at of the request that set the repository; an older value is ignored",
        ),
        sa.Column("created_by_producer", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "created_by_producer IN ('video_editorial', 'git_repository')",
            name=op.f("ck_inventory_item_created_by_valid"),
        ),
        sa.CheckConstraint(
            "artifact_type IN ('topic', 'research', 'concept', 'treatment', 'deliverable', 'handoff')",
            name=op.f("ck_inventory_item_artifact_type_valid"),
        ),
        sa.CheckConstraint(
            "editorial_status IS NULL OR editorial_status IN ('draft', 'in_research', 'in_review', 'revision_required', 'approved', 'approved_for_handoff', 'on_hold', 'rejected', 'superseded')",
            name=op.f("ck_inventory_item_editorial_status_valid"),
        ),
        sa.PrimaryKeyConstraint("package_id", "package_revision", name=op.f("pk_inventory_item")),
        comment="One row per (package_id, package_revision); each field has one authoritative producer",
    )
    op.create_table(
        "inventory_event",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("package_id", sa.Text(), nullable=False),
        sa.Column("package_revision", sa.Text(), nullable=False),
        sa.Column("producer", sa.Text(), nullable=False),
        sa.Column(
            "event_id",
            sa.Text(),
            nullable=False,
            comment="Chosen by the producer; stable on replay",
        ),
        sa.Column("kind", sa.Text(), nullable=False, comment="editorial.* or repository.*"),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "from_status", sa.Text(), nullable=True, comment="Item status when the event arrived"
        ),
        sa.Column("to_status", sa.Text(), nullable=True),
        sa.Column(
            "late",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="Older than the status already held; stored, but the item is unchanged",
        ),
        sa.Column("payload_sha256", sa.Text(), nullable=False),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(from_status IS NULL OR from_status IN ('draft', 'in_research', 'in_review', 'revision_required', 'approved', 'approved_for_handoff', 'on_hold', 'rejected', 'superseded')) AND (to_status IS NULL OR to_status IN ('draft', 'in_research', 'in_review', 'revision_required', 'approved', 'approved_for_handoff', 'on_hold', 'rejected', 'superseded'))",
            name=op.f("ck_inventory_event_status_valid"),
        ),
        sa.CheckConstraint(
            "(producer = 'video_editorial' AND kind LIKE 'editorial.%%') OR (producer = 'git_repository' AND kind LIKE 'repository.%%')",
            name=op.f("ck_inventory_event_kind_matches_producer"),
        ),
        sa.CheckConstraint(
            "payload_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_inventory_event_payload_sha256_format"),
        ),
        sa.CheckConstraint(
            "producer IN ('video_editorial', 'git_repository')",
            name=op.f("ck_inventory_event_producer_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["package_id", "package_revision"],
            ["inventory_item.package_id", "inventory_item.package_revision"],
            name=op.f("fk_inventory_event_package_id_package_revision_inventory_item"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_event")),
        sa.UniqueConstraint(
            "producer", "event_id", name=op.f("uq_inventory_event_producer_event_id")
        ),
        comment="Append-only: UPDATE, DELETE, and TRUNCATE are rejected",
    )
    op.create_index(
        op.f("ix_inventory_event_package_id_package_revision_occurred_at"),
        "inventory_event",
        ["package_id", "package_revision", "occurred_at"],
        unique=False,
    )

    op.execute(
        """
        CREATE TRIGGER inventory_event_immutable
        BEFORE UPDATE OR DELETE ON inventory_event
        FOR EACH ROW EXECUTE FUNCTION ve_reject_change('ve.inventory_event_immutable: inventory events cannot change or be deleted')
        """
    )
    op.execute(
        """
        CREATE TRIGGER inventory_event_no_truncate
        BEFORE TRUNCATE ON inventory_event
        FOR EACH STATEMENT EXECUTE FUNCTION ve_reject_change('ve.inventory_event_immutable: inventory events cannot be truncated')
        """
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
