"""Publication metadata changes of an accepted intake revision (#244).

Revision ID: 0018
Revises: 0017
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "intake_metadata_update",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("intake_record_id", sa.Uuid(), nullable=False),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="The metadata fields of the resubmission",
        ),
        sa.Column("content_sha256", sa.Text(), nullable=False),
        sa.Column("submitted_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["intake_record_id"],
            ["intake_record.id"],
            name=op.f("fk_intake_metadata_update_intake_record_id_intake_record"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_intake_metadata_update")),
        comment="Append-only changes to the publication metadata of an accepted package revision",
    )
    op.create_index(
        op.f("ix_intake_metadata_update_intake_record_id_id"),
        "intake_metadata_update",
        ["intake_record_id", "id"],
    )
    op.execute(
        "CREATE TRIGGER intake_metadata_update_append_only "
        "BEFORE UPDATE OR DELETE ON intake_metadata_update "
        "FOR EACH ROW EXECUTE FUNCTION ve_reject_change("
        "'ve.intake_immutable: a metadata change is recorded once and never changed')"
    )


def downgrade() -> None:
    op.drop_table("intake_metadata_update")
