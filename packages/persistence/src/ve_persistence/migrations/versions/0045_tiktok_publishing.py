"""TikTok Accounts API publishing: shared accounts, snapshots, grants, and attempt history.

Adds TikTok to publishing accounts, a nullable ``tiktok_share_id`` on ``publication_attempt``
with reference checks that keep Meta containers and TikTok task IDs apart, the immutable TikTok
snapshot per publication, per-generation attempt history, the short-lived media grant table, the
manual export evidence table, and the reviewed target plan on ``publication_plan``.

Downgrade refuses while any TikTok account, destination, snapshot, grant, export, or attempt
exists, because dropping the tables would lose active data.

Revision ID: 0045
Revises: 0044
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _states() -> str:
    names = ("UPLOADING", "PROCESSING", "RETRY_WAIT", "PUBLISHED", "FAILED", "UNCERTAIN")
    return "state IN (" + ", ".join(f"'{name}'" for name in names) + ")"


def upgrade() -> None:
    op.add_column(
        "publishing_account",
        sa.Column(
            "token_version",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
            comment="Bumped on every stored token; an older refresh cannot overwrite a newer one",
        ),
    )
    op.add_column(
        "publishing_account",
        sa.Column(
            "permissions",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
            comment="Account capabilities the platform reported, such as publish or draft",
        ),
    )
    op.create_check_constraint(
        op.f("ck_publishing_account_permissions_object"),
        "publishing_account",
        "jsonb_typeof(permissions) = 'object'",
    )
    op.drop_constraint(
        op.f("ck_publishing_account_platform_valid"), "publishing_account", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_publishing_account_platform_valid"),
        "publishing_account",
        "platform IN ('instagram', 'tiktok')",
    )

    op.add_column(
        "publication_attempt",
        sa.Column(
            "tiktok_share_id",
            sa.Text(),
            comment="TikTok publish task ID of the active attempt; never the post ID",
        ),
    )
    op.drop_constraint(
        op.f("ck_publication_attempt_processing_has_container"),
        "publication_attempt",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_publication_attempt_processing_has_container"),
        "publication_attempt",
        "state <> 'PROCESSING' OR ((container_id IS NOT NULL) <> (tiktok_share_id IS NOT NULL))",
    )
    op.create_check_constraint(
        op.f("ck_publication_attempt_one_container_reference"),
        "publication_attempt",
        "container_id IS NULL OR tiktok_share_id IS NULL",
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ve_check_attempt_reference() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            platform text;
        BEGIN
            IF NEW.tiktok_share_id IS NOT NULL OR NEW.container_id IS NOT NULL
               OR NEW.publish_requested_at IS NOT NULL THEN
                SELECT d.platform INTO platform
                FROM publication p JOIN publishing_destination d ON d.id = p.destination
                WHERE p.id = NEW.publication_id;
                IF NEW.tiktok_share_id IS NOT NULL AND platform IS DISTINCT FROM 'tiktok' THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 've.tiktok_ref: tiktok_share_id needs a tiktok destination';
                END IF;
                IF (NEW.container_id IS NOT NULL OR NEW.publish_requested_at IS NOT NULL)
                   AND platform = 'tiktok' THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 've.tiktok_ref: a tiktok attempt cannot use a container';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER ve_check_attempt_reference BEFORE INSERT OR UPDATE ON publication_attempt "
        "FOR EACH ROW EXECUTE FUNCTION ve_check_attempt_reference()"
    )

    op.add_column(
        "publication_plan",
        sa.Column(
            "target_plan",
            postgresql.JSONB(),
            comment="The reviewed snapshot of the target (mode, file, caption, flags, cover)",
        ),
    )
    op.add_column(
        "publication_plan",
        sa.Column("snapshot_version", sa.Text(), comment="Hash binding the reviewed snapshot"),
    )
    op.create_check_constraint(
        op.f("ck_publication_plan_target_plan_object"),
        "publication_plan",
        "target_plan IS NULL OR jsonb_typeof(target_plan) = 'object'",
    )

    op.create_table(
        "tiktok_snapshot",
        sa.Column("publication_id", sa.UUID(as_uuid=True), primary_key=True),
        sa.ForeignKeyConstraint(
            ["publication_id"],
            ["publication.id"],
            name=op.f("fk_tiktok_snapshot_publication_id_publication"),
        ),
        sa.Column("account_id", sa.Text(), nullable=False),
        sa.Column(
            "account_remote_id", sa.Text(), nullable=False, comment="The open_id (business_id)"
        ),
        sa.Column("mode", sa.Text(), nullable=False, comment="public or draft"),
        sa.Column("payload_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("artifact_id", sa.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifact.id"],
            name=op.f("fk_tiktok_snapshot_artifact_id_artifact"),
        ),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("caption", sa.Text(), nullable=False),
        sa.Column("brand_organic", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("branded_content", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("ai_generated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("disable_comment", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("disable_duet", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("disable_stitch", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("thumbnail_offset_ms", sa.Integer()),
        sa.Column("publish_at", sa.DateTime(timezone=True)),
        sa.Column(
            "dedupe_key",
            sa.Text(),
            nullable=False,
            comment="Account + source master + revision: blocks a second send on the same account",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "mode IN ('public', 'draft')", name=op.f("ck_tiktok_snapshot_mode_valid")
        ),
        sa.CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_tiktok_snapshot_sha256_format")
        ),
        sa.CheckConstraint(
            "thumbnail_offset_ms IS NULL OR thumbnail_offset_ms >= 0",
            name=op.f("ck_tiktok_snapshot_thumbnail_offset_nonnegative"),
        ),
        comment="Immutable TikTok snapshot of one publication, written with the handoff",
    )
    op.create_index("ix_tiktok_snapshot_dedupe_key", "tiktok_snapshot", ["dedupe_key"])
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ve_reject_tiktok_snapshot_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION USING ERRCODE = '23000',
                MESSAGE = 've.tiktok_snapshot: the TikTok snapshot is immutable';
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER ve_reject_tiktok_snapshot_change BEFORE UPDATE OR DELETE ON tiktok_snapshot "
        "FOR EACH ROW EXECUTE FUNCTION ve_reject_tiktok_snapshot_change()"
    )

    op.create_table(
        "tiktok_attempt",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("publication_id", sa.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["publication_id"],
            ["publication.id"],
            name=op.f("fk_tiktok_attempt_publication_id_publication"),
        ),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("account_remote_id", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column(
            "intent_at",
            sa.DateTime(timezone=True),
            comment="Committed before the one POST; NULL means no publish call may have happened",
        ),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("payload_version", sa.Integer(), nullable=False),
        sa.Column(
            "request_id", sa.Text(), comment="TikTok request_id of the publish call, for tracing"
        ),
        sa.Column("share_id", sa.Text(), comment="TikTok publish task ID (publish_id)"),
        sa.Column("platform_status", sa.Text(), comment="Last status seen at TikTok"),
        sa.Column("error_code", sa.Text()),
        sa.Column("next_check_at", sa.DateTime(timezone=True)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("checks", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("retries", sa.Integer(), server_default=sa.text("0"), nullable=False),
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
        sa.UniqueConstraint(
            "publication_id",
            "generation",
            name=op.f("uq_tiktok_attempt_publication_id_generation"),
        ),
        sa.CheckConstraint(_states(), name=op.f("ck_tiktok_attempt_state_valid")),
        sa.CheckConstraint(
            "mode IN ('public', 'draft')", name=op.f("ck_tiktok_attempt_mode_valid")
        ),
        sa.CheckConstraint("generation >= 1", name=op.f("ck_tiktok_attempt_generation_positive")),
        sa.CheckConstraint(
            "share_id IS NULL OR length(share_id) > 0",
            name=op.f("ck_tiktok_attempt_share_id_nonempty"),
        ),
        sa.CheckConstraint(
            "request_id IS NULL OR length(request_id) > 0",
            name=op.f("ck_tiktok_attempt_request_id_nonempty"),
        ),
        comment="History of TikTok publish attempts per publication and generation",
    )
    op.create_index(
        "ix_tiktok_attempt_account_remote_id_share_id",
        "tiktok_attempt",
        ["account_remote_id", "share_id"],
        unique=True,
        postgresql_where=sa.text("share_id IS NOT NULL"),
    )
    op.create_index(
        "ix_tiktok_attempt_publication_id_generation",
        "tiktok_attempt",
        ["publication_id", "generation"],
    )

    op.create_table(
        "tiktok_post_id",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("publication_id", sa.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["publication_id"],
            ["publication.id"],
            name=op.f("fk_tiktok_post_id_publication_id_publication"),
        ),
        sa.Column("account_remote_id", sa.Text(), nullable=False),
        sa.Column("post_id", sa.Text(), nullable=False),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "account_remote_id",
            "post_id",
            name=op.f("uq_tiktok_post_id_account_remote_id_post_id"),
        ),
        sa.UniqueConstraint(
            "publication_id",
            "post_id",
            name=op.f("uq_tiktok_post_id_publication_id_post_id"),
        ),
        sa.CheckConstraint("length(post_id) > 0", name=op.f("ck_tiktok_post_id_post_id_nonempty")),
        comment="Every post ID TikTok returned for one publication; the first valid one is primary",
    )
    op.create_index(
        "ix_tiktok_post_id_publication_id",
        "tiktok_post_id",
        ["publication_id"],
        unique=True,
        postgresql_where=sa.text("is_primary"),
    )

    op.create_table(
        "tiktok_grant",
        sa.Column(
            "id",
            sa.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column("token_sha256", sa.Text(), nullable=False),
        sa.Column("publication_id", sa.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["publication_id"],
            ["publication.id"],
            name=op.f("fk_tiktok_grant_publication_id_publication"),
        ),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("artifact_id", sa.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifact.id"],
            name=op.f("fk_tiktok_grant_artifact_id_artifact"),
        ),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("token_sha256", name=op.f("uq_tiktok_grant_token_sha256")),
        sa.CheckConstraint(
            "token_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_tiktok_grant_token_sha256_format")
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_tiktok_grant_sha256_format")),
        comment="Short-lived media grant for a TikTok attempt; the token itself is never stored",
    )
    op.create_index(
        "ix_tiktok_grant_publication_id_generation",
        "tiktok_grant",
        ["publication_id", "generation"],
    )

    op.create_table(
        "tiktok_manual_export",
        sa.Column(
            "id",
            sa.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column("artifact_id", sa.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifact.id"],
            name=op.f("fk_tiktok_manual_export_artifact_id_artifact"),
        ),
        sa.Column("destination_id", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["publishing_destination.id"],
            name=op.f("fk_tiktok_manual_export_destination_id_publishing_destination"),
        ),
        sa.Column("video_id", sa.Text()),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), server_default=sa.text("'AWAITING'"), nullable=False),
        sa.Column(
            "document",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("note", sa.Text()),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("confirmed_by", sa.Text()),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('AWAITING', 'CONFIRMED', 'CANCELLED')",
            name=op.f("ck_tiktok_manual_export_state_valid"),
        ),
        sa.CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_tiktok_manual_export_sha256_format")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(document) = 'object'",
            name=op.f("ck_tiktok_manual_export_document_object"),
        ),
        sa.CheckConstraint(
            "(state = 'CONFIRMED') = (confirmed_at IS NOT NULL)",
            name=op.f("ck_tiktok_manual_export_confirmed_has_time"),
        ),
        comment="Manual TikTok export evidence, apart from API results; never PUBLISHED",
    )
    op.create_index(
        "ix_tiktok_manual_export_destination_id_artifact_id_state",
        "tiktok_manual_export",
        ["destination_id", "artifact_id", "state"],
    )


def downgrade() -> None:
    active = (
        op.get_bind()
        .execute(
            sa.text(
                """
            SELECT
              (SELECT count(*) FROM publishing_account WHERE platform = 'tiktok')
              + (SELECT count(*) FROM publishing_destination WHERE platform = 'tiktok')
              + (SELECT count(*) FROM publication_attempt WHERE tiktok_share_id IS NOT NULL)
              + (SELECT count(*) FROM tiktok_snapshot)
              + (SELECT count(*) FROM tiktok_attempt)
              + (SELECT count(*) FROM tiktok_grant)
              + (SELECT count(*) FROM tiktok_manual_export)
            """
            )
        )
        .scalar_one()
    )
    if active:
        raise RuntimeError(
            "TikTok publishing data exists; downgrade 0045 would lose active accounts, targets, "
            "attempts, grants, or exports"
        )
    op.drop_index(
        "ix_tiktok_manual_export_destination_id_artifact_id_state",
        table_name="tiktok_manual_export",
    )
    op.drop_table("tiktok_manual_export")
    op.drop_index("ix_tiktok_grant_publication_id_generation", table_name="tiktok_grant")
    op.drop_table("tiktok_grant")
    op.drop_index("ix_tiktok_post_id_publication_id", table_name="tiktok_post_id")
    op.drop_table("tiktok_post_id")
    op.drop_index("ix_tiktok_attempt_publication_id_generation", table_name="tiktok_attempt")
    op.drop_index("ix_tiktok_attempt_account_remote_id_share_id", table_name="tiktok_attempt")
    op.drop_table("tiktok_attempt")
    op.execute("DROP TRIGGER ve_reject_tiktok_snapshot_change ON tiktok_snapshot")
    op.drop_index("ix_tiktok_snapshot_dedupe_key", table_name="tiktok_snapshot")
    op.drop_table("tiktok_snapshot")
    op.execute("DROP FUNCTION ve_reject_tiktok_snapshot_change()")
    op.drop_constraint(
        op.f("ck_publication_plan_target_plan_object"), "publication_plan", type_="check"
    )
    op.drop_column("publication_plan", "snapshot_version")
    op.drop_column("publication_plan", "target_plan")
    op.execute("DROP TRIGGER ve_check_attempt_reference ON publication_attempt")
    op.execute("DROP FUNCTION ve_check_attempt_reference()")
    op.drop_constraint(
        op.f("ck_publication_attempt_one_container_reference"),
        "publication_attempt",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_publication_attempt_processing_has_container"),
        "publication_attempt",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_publication_attempt_processing_has_container"),
        "publication_attempt",
        "state <> 'PROCESSING' OR container_id IS NOT NULL",
    )
    op.drop_column("publication_attempt", "tiktok_share_id")
    op.drop_constraint(
        op.f("ck_publishing_account_platform_valid"), "publishing_account", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_publishing_account_platform_valid"),
        "publishing_account",
        "platform = 'instagram'",
    )
    op.drop_constraint(
        op.f("ck_publishing_account_permissions_object"), "publishing_account", type_="check"
    )
    op.drop_column("publishing_account", "permissions")
    op.drop_column("publishing_account", "token_version")
