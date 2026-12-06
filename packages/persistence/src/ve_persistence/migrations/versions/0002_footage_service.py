"""Footage service: requests, stored candidates, and the 24-hour search cache.

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "footage_request",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("submitter_credential_id", sa.UUID(), nullable=False),
        sa.Column("package_id", sa.Text(), nullable=False),
        sa.Column("package_revision", sa.Text(), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column(
            "content_sha256",
            sa.Text(),
            nullable=False,
            comment="Canonical hash of the request body; the same body is the same request",
        ),
        sa.Column(
            "request",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="footage-request document as received",
        ),
        sa.Column("state", sa.Text(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column(
            "items",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
            comment="Per item: id, state, and for a failure its code and message",
        ),
        sa.Column(
            "claimed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the loop took the request",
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
            "state IN ('pending', 'running', 'done', 'partial', 'failed')",
            name=op.f("ck_footage_request_state_valid"),
        ),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_footage_request_content_sha256_format"),
        ),
        sa.CheckConstraint("round BETWEEN 0 AND 2", name=op.f("ck_footage_request_round_range")),
        sa.ForeignKeyConstraint(
            ["submitter_credential_id"],
            ["submitter_credential.id"],
            name=op.f("fk_footage_request_submitter_credential_id_submitter_credential"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_footage_request")),
        sa.UniqueConstraint(
            "submitter_credential_id",
            "content_sha256",
            name=op.f("uq_footage_request_submitter_credential_id_content_sha256"),
        ),
        comment="Footage requests from editorial: which stock pictures a package revision needs",
    )
    op.create_index(
        "ix_footage_request_open",
        "footage_request",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("state IN ('pending', 'running')"),
    )
    op.create_table(
        "footage_candidate",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("request_id", sa.UUID(), nullable=False),
        sa.Column("item_id", sa.Text(), nullable=False),
        sa.Column(
            "rank", sa.Integer(), nullable=False, comment="1 is the best candidate of the item"
        ),
        sa.Column("artifact_id", sa.UUID(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column(
            "source_url",
            sa.Text(),
            nullable=False,
            comment="Page at the provider; never carries a key",
        ),
        sa.Column("author", sa.Text(), nullable=False),
        sa.Column("license", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.Text(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("rank BETWEEN 1 AND 3", name=op.f("ck_footage_candidate_rank_range")),
        sa.CheckConstraint(
            "provider IN ('pexels', 'pixabay')", name=op.f("ck_footage_candidate_provider_valid")
        ),
        sa.CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_footage_candidate_sha256_format")
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["artifact.id"], name=op.f("fk_footage_candidate_artifact_id_artifact")
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["footage_request.id"],
            name=op.f("fk_footage_candidate_request_id_footage_request"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_footage_candidate")),
        sa.UniqueConstraint(
            "request_id",
            "item_id",
            "rank",
            name=op.f("uq_footage_candidate_request_id_item_id_rank"),
        ),
        comment="Stored candidates of a footage request, with their provenance",
    )
    op.create_index("ix_footage_candidate_sha256", "footage_candidate", ["sha256"], unique=False)
    op.create_table(
        "footage_cache",
        sa.Column(
            "cache_key", sa.Text(), nullable=False, comment="Provider and search; never a key"
        ),
        sa.Column(
            "response",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="The provider's search answer",
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("cache_key", name=op.f("pk_footage_cache")),
        comment="Provider search answers kept for 24 hours, as the Pixabay terms require",
    )
    op.create_index("ix_footage_cache_expires_at", "footage_cache", ["expires_at"], unique=False)


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
