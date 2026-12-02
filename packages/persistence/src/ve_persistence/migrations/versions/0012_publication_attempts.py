"""Upload attempts of a handoff, platform logins, and a rejected mark on credentials.

Revision ID: 0012
Revises: 0011
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "oauth_flow",
        sa.Column("state_sha256", sa.Text(), nullable=False),
        sa.Column("destination_id", sa.Text(), nullable=False),
        sa.Column("owner_subject", sa.Text(), nullable=False),
        sa.Column("code_verifier", sa.Text(), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_oauth_flow_state_sha256_format")
        ),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["publishing_destination.id"],
            name=op.f("fk_oauth_flow_destination_id_publishing_destination"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("state_sha256", name=op.f("pk_oauth_flow")),
        comment="A platform login the owner started from the dashboard; single use",
    )
    op.create_index(op.f("ix_oauth_flow_created_at"), "oauth_flow", ["created_at"], unique=False)
    op.create_table(
        "publication_attempt",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("publication_id", sa.UUID(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "remote_id", sa.Text(), nullable=True, comment="The platform's ID of the uploaded video"
        ),
        sa.Column("remote_url", sa.Text(), nullable=True),
        sa.Column(
            "error_code", sa.Text(), nullable=True, comment="Stable code of the last failure"
        ),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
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
            "(state = 'PUBLISHED') = (remote_id IS NOT NULL)",
            name=op.f("ck_publication_attempt_remote_id_iff_published"),
        ),
        sa.CheckConstraint(
            "state IN ('UPLOADING', 'RETRY_WAIT', 'PUBLISHED', 'FAILED')",
            name=op.f("ck_publication_attempt_state_valid"),
        ),
        sa.CheckConstraint("attempts >= 1", name=op.f("ck_publication_attempt_attempts_positive")),
        sa.ForeignKeyConstraint(
            ["publication_id"],
            ["publication.id"],
            name=op.f("fk_publication_attempt_publication_id_publication"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_publication_attempt")),
        sa.UniqueConstraint("publication_id", name=op.f("uq_publication_attempt_publication_id")),
        comment="How far the upload of one handoff got. One row per handoff; the handoff is immutable",
    )
    op.add_column(
        "credential",
        sa.Column(
            "rejected_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the platform last refused this credential; a newer value clears it",
        ),
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
