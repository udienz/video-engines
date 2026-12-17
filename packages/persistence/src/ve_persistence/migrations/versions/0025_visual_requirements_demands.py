"""Visual requirements, asset demands and the versions a package froze (Visual Asset Studio C01-C03).

``visual_requirement`` is what one Video revision must show; it comes from the session's sidecar
(or, for older sessions, from the scene assets they already declare) and never acts as an
allowlist. ``visual_demand`` is the persistent request the owner fulfils, one per compatibility
fingerprint among the open and paused ones, and ``visual_demand_candidate`` is an asset the owner
attached for review. ``visual_binding`` freezes the exact asset version a package used.

Revision ID: 0025
Revises: 0024
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RESOLUTIONS = "('unresolved', 'reusable', 'demand', 'satisfied', 'optional_missing', 'cancelled')"
DEMAND_STATES = "('open', 'satisfied', 'paused', 'cancelled')"
CANDIDATE_STATES = "('proposed', 'approved', 'rejected', 'quarantined')"
PROJECTIONS = "('flat', 'layered', 'perspective', 'any')"
FACTUALITY = "('expressive', 'documentary', 'illustrative', 'any')"


def _uuid_pk() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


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
        "visual_demand",
        _uuid_pk(),
        sa.Column(
            "fingerprint",
            sa.Text(),
            nullable=False,
            comment="Compatibility fingerprint: one open demand per distinct need",
        ),
        sa.Column("concept", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("projection", sa.Text(), nullable=False, server_default=sa.text("'any'")),
        sa.Column("style", sa.Text(), nullable=True),
        sa.Column(
            "features",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column(
            "actions",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("factuality", sa.Text(), nullable=False, server_default=sa.text("'any'")),
        sa.Column(
            "preferred_formats",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("state", sa.Text(), nullable=False, server_default=sa.text("'open'")),
        sa.Column("priority", sa.Integer(), nullable=False, server_default=sa.text("50")),
        sa.Column("waiting_reason", sa.Text(), nullable=True),
        sa.Column("satisfied_asset_id", sa.Uuid(), nullable=True),
        sa.Column("satisfied_version_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
        sa.ForeignKeyConstraint(["satisfied_asset_id"], ["visual_asset.id"]),
        sa.ForeignKeyConstraint(["satisfied_version_id"], ["visual_asset_version.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(f"state IN {DEMAND_STATES}", name="state_valid"),
        sa.CheckConstraint("priority >= 0 AND priority <= 100", name="priority_range"),
    )
    op.create_table(
        "visual_requirement",
        _uuid_pk(),
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("video_revision", sa.Integer(), nullable=False),
        sa.Column(
            "requirement_key",
            sa.Text(),
            nullable=False,
            comment="Stable inside one Video revision",
        ),
        sa.Column("concept", sa.Text(), nullable=False),
        sa.Column(
            "category", sa.Text(), nullable=False, comment="character, prop, place, diagram, ..."
        ),
        sa.Column(
            "scene_ids",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column(
            "shot_ids",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("projection", sa.Text(), nullable=False, server_default=sa.text("'any'")),
        sa.Column("style", sa.Text(), nullable=True),
        sa.Column(
            "features",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column(
            "actions",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("factuality", sa.Text(), nullable=False, server_default=sa.text("'any'")),
        sa.Column(
            "preferred_formats",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("continuity_key", sa.Text(), nullable=True),
        sa.Column(
            "source",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'sidecar'"),
            comment="sidecar (the session wrote it) or scenes (derived from the declared assets)",
        ),
        sa.Column("resolution", sa.Text(), nullable=False, server_default=sa.text("'unresolved'")),
        sa.Column("resolved_version_id", sa.Uuid(), nullable=True),
        sa.Column("demand_id", sa.Uuid(), nullable=True),
        sa.Column("resolution_reason", sa.Text(), nullable=True),
        *_stamps(),
        sa.ForeignKeyConstraint(["video_id"], ["studio_video.video_id"]),
        sa.ForeignKeyConstraint(["resolved_version_id"], ["visual_asset_version.id"]),
        sa.ForeignKeyConstraint(["demand_id"], ["visual_demand.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("video_id", "video_revision", "requirement_key"),
        sa.CheckConstraint(f"projection IN {PROJECTIONS}", name="projection_valid"),
        sa.CheckConstraint(f"factuality IN {FACTUALITY}", name="factuality_valid"),
        sa.CheckConstraint("source IN ('sidecar', 'scenes')", name="source_valid"),
        sa.CheckConstraint(f"resolution IN {RESOLUTIONS}", name="resolution_valid"),
    )
    op.create_index(
        "ix_visual_demand_pending_fingerprint",
        "visual_demand",
        ["fingerprint"],
        unique=True,
        postgresql_where=sa.text("state IN ('open', 'paused')"),
    )
    op.create_index("ix_visual_demand_state_priority", "visual_demand", ["state", "priority"])
    op.create_table(
        "visual_demand_candidate",
        _uuid_pk(),
        sa.Column("demand_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'proposed'")),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("decided_by", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
        sa.ForeignKeyConstraint(["demand_id"], ["visual_demand.id"]),
        sa.ForeignKeyConstraint(["asset_id"], ["visual_asset.id"]),
        sa.ForeignKeyConstraint(["version_id"], ["visual_asset_version.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("demand_id", "version_id"),
        sa.CheckConstraint(f"status IN {CANDIDATE_STATES}", name="status_valid"),
    )
    op.create_index(
        "ix_visual_demand_candidate_demand", "visual_demand_candidate", ["demand_id", "status"]
    )
    op.create_table(
        "visual_binding",
        _uuid_pk(),
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("video_revision", sa.Integer(), nullable=False),
        sa.Column("requirement_key", sa.Text(), nullable=False),
        sa.Column("demand_id", sa.Uuid(), nullable=True),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("artifact_id", sa.Uuid(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("format", sa.Text(), nullable=False),
        sa.Column(
            "files",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
            comment="Every file of the version: role, path, sha256, bytes, artifact id",
        ),
        sa.Column(
            "scene_ids",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("continuity_key", sa.Text(), nullable=True),
        *_stamps(),
        sa.ForeignKeyConstraint(["video_id"], ["studio_video.video_id"]),
        sa.ForeignKeyConstraint(["demand_id"], ["visual_demand.id"]),
        sa.ForeignKeyConstraint(["asset_id"], ["visual_asset.id"]),
        sa.ForeignKeyConstraint(["version_id"], ["visual_asset_version.id"]),
        sa.ForeignKeyConstraint(["artifact_id"], ["artifact.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("video_id", "video_revision", "requirement_key"),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        sa.CheckConstraint("size_bytes >= 0", name="size_not_negative"),
    )
    op.create_index("ix_visual_binding_video", "visual_binding", ["video_id", "video_revision"])
    op.create_index("ix_visual_binding_version", "visual_binding", ["version_id"])
    op.create_index(
        "ix_visual_requirement_video", "visual_requirement", ["video_id", "video_revision"]
    )
    op.create_index("ix_visual_requirement_demand", "visual_requirement", ["demand_id"])


def downgrade() -> None:
    op.drop_table("visual_binding")
    op.drop_table("visual_demand_candidate")
    op.drop_index("ix_visual_demand_pending_fingerprint", table_name="visual_demand")
    op.drop_table("visual_demand")
    op.drop_table("visual_requirement")
