"""Named users, per-deployment membership, invitations and session method (E-AUTH).

Existing deployments keep working: sessions get ``method='oidc'`` and ``auth_at=created_at`` by
default, and the configured OIDC owner is provisioned at API startup, so no access is removed.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-19

Forward-only: there is no downgrade.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "app_user",
        sa.Column(
            "subject",
            sa.Text(),
            nullable=False,
            comment="Canonical identity: OIDC subject, or local:<login> for a password account",
        ),
        sa.Column("kind", sa.Text(), nullable=False, comment="oidc or local"),
        sa.Column(
            "issuer",
            sa.Text(),
            nullable=True,
            comment="Pinned OIDC issuer for an oidc identity; null for local",
        ),
        sa.Column(
            "login",
            sa.Text(),
            nullable=True,
            comment="Local password login name; null for an OIDC identity",
        ),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), server_default=sa.text("'viewer'"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'active'"), nullable=False),
        sa.Column(
            "password_hash",
            sa.Text(),
            nullable=True,
            comment="Argon2id hash of a local credential; null when no local password is set",
        ),
        sa.Column("password_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Expiry of a temporary test membership; null means no expiry",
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
        sa.Column("created_by", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("subject", name=op.f("pk_app_user")),
        sa.UniqueConstraint("login", name=op.f("uq_app_user_login")),
        sa.CheckConstraint("kind IN ('oidc', 'local')", name=op.f("ck_app_user_kind_valid")),
        sa.CheckConstraint(
            "status IN ('active', 'disabled', 'archived')",
            name=op.f("ck_app_user_status_valid"),
        ),
        sa.CheckConstraint(
            "role IN ('owner', 'operator', 'viewer', 'test')",
            name=op.f("ck_app_user_role_valid"),
        ),
        sa.CheckConstraint(
            "(kind = 'oidc' AND issuer IS NOT NULL AND login IS NULL) "
            "OR (kind = 'local' AND issuer IS NULL AND login IS NOT NULL)",
            name=op.f("ck_app_user_kind_fields"),
        ),
        sa.CheckConstraint(
            "role <> 'test' OR expires_at IS NOT NULL",
            name=op.f("ck_app_user_test_has_expiry"),
        ),
        comment="Named users with a role and status, per deployment (E-AUTH)",
    )
    op.create_table(
        "app_invitation",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "issuer",
            sa.Text(),
            nullable=False,
            comment="The trusted OIDC issuer of the intended user",
        ),
        sa.Column(
            "email",
            sa.Text(),
            nullable=False,
            comment="Lowercased verified email claim the invitation is bound to",
        ),
        sa.Column("role", sa.Text(), server_default=sa.text("'viewer'"), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("redeemed_subject", sa.Text(), nullable=True),
        sa.Column("redeemed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_invitation")),
        sa.CheckConstraint(
            "role IN ('owner', 'operator', 'viewer', 'test')",
            name=op.f("ck_app_invitation_role_valid"),
        ),
        comment="One-time invitations for OIDC users; redeemed through a real login (E-AUTH)",
    )
    op.create_index(
        "uq_app_invitation_pending",
        "app_invitation",
        ["issuer", "email"],
        unique=True,
        postgresql_where=sa.text("redeemed_at IS NULL"),
    )
    op.add_column(
        "owner_session",
        sa.Column(
            "method",
            sa.Text(),
            server_default=sa.text("'oidc'"),
            nullable=False,
            comment="How this session authenticated",
        ),
    )
    op.add_column(
        "owner_session",
        sa.Column(
            "auth_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="When the user last proved their identity",
        ),
    )
    op.create_check_constraint(
        op.f("ck_owner_session_method_valid"),
        "owner_session",
        "method IN ('oidc', 'password')",
    )
