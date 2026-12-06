"""Automatic private handoff: a system decision kind, its recorded policy, and a destination opt-in.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AUTO_ACTOR = "system:automatic-private"


def upgrade() -> None:
    op.add_column(
        "approval",
        sa.Column(
            "policy",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="For AUTO_APPROVED only: the conditions as evaluated, private and unscheduled",
        ),
    )
    op.drop_constraint(op.f("ck_approval_decision_valid"), "approval", type_="check")
    op.create_check_constraint(
        op.f("ck_approval_decision_valid"),
        "approval",
        "decision IN ('APPROVED', 'REJECTED', 'AUTO_APPROVED')",
    )
    # The part of the rule that does not depend on application code: an automatic approval is
    # private, unscheduled, and made by the one fixed system identity; nothing else has a policy.
    op.create_check_constraint(
        op.f("ck_approval_auto_policy"),
        "approval",
        "(decision = 'AUTO_APPROVED' AND policy IS NOT NULL "
        "AND policy ->> 'visibility' = 'private' "
        "AND policy -> 'publish_at' = 'null'::jsonb "
        f"AND decided_by = '{AUTO_ACTOR}') "
        "OR (decision <> 'AUTO_APPROVED' AND policy IS NULL AND decided_by <> "
        f"'{AUTO_ACTOR}')",
    )
    op.alter_column(
        "approval",
        "decided_by",
        existing_type=sa.Text(),
        existing_nullable=False,
        comment="OIDC sub of the person who decided; the fixed system identity for AUTO_APPROVED",
    )
    op.add_column(
        "publishing_destination",
        sa.Column(
            "auto_private",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="The owner allows an automatic private upload here, without a per-video approval",
        ),
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ve_require_approval() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            latest record;
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtextextended(
                'publication:' || NEW.artifact_id::text || ':' || NEW.destination, 0));
            SELECT id, decision INTO latest FROM approval
            WHERE artifact_id = NEW.artifact_id AND destination = NEW.destination
            ORDER BY id DESC LIMIT 1;
            IF latest.id IS DISTINCT FROM NEW.approval_id
               OR latest.decision NOT IN ('APPROVED', 'AUTO_APPROVED')
               OR latest.decision IS NULL THEN
                RAISE EXCEPTION USING ERRCODE = '23000',
                    MESSAGE = 've.publication_not_approved: the governing decision is not an approval';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
