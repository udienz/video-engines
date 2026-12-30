"""Zernio TikTok provider markers, bindings, write-only credential reference and state.

Adds explicit provider markers to TikTok snapshots/attempts (old rows are ``native`` and can
never carry Zernio state), explicit profile/account binding per destination, owner-bound OAuth
transaction references, a write-only vault reference, upload progress, and a partial unique
index that serializes active manual exports.

Revision ID: 0046
Revises: 0045
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tiktok_snapshot",
        sa.Column(
            "provider",
            sa.Text(),
            server_default=sa.text("'native'"),
            nullable=False,
            comment="Provider that produced this snapshot: native or zernio; old rows are native",
        ),
    )
    op.create_check_constraint(
        op.f("ck_tiktok_snapshot_provider_valid"),
        "tiktok_snapshot",
        "provider IN ('native', 'zernio')",
    )

    op.add_column(
        "tiktok_attempt",
        sa.Column(
            "provider",
            sa.Text(),
            server_default=sa.text("'native'"),
            nullable=False,
            comment="Provider that produced this attempt: native or zernio; old rows are native",
        ),
    )
    op.add_column(
        "tiktok_attempt",
        sa.Column(
            "idempotency_key",
            sa.Text(),
            comment="Persistent provider idempotency key for this generation",
        ),
    )
    op.add_column(
        "tiktok_attempt",
        sa.Column(
            "payload_digest",
            sa.Text(),
            comment="SHA-256 of the exact create payload body",
        ),
    )
    op.add_column(
        "tiktok_attempt",
        sa.Column(
            "zernio_upload_id",
            sa.Text(),
            comment="Zernio media upload ID; never a presigned URL",
        ),
    )
    op.add_column(
        "tiktok_attempt",
        sa.Column(
            "status_uncertain", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "tiktok_attempt",
        sa.Column(
            "uncertainty_reason",
            sa.Text(),
            comment="Stable reason when the outcome is uncertain",
        ),
    )
    op.add_column(
        "tiktok_attempt",
        sa.Column(
            "reconcile_required",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_tiktok_attempt_provider_valid"),
        "tiktok_attempt",
        "provider IN ('native', 'zernio')",
    )
    op.create_check_constraint(
        op.f("ck_tiktok_attempt_idempotency_key_nonempty"),
        "tiktok_attempt",
        "idempotency_key IS NULL OR length(idempotency_key) > 0",
    )
    op.create_check_constraint(
        op.f("ck_tiktok_attempt_payload_digest_format"),
        "tiktok_attempt",
        "payload_digest IS NULL OR payload_digest ~ '^[0-9a-f]{64}$'",
    )
    op.create_check_constraint(
        op.f("ck_tiktok_attempt_zernio_upload_id_nonempty"),
        "tiktok_attempt",
        "zernio_upload_id IS NULL OR length(zernio_upload_id) > 0",
    )
    op.create_check_constraint(
        op.f("ck_tiktok_attempt_native_has_no_zernio_state"),
        "tiktok_attempt",
        "provider = 'zernio' OR (idempotency_key IS NULL AND payload_digest IS NULL "
        "AND zernio_upload_id IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_tiktok_attempt_zernio_requires_intent_state"),
        "tiktok_attempt",
        "provider = 'native' OR (idempotency_key IS NOT NULL AND payload_digest IS NOT NULL)",
    )
    op.create_index(
        "uq_tiktok_attempt_idempotency_key",
        "tiktok_attempt",
        ["idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "uq_tiktok_attempt_zernio_upload_id",
        "tiktok_attempt",
        ["zernio_upload_id"],
        unique=True,
        postgresql_where=sa.text("zernio_upload_id IS NOT NULL"),
    )

    # Serialize manual-export creation races and keep a confirmed export blocking another one.
    op.create_index(
        "uq_tiktok_manual_export_active_artifact_destination",
        "tiktok_manual_export",
        ["artifact_id", "destination_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('AWAITING', 'CONFIRMED')"),
    )

    op.create_table(
        "zernio_credential",
        sa.Column(
            "credential_name",
            sa.Text(),
            comment="Vault entry that holds the sealed Zernio API key",
        ),
        sa.ForeignKeyConstraint(
            ["credential_name"],
            ["credential.name"],
            name=op.f("fk_zernio_credential_credential_name_credential"),
            ondelete="CASCADE",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("credential_name", name=op.f("pk_zernio_credential")),
        sa.CheckConstraint(
            "credential_name = 'zernio.api_key'",
            name=op.f("ck_zernio_credential_singleton_key"),
        ),
        comment="Write-only Zernio API key reference; no secret is stored in this table",
    )

    op.create_table(
        "zernio_binding",
        sa.Column("destination_id", sa.Text()),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["publishing_destination.id"],
            name=op.f("fk_zernio_binding_destination_id_publishing_destination"),
            ondelete="CASCADE",
        ),
        sa.Column("brand_id", sa.Text(), nullable=False),
        sa.Column("profile_id", sa.Text(), nullable=False),
        sa.Column(
            "account_id",
            sa.Text(),
            nullable=False,
            comment="Zernio TikTok account ID, never remote_id",
        ),
        sa.Column("connection_id", sa.Text()),
        sa.Column(
            "credential_name",
            sa.Text(),
            server_default=sa.text("'zernio.api_key'"),
            nullable=False,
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
        sa.PrimaryKeyConstraint("destination_id", name=op.f("pk_zernio_binding")),
        sa.UniqueConstraint(
            "profile_id", "account_id", name=op.f("uq_zernio_binding_profile_id_account_id")
        ),
        sa.CheckConstraint(
            "brand_id ~ '^[a-z][a-z0-9_-]{0,62}$'", name=op.f("ck_zernio_binding_brand_id_format")
        ),
        sa.CheckConstraint(
            "length(profile_id) > 0", name=op.f("ck_zernio_binding_profile_id_nonempty")
        ),
        sa.CheckConstraint(
            "length(account_id) > 0", name=op.f("ck_zernio_binding_account_id_nonempty")
        ),
        sa.CheckConstraint(
            "connection_id IS NULL OR length(connection_id) > 0",
            name=op.f("ck_zernio_binding_connection_id_nonempty"),
        ),
        sa.CheckConstraint(
            "credential_name = 'zernio.api_key'",
            name=op.f("ck_zernio_binding_credential_name_valid"),
        ),
        comment="Explicit profile and TikTok account binding per publishing destination",
    )
    op.create_index("ix_zernio_binding_brand_id", "zernio_binding", ["brand_id"])

    op.create_table(
        "zernio_oauth_flow",
        sa.Column("state_sha256", sa.Text()),
        sa.Column("owner_subject", sa.Text(), nullable=False),
        sa.Column("destination_id", sa.Text()),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["publishing_destination.id"],
            name=op.f("fk_zernio_oauth_flow_destination_id_publishing_destination"),
            ondelete="CASCADE",
        ),
        sa.Column("profile_id", sa.Text(), nullable=False),
        sa.Column("connection_id", sa.Text()),
        sa.Column(
            "option_ids",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("redirect_url", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("state_sha256", name=op.f("pk_zernio_oauth_flow")),
        sa.CheckConstraint(
            "state_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_zernio_oauth_flow_state_sha256_format")
        ),
        sa.CheckConstraint(
            "length(profile_id) > 0", name=op.f("ck_zernio_oauth_flow_profile_id_nonempty")
        ),
        sa.CheckConstraint(
            "length(owner_subject) > 0", name=op.f("ck_zernio_oauth_flow_owner_subject_nonempty")
        ),
        sa.CheckConstraint(
            "connection_id IS NULL OR length(connection_id) > 0",
            name=op.f("ck_zernio_oauth_flow_connection_id_nonempty"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(option_ids) = 'array'",
            name=op.f("ck_zernio_oauth_flow_option_ids_array"),
        ),
        sa.CheckConstraint(
            "redirect_url ~ '^https://'", name=op.f("ck_zernio_oauth_flow_redirect_url_https")
        ),
        comment="Owner-bound, single-use Zernio connection transaction reference",
    )
    op.create_index(
        "ix_zernio_oauth_flow_owner_subject_expires_at",
        "zernio_oauth_flow",
        ["owner_subject", "expires_at"],
    )

    op.create_table(
        "zernio_upload",
        sa.Column("id", sa.Text(), comment="Zernio media upload ID"),
        sa.Column("publication_id", sa.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["publication_id"],
            ["publication.id"],
            name=op.f("fk_zernio_upload_publication_id_publication"),
        ),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("artifact_id", sa.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifact.id"],
            name=op.f("fk_zernio_upload_artifact_id_artifact"),
        ),
        sa.Column("provider", sa.Text(), server_default=sa.text("'zernio'"), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("bytes_sent", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("sha256", sa.Text()),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("next_check_at", sa.DateTime(timezone=True)),
        sa.Column("reason", sa.Text()),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_zernio_upload")),
        sa.UniqueConstraint(
            "publication_id", "generation", name=op.f("uq_zernio_upload_publication_id_generation")
        ),
        sa.CheckConstraint("length(id) > 0", name=op.f("ck_zernio_upload_id_nonempty")),
        sa.CheckConstraint("generation >= 1", name=op.f("ck_zernio_upload_generation_positive")),
        sa.CheckConstraint("provider = 'zernio'", name=op.f("ck_zernio_upload_provider_valid")),
        sa.CheckConstraint(
            "state IN ('UPLOAD_REQUESTED', 'UPLOAD_URL_READY', 'UPLOAD_PUT_AMBIGUOUS', "
            "'UPLOAD_COMPLETE_PENDING', 'UPLOAD_CONFIRMED', 'UPLOAD_FAILED')",
            name=op.f("ck_zernio_upload_state_valid"),
        ),
        sa.CheckConstraint("bytes_sent >= 0", name=op.f("ck_zernio_upload_bytes_sent_nonnegative")),
        sa.CheckConstraint(
            "sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_zernio_upload_sha256_format"),
        ),
        sa.CheckConstraint(
            "state <> 'UPLOAD_CONFIRMED' OR (sha256 IS NOT NULL AND bytes_sent > 0)",
            name=op.f("ck_zernio_upload_confirmed_has_hash"),
        ),
        comment="Zernio upload progress per publication generation; never stores presigned URLs",
    )
    op.create_index(
        "ix_zernio_upload_publication_id_generation",
        "zernio_upload",
        ["publication_id", "generation"],
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION ve_check_zernio_binding_platform() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            platform text;
        BEGIN
            SELECT d.platform INTO platform
            FROM publishing_destination d WHERE d.id = NEW.destination_id;
            IF platform IS DISTINCT FROM 'tiktok' THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 've.zernio_binding: only a tiktok destination can bind Zernio';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER ve_check_zernio_binding_platform BEFORE INSERT OR UPDATE ON zernio_binding "
        "FOR EACH ROW EXECUTE FUNCTION ve_check_zernio_binding_platform()"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ve_reject_tiktok_attempt_provider_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.provider IS DISTINCT FROM OLD.provider THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 've.tiktok_attempt: provider is immutable';
            END IF;
            IF OLD.provider = 'native' AND NEW.idempotency_key IS NOT NULL THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 've.tiktok_attempt: a native attempt cannot gain Zernio state';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER ve_reject_tiktok_attempt_provider_change BEFORE UPDATE ON tiktok_attempt "
        "FOR EACH ROW EXECUTE FUNCTION ve_reject_tiktok_attempt_provider_change()"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION ve_check_tiktok_attempt_snapshot_provider() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            snapshot_provider text;
        BEGIN
            SELECT s.provider INTO snapshot_provider
            FROM tiktok_snapshot s WHERE s.publication_id = NEW.publication_id;
            IF snapshot_provider IS NOT NULL AND snapshot_provider IS DISTINCT FROM NEW.provider THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 've.tiktok_attempt: provider must match the publication snapshot; '
                              'a legacy binary cannot claim a Zernio publication';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER ve_check_tiktok_attempt_snapshot_provider "
        "BEFORE INSERT OR UPDATE OF publication_id, provider ON tiktok_attempt "
        "FOR EACH ROW EXECUTE FUNCTION ve_check_tiktok_attempt_snapshot_provider()"
    )


def downgrade() -> None:
    active = (
        op.get_bind()
        .execute(
            sa.text(
                """
                SELECT
                  (SELECT count(*) FROM tiktok_snapshot WHERE provider = 'zernio')
                  + (SELECT count(*) FROM tiktok_attempt WHERE provider = 'zernio')
                  + (SELECT count(*) FROM zernio_binding)
                  + (SELECT count(*) FROM zernio_oauth_flow)
                  + (SELECT count(*) FROM zernio_upload)
                  + (SELECT count(*) FROM zernio_credential)
                """
            )
        )
        .scalar_one()
    )
    if active:
        raise RuntimeError(
            "Zernio TikTok data exists; downgrade 0046 would lose bindings, uploads, or state"
        )
    op.execute("DROP TRIGGER ve_check_tiktok_attempt_snapshot_provider ON tiktok_attempt")
    op.execute("DROP FUNCTION ve_check_tiktok_attempt_snapshot_provider()")
    op.execute("DROP TRIGGER ve_reject_tiktok_attempt_provider_change ON tiktok_attempt")
    op.execute("DROP FUNCTION ve_reject_tiktok_attempt_provider_change()")
    op.execute("DROP TRIGGER ve_check_zernio_binding_platform ON zernio_binding")
    op.execute("DROP FUNCTION ve_check_zernio_binding_platform()")

    op.drop_index("ix_zernio_upload_publication_id_generation", table_name="zernio_upload")
    op.drop_table("zernio_upload")
    op.drop_index("ix_zernio_oauth_flow_owner_subject_expires_at", table_name="zernio_oauth_flow")
    op.drop_table("zernio_oauth_flow")
    op.drop_index("ix_zernio_binding_brand_id", table_name="zernio_binding")
    op.drop_table("zernio_binding")
    op.drop_table("zernio_credential")
    op.drop_index(
        "uq_tiktok_manual_export_active_artifact_destination",
        table_name="tiktok_manual_export",
    )
    op.drop_index("uq_tiktok_attempt_zernio_upload_id", table_name="tiktok_attempt")
    op.drop_index("uq_tiktok_attempt_idempotency_key", table_name="tiktok_attempt")
    op.drop_constraint(
        op.f("ck_tiktok_attempt_zernio_requires_intent_state"), "tiktok_attempt", type_="check"
    )
    op.drop_constraint(
        op.f("ck_tiktok_attempt_native_has_no_zernio_state"), "tiktok_attempt", type_="check"
    )
    op.drop_constraint(
        op.f("ck_tiktok_attempt_zernio_upload_id_nonempty"), "tiktok_attempt", type_="check"
    )
    op.drop_constraint(
        op.f("ck_tiktok_attempt_payload_digest_format"), "tiktok_attempt", type_="check"
    )
    op.drop_constraint(
        op.f("ck_tiktok_attempt_idempotency_key_nonempty"), "tiktok_attempt", type_="check"
    )
    op.drop_constraint(op.f("ck_tiktok_attempt_provider_valid"), "tiktok_attempt", type_="check")
    op.drop_column("tiktok_attempt", "reconcile_required")
    op.drop_column("tiktok_attempt", "uncertainty_reason")
    op.drop_column("tiktok_attempt", "status_uncertain")
    op.drop_column("tiktok_attempt", "zernio_upload_id")
    op.drop_column("tiktok_attempt", "payload_digest")
    op.drop_column("tiktok_attempt", "idempotency_key")
    op.drop_column("tiktok_attempt", "provider")
    op.drop_constraint(op.f("ck_tiktok_snapshot_provider_valid"), "tiktok_snapshot", type_="check")
    op.drop_column("tiktok_snapshot", "provider")
