"""Metadata changes the owner makes to a video that is already published.

Revision ID: 0011
Revises: 0010
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "publication_metadata_update",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("publication_id", sa.UUID(), nullable=False),
        sa.Column(
            "idempotency_key",
            sa.Text(),
            nullable=False,
            comment="Chosen by the caller; the same key with the same changes is a replay",
        ),
        sa.Column("requested_by", sa.Text(), nullable=False, comment="The owner's subject"),
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "changes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="Only the fields the owner asked to change",
        ),
        sa.Column(
            "before",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="The agreed fields as the platform showed them before the change",
        ),
        sa.Column(
            "after",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="The same fields as the platform returned them after the change",
        ),
        sa.Column("state", sa.Text(), server_default="PENDING", nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('PENDING', 'APPLIED', 'FAILED')",
            name=op.f("ck_publication_metadata_update_state_valid"),
        ),
        sa.CheckConstraint(
            "(state = 'APPLIED') = (after IS NOT NULL)",
            name=op.f("ck_publication_metadata_update_applied_has_after"),
        ),
        sa.CheckConstraint(
            "(state = 'FAILED') = (error_code IS NOT NULL)",
            name=op.f("ck_publication_metadata_update_failed_has_error"),
        ),
        sa.ForeignKeyConstraint(
            ["publication_id"],
            ["publication.id"],
            name=op.f("fk_publication_metadata_update_publication_id_publication"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_publication_metadata_update")),
        sa.UniqueConstraint(
            "publication_id",
            "idempotency_key",
            name=op.f("uq_publication_metadata_update_publication_id_idempotency_key"),
        ),
        comment="A pending row becomes applied or failed once; after that it never changes",
    )
    op.create_index(
        op.f("ix_publication_metadata_update_publication_id_requested_at"),
        "publication_metadata_update",
        ["publication_id", "requested_at"],
    )
    op.execute(
        """
        CREATE FUNCTION ve_metadata_update_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' OR OLD.state <> 'PENDING'
               OR (NEW.publication_id, NEW.idempotency_key, NEW.requested_by, NEW.requested_at,
                   NEW.changes) IS DISTINCT FROM
                  (OLD.publication_id, OLD.idempotency_key, OLD.requested_by, OLD.requested_at,
                   OLD.changes) THEN
                RAISE EXCEPTION USING ERRCODE = '23000',
                    MESSAGE = 've.metadata_update_immutable: a metadata update changes once, from pending, and is never deleted';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER publication_metadata_update_guard
        BEFORE UPDATE OR DELETE ON publication_metadata_update
        FOR EACH ROW EXECUTE FUNCTION ve_metadata_update_guard()
        """
    )
    op.execute(
        """
        CREATE TRIGGER publication_metadata_update_no_truncate
        BEFORE TRUNCATE ON publication_metadata_update
        FOR EACH STATEMENT EXECUTE FUNCTION ve_reject_change('ve.metadata_update_immutable: publication_metadata_update cannot be truncated')
        """
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
