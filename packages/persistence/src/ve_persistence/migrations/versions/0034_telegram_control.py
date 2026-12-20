"""Telegram interactive control: linked identities, link codes and one-time action tokens.

Revision ID: 0034
Revises: 0033
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "telegram_identity",
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "subject",
            sa.Text(),
            nullable=False,
            comment="The application user this Telegram account acts for",
        ),
        sa.Column(
            "linked_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["subject"],
            ["app_user.subject"],
            name=op.f("fk_telegram_identity_subject_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("telegram_user_id", name=op.f("pk_telegram_identity")),
        comment="Authorized Telegram identities linked from the dashboard (APO-02)",
    )
    op.create_table(
        "telegram_link_code",
        sa.Column("code_sha256", sa.Text(), nullable=False),
        sa.Column(
            "subject",
            sa.Text(),
            nullable=False,
            comment="The user who created the code in the dashboard",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["subject"],
            ["app_user.subject"],
            name=op.f("fk_telegram_link_code_subject_app_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("code_sha256", name=op.f("pk_telegram_link_code")),
        sa.CheckConstraint(
            "code_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_telegram_link_code_code_sha256_format"),
        ),
        comment="One-time code the user sends to the bot as /link CODE; single use and short lived",
    )
    op.create_index(
        op.f("ix_telegram_link_code_subject"), "telegram_link_code", ["subject"], unique=False
    )
    op.create_table(
        "telegram_action",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("notification_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Text(), nullable=False),
        sa.Column(
            "generation",
            sa.BigInteger(),
            nullable=False,
            comment="Fencing value of the target when the button was created",
        ),
        sa.Column(
            "environment", sa.Text(), nullable=False, comment="Deployment environment of the action"
        ),
        sa.Column("token_sha256", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "used_by",
            sa.Text(),
            nullable=True,
            comment="Subject of the linked user who used the action",
        ),
        sa.Column("result_code", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["notification_id"],
            ["notification.id"],
            name=op.f("fk_telegram_action_notification_id_notification"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telegram_action")),
        sa.UniqueConstraint(
            "notification_id", "action", name=op.f("uq_telegram_action_notification_id_action")
        ),
        sa.CheckConstraint(
            "action IN ('studio.task.retry', 'task.retry')",
            name=op.f("ck_telegram_action_action_valid"),
        ),
        sa.CheckConstraint(
            "entity_type IN ('studio_task', 'task')",
            name=op.f("ck_telegram_action_entity_type_valid"),
        ),
        sa.CheckConstraint(
            "generation >= 0", name=op.f("ck_telegram_action_generation_non_negative")
        ),
        sa.CheckConstraint(
            "token_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_telegram_action_token_sha256_format"),
        ),
        sa.CheckConstraint(
            "environment <> ''", name=op.f("ck_telegram_action_environment_not_empty")
        ),
        sa.CheckConstraint(
            "(used_at IS NULL) = (used_by IS NULL)", name=op.f("ck_telegram_action_used_pair_valid")
        ),
        comment="One-time scoped Telegram decision token (APO-02)",
    )
    op.create_index(
        op.f("ix_telegram_action_notification_id"),
        "telegram_action",
        ["notification_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_telegram_action_notification_id"), table_name="telegram_action")
    op.drop_table("telegram_action")
    op.drop_index(op.f("ix_telegram_link_code_subject"), table_name="telegram_link_code")
    op.drop_table("telegram_link_code")
    op.drop_table("telegram_identity")
