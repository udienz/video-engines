"""Visual asset work: import batches, coordinator jobs and schedules (Visual Asset Studio B01/B03).

The registry (0023) says what an asset is. These four tables hold the work done to it:

- ``visual_asset_batch`` is one import request, with the ``Idempotency-Key`` the owner sent.
- ``visual_asset_batch_item`` is one candidate in that request: its state, the asset it became,
  and the stable code of any error, so a partial batch keeps its successes and retries the rest.
- ``visual_asset_job`` is one bounded unit the coordinator runs. A lease with a generation fences
  a stale runner: the row knows which attempt may still write a result.
- ``visual_asset_schedule`` is a five-field cron in Asia/Jakarta that creates jobs; a fire key
  keeps a repeated tick from doubling a run.

Revision ID: 0024
Revises: 0023
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_KINDS = "('import', 'preview', 'validate')"
JOB_STATES = (
    "('queued', 'running', 'retry_wait', 'paused', 'needs_action', 'succeeded', "
    "'failed', 'cancelled')"
)
BATCH_STATES = "('queued', 'running', 'succeeded', 'partial', 'failed', 'cancelled')"
ITEM_STATES = "('queued', 'running', 'succeeded', 'failed', 'cancelled')"


def _uuid_pk() -> sa.Column[object]:
    return sa.Column(
        "id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False
    )


def _stamps() -> list[sa.Column[object]]:
    return [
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
    ]


def upgrade() -> None:
    op.create_table(
        "visual_asset_batch",
        _uuid_pk(),
        sa.Column(
            "client_key",
            sa.Text(),
            nullable=True,
            comment="The Idempotency-Key the owner sent; a repeat of it returns this batch",
        ),
        sa.Column("status", sa.Text(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("total", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("succeeded", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        *_stamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_key"),
        sa.CheckConstraint(f"status IN {BATCH_STATES}", name="status_valid"),
    )

    op.create_table(
        "visual_asset_batch_item",
        _uuid_pk(),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column(
            "item_key",
            sa.Text(),
            nullable=False,
            comment="The caller's key, unique inside the batch",
        ),
        sa.Column("state", sa.Text(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("version_id", sa.Uuid(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column(
            "error_detail",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        *_stamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["batch_id"], ["visual_asset_batch.id"]),
        sa.ForeignKeyConstraint(["asset_id"], ["visual_asset.id"]),
        sa.ForeignKeyConstraint(["version_id"], ["visual_asset_version.id"]),
        sa.UniqueConstraint("batch_id", "item_key"),
        sa.CheckConstraint(f"state IN {ITEM_STATES}", name="state_valid"),
    )
    op.create_index(
        "ix_visual_asset_batch_item_batch_id_state",
        "visual_asset_batch_item",
        ["batch_id", "state"],
    )

    op.create_table(
        "visual_asset_job",
        _uuid_pk(),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=True),
        sa.Column("batch_item_id", sa.Uuid(), nullable=True),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("version_id", sa.Uuid(), nullable=True),
        sa.Column(
            "fingerprint",
            sa.Text(),
            nullable=True,
            comment="Deterministic identity of the work; the same fingerprint reuses a result",
        ),
        sa.Column(
            "params",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "result",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "reason",
            sa.Text(),
            nullable=True,
            comment="The stable code of the last failure or the deferral",
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("lease_owner", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("generation", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["batch_id"], ["visual_asset_batch.id"]),
        sa.ForeignKeyConstraint(["batch_item_id"], ["visual_asset_batch_item.id"]),
        sa.ForeignKeyConstraint(["asset_id"], ["visual_asset.id"]),
        sa.ForeignKeyConstraint(["version_id"], ["visual_asset_version.id"]),
        sa.CheckConstraint(f"kind IN {JOB_KINDS}", name="kind_valid"),
        sa.CheckConstraint(f"status IN {JOB_STATES}", name="status_valid"),
    )
    op.create_index(
        "ix_visual_asset_job_status_next_attempt_at",
        "visual_asset_job",
        ["status", "next_attempt_at"],
    )
    op.create_index("ix_visual_asset_job_kind", "visual_asset_job", ["kind"])
    op.create_index("ix_visual_asset_job_batch_id", "visual_asset_job", ["batch_id"])
    op.create_index("ix_visual_asset_job_version_id", "visual_asset_job", ["version_id"])
    op.create_index("ix_visual_asset_job_fingerprint", "visual_asset_job", ["fingerprint"])

    op.create_table(
        "visual_asset_schedule",
        _uuid_pk(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "cron", sa.Text(), nullable=False, comment="Five-field cron in Asia/Jakarta"
        ),
        sa.Column("kind", sa.Text(), nullable=False, comment="The job kind a fire creates"),
        sa.Column(
            "params",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "last_fire_key",
            sa.Text(),
            nullable=True,
            comment="The scheduled instant already fired, so a repeated tick never doubles a run",
        ),
        sa.Column("last_fired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_fire_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        *_stamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
        sa.CheckConstraint(f"kind IN {JOB_KINDS}", name="kind_valid"),
    )
    op.create_index(
        "ix_visual_asset_schedule_enabled_next_fire_at",
        "visual_asset_schedule",
        ["enabled", "next_fire_at"],
    )


def downgrade() -> None:
    raise NotImplementedError("migrations are forward-only")
