"""Zernio provider marker and minimal state fields for TikTok snapshot/attempt.

Revision ID: 0046
Revises: 0045
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy import text

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Add provider column to tiktok_snapshot
    op.add_column(
        "tiktok_snapshot",
        sa.Column(
            "provider",
            sa.Text(),
            nullable=False,
            server_default=text("'native'"),
            comment="Provider that produced this snapshot: 'native' or 'zernio'",
        ),
    )
    op.create_check_constraint(
        op.f("ck_tiktok_snapshot_provider_valid"),
        "tiktok_snapshot",
        "provider IN ('native', 'zernio')",
    )

    # Add provider column to tiktok_attempt
    op.add_column(
        "tiktok_attempt",
        sa.Column(
            "provider",
            sa.Text(),
            nullable=False,
            server_default=text("'native'"),
            comment="Provider that produced this attempt: 'native' or 'zernio'",
        ),
    )
    op.create_check_constraint(
        op.f("ck_tiktok_attempt_provider_valid"),
        "tiktok_attempt",
        "provider IN ('native', 'zernio')",
    )

    # Add idempotency_key to tiktok_attempt for Zernio upload dedup
    op.add_column(
        "tiktok_attempt",
        sa.Column(
            "idempotency_key",
            sa.Text(),
            nullable=True,
            comment="Owner-bound idempotency key; blocks duplicate upload attempts",
        ),
    )

    # Add status_uncertain and uncertainty_reason to tiktok_attempt for Zernio resolution tracking
    op.add_column(
        "tiktok_attempt",
        sa.Column(
            "status_uncertain",
            sa.Boolean(),
            nullable=False,
            server_default=text("false"),
            comment="Marked when outcome is uncertain and needs owner resolution",
        ),
    )
    op.add_column(
        "tiktok_attempt",
        sa.Column(
            "uncertainty_reason",
            sa.Text(),
            nullable=True,
            comment="Human-readable reason for uncertain status",
        ),
    )

    # Add publish_zernio_enabled flag to publishing_destination for per-destination control
    op.add_column(
        "publishing_destination",
        sa.Column(
            "publish_zernio_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=text("false"),
            comment="Per-destination Zernio send enable; overrides global publish.tiktok.zernio.enabled",
        ),
    )

    # Update publishing_account: add zernio_account_id for Zernio explicit binding
    op.add_column(
        "publishing_account",
        sa.Column(
            "zernio_account_id",
            sa.Text(),
            nullable=True,
            comment="Explicit Zernio account identifier; native account may be NULL",
        ),
    )


def downgrade() -> None:
    # Drop columns in reverse order
    op.drop_column("publishing_account", "zernio_account_id")
    op.drop_column("publishing_destination", "publish_zernio_enabled")
    op.drop_column("tiktok_attempt", "uncertainty_reason")
    op.drop_column("tiktok_attempt", "status_uncertain")
    op.drop_column("tiktok_attempt", "idempotency_key")
    op.drop_column("tiktok_attempt", "provider")
    op.drop_constraint(
        op.f("ck_tiktok_attempt_provider_valid"), "tiktok_attempt", type_="check"
    )
    op.drop_column("tiktok_attempt", "provider")
    op.drop_constraint(
        op.f("ck_tiktok_snapshot_provider_valid"), "tiktok_snapshot", type_="check"
    )
    op.drop_column("tiktok_snapshot", "provider")
