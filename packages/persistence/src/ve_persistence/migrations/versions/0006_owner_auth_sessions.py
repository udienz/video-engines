"""Persist one-time owner login flows and short-lived sessions.

Revision ID: 0006
Revises: 0005
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "owner_login_flow",
        sa.Column("state_sha256", sa.Text(), nullable=False),
        sa.Column("nonce", sa.Text(), nullable=False),
        sa.Column("code_verifier", sa.Text(), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_owner_login_flow_state_sha256_format")
        ),
        sa.PrimaryKeyConstraint("state_sha256", name=op.f("pk_owner_login_flow")),
    )
    op.create_table(
        "owner_session",
        sa.Column("token_sha256", sa.Text(), nullable=False),
        sa.Column("csrf_sha256", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "token_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_owner_session_token_sha256_format")
        ),
        sa.CheckConstraint(
            "csrf_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_owner_session_csrf_sha256_format")
        ),
        sa.PrimaryKeyConstraint("token_sha256", name=op.f("pk_owner_session")),
    )
    op.create_index(op.f("ix_owner_session_expires_at"), "owner_session", ["expires_at"])
    op.create_table(
        "owner_auth_rate",
        sa.Column("bucket", sa.Text(), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.CheckConstraint("attempts > 0", name=op.f("ck_owner_auth_rate_attempts_positive")),
        sa.PrimaryKeyConstraint("bucket", "window_start", name=op.f("pk_owner_auth_rate")),
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
