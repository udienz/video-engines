"""Initial schema.

The whole schema in one migration. The thirteen migrations written before the first release
(`0001` to `0013`) were squashed into this one on 2026-12-02, with the owner's agreement and while
no database outside development existed. From the first release on, migrations are forward-only
again and a merged migration is never edited (see the README of this package).

Revision ID: 0001
Revises:
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "app_setting",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "key ~ '^[a-z][a-z0-9_.]{0,62}$'", name=op.f("ck_app_setting_key_format")
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_app_setting")),
        comment="Non-secret settings edited in the dashboard; the database wins over the environment",
    )
    op.create_table(
        "audit_event",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("actor_type", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Text(), nullable=False),
        sa.Column("reason_code", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "correlation",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "actor_type IN ('user', 'system', 'worker')",
            name=op.f("ck_audit_event_actor_type_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_event")),
        comment="Append-only: UPDATE, DELETE, and TRUNCATE are rejected by triggers",
    )
    op.create_index(
        op.f("ix_audit_event_entity_type_entity_id_occurred_at"),
        "audit_event",
        ["entity_type", "entity_id", "occurred_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_audit_event_occurred_at"), "audit_event", ["occurred_at"], unique=False
    )
    op.create_table(
        "credential",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "ciphertext",
            sa.LargeBinary(),
            nullable=False,
            comment="AES-GCM; never returned by an API",
        ),
        sa.Column("key_id", sa.Text(), nullable=False, comment="Which encryption key sealed it"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.Text(), nullable=False),
        sa.Column(
            "exported_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the plain value was last written to a file on the host, if it needs one",
        ),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the owner last confirmed a copy outside the server",
        ),
        sa.Column(
            "rejected_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the platform last refused this credential; a newer value clears it",
        ),
        sa.CheckConstraint(
            "name ~ '^[a-z][a-z0-9_.:-]{0,126}$'", name=op.f("ck_credential_name_format")
        ),
        sa.CheckConstraint(
            "length(ciphertext) BETWEEN 29 AND 16384", name=op.f("ck_credential_ciphertext_size")
        ),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_credential")),
        comment="Encrypted service credentials, entered in the dashboard",
    )
    op.create_table(
        "node",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), server_default=sa.text("'OFFLINE'"), nullable=False),
        sa.Column(
            "hardware",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "state IN ('ONLINE', 'OFFLINE', 'MAINTENANCE', 'DISABLED')",
            name=op.f("ck_node_state_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_node")),
        sa.UniqueConstraint("name", name=op.f("uq_node_name")),
    )
    op.create_table(
        "notification",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("dedupe_key", sa.Text(), nullable=False, comment="One notification per key"),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_notification_attempts_non_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notification")),
        sa.UniqueConstraint("dedupe_key", name=op.f("uq_notification_dedupe_key")),
        comment="Written in the same transaction as the event; delivered by senders",
    )
    op.create_index(
        "ix_notification_pending",
        "notification",
        ["next_attempt_at"],
        unique=False,
        postgresql_where=sa.text("sent_at IS NULL"),
    )
    op.create_table(
        "owner_auth_rate",
        sa.Column("bucket", sa.Text(), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.CheckConstraint("attempts > 0", name=op.f("ck_owner_auth_rate_attempts_positive")),
        sa.PrimaryKeyConstraint("bucket", "window_start", name=op.f("pk_owner_auth_rate")),
    )
    op.create_table(
        "owner_login_flow",
        sa.Column("state_sha256", sa.Text(), nullable=False),
        sa.Column("nonce", sa.Text(), nullable=False),
        sa.Column("code_verifier", sa.Text(), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_owner_login_flow_state_sha256_format")
        ),
        sa.PrimaryKeyConstraint("state_sha256", name=op.f("pk_owner_login_flow")),
    )
    op.create_table(
        "owner_session",
        sa.Column("token_sha256", sa.Text(), nullable=False),
        sa.Column("csrf_sha256", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column(
            "display_name",
            sa.Text(),
            nullable=True,
            comment="The name authentik gave at sign-in, if any",
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "csrf_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_owner_session_csrf_sha256_format")
        ),
        sa.CheckConstraint(
            "token_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_owner_session_token_sha256_format")
        ),
        sa.CheckConstraint(
            "display_name IS NULL OR length(display_name) BETWEEN 1 AND 64",
            name=op.f("ck_owner_session_display_name_length"),
        ),
        sa.PrimaryKeyConstraint("token_sha256", name=op.f("pk_owner_session")),
    )
    op.create_index(
        op.f("ix_owner_session_expires_at"), "owner_session", ["expires_at"], unique=False
    )
    op.create_table(
        "publishing_destination",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=False),
        sa.Column("brand_id", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "defaults",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
            comment="Values for fields the handoff leaves empty (license, embeddable, and so on)",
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
        sa.CheckConstraint(
            "brand_id ~ '^[a-z][a-z0-9_-]{0,62}$'",
            name=op.f("ck_publishing_destination_brand_id_format"),
        ),
        sa.CheckConstraint(
            "id ~ '^[a-z][a-z0-9_-]{0,62}$'", name=op.f("ck_publishing_destination_id_format")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(defaults) = 'object'",
            name=op.f("ck_publishing_destination_defaults_object"),
        ),
        sa.CheckConstraint(
            "platform IN ('youtube', 'instagram', 'tiktok')",
            name=op.f("ck_publishing_destination_platform_valid"),
        ),
        sa.CheckConstraint(
            "length(label) BETWEEN 1 AND 80", name=op.f("ck_publishing_destination_label_length")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_publishing_destination")),
        sa.UniqueConstraint(
            "platform", "brand_id", name=op.f("uq_publishing_destination_platform_brand_id")
        ),
        comment="Where a deliverable can be published. One per platform and brand",
    )
    op.create_table(
        "service_heartbeat",
        sa.Column("service", sa.Text(), nullable=False),
        sa.Column("beat_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("service", name=op.f("pk_service_heartbeat")),
        comment="The last completed pass of a background loop, for the owner's status view",
    )
    op.create_table(
        "submitter_credential",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "name", sa.Text(), nullable=False, comment="Service that submits assets and packages"
        ),
        sa.Column(
            "token_sha256",
            sa.Text(),
            nullable=False,
            comment="SHA-256 of the token; never the token",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "name ~ '^[a-z][a-z0-9_-]{0,62}$'", name=op.f("ck_submitter_credential_name_format")
        ),
        sa.CheckConstraint(
            "token_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_submitter_credential_token_sha256_format"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_submitter_credential")),
        sa.UniqueConstraint("token_sha256", name=op.f("uq_submitter_credential_token_sha256")),
    )
    op.create_index(
        op.f("ix_submitter_credential_name"), "submitter_credential", ["name"], unique=False
    )
    op.create_table(
        "workflow_definition",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "owner_subject", sa.Text(), nullable=False, comment="OIDC sub of the owning principal"
        ),
        sa.Column(
            "active_version_id",
            sa.UUID(),
            nullable=True,
            comment="Version used for new instances; changes only by publish or rollback",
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
        sa.CheckConstraint(
            "key ~ '^[a-z][a-z0-9_-]{0,62}$'", name=op.f("ck_workflow_definition_key_format")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_definition")),
        sa.UniqueConstraint("key", name=op.f("uq_workflow_definition_key")),
    )
    op.create_table(
        "oauth_flow",
        sa.Column("state_sha256", sa.Text(), nullable=False),
        sa.Column("destination_id", sa.Text(), nullable=False),
        sa.Column("owner_subject", sa.Text(), nullable=False),
        sa.Column("code_verifier", sa.Text(), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_oauth_flow_state_sha256_format")
        ),
        sa.ForeignKeyConstraint(
            ["destination_id"],
            ["publishing_destination.id"],
            name=op.f("fk_oauth_flow_destination_id_publishing_destination"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("state_sha256", name=op.f("pk_oauth_flow")),
        comment="A platform login the owner started from the dashboard; single use",
    )
    op.create_index(op.f("ix_oauth_flow_created_at"), "oauth_flow", ["created_at"], unique=False)
    op.create_table(
        "worker",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), server_default=sa.text("'REGISTERED'"), nullable=False),
        sa.Column("max_concurrency", sa.Integer(), nullable=False),
        sa.Column(
            "runtime",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("telemetry", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("telemetry_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "state IN ('REGISTERED', 'ONLINE', 'DRAINING', 'OFFLINE', 'DISABLED')",
            name=op.f("ck_worker_state_valid"),
        ),
        sa.CheckConstraint("max_concurrency >= 1", name=op.f("ck_worker_max_concurrency_positive")),
        sa.ForeignKeyConstraint(["node_id"], ["node.id"], name=op.f("fk_worker_node_id_node")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_worker")),
        sa.UniqueConstraint("node_id", "name", name=op.f("uq_worker_node_id_name")),
    )
    op.create_table(
        "workflow_definition_version",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workflow_id", sa.UUID(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="Canonical definition; immutable",
        ),
        sa.Column("payload_sha256", sa.Text(), nullable=False),
        sa.Column("validator_version", sa.Text(), nullable=False),
        sa.Column("published_by", sa.Text(), nullable=False),
        sa.Column(
            "published_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "payload_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_workflow_definition_version_payload_sha256_format"),
        ),
        sa.CheckConstraint(
            "schema_version >= 1",
            name=op.f("ck_workflow_definition_version_schema_version_positive"),
        ),
        sa.CheckConstraint(
            "version_number >= 1",
            name=op.f("ck_workflow_definition_version_version_number_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflow_definition.id"],
            name=op.f("fk_workflow_definition_version_workflow_id_workflow_definition"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_definition_version")),
        sa.UniqueConstraint(
            "workflow_id",
            "version_number",
            name=op.f("uq_workflow_definition_version_workflow_id_version_number"),
        ),
    )
    op.create_table(
        "workflow_draft",
        sa.Column(
            "workflow_id",
            sa.UUID(),
            nullable=False,
            comment="Primary key enforces at most one mutable draft per workflow",
        ),
        sa.Column("revision", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_by", sa.Text(), nullable=False),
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
        sa.CheckConstraint("revision >= 1", name=op.f("ck_workflow_draft_revision_positive")),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflow_definition.id"],
            name=op.f("fk_workflow_draft_workflow_id_workflow_definition"),
        ),
        sa.PrimaryKeyConstraint("workflow_id", name=op.f("pk_workflow_draft")),
    )
    op.create_table(
        "worker_capability",
        sa.Column("worker_id", sa.UUID(), nullable=False),
        sa.Column("capability", sa.Text(), nullable=False),
        sa.Column("capability_version", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status <> 'validated' OR validated_at IS NOT NULL",
            name=op.f("ck_worker_capability_validated_has_timestamp"),
        ),
        sa.CheckConstraint(
            "status IN ('advertised', 'validated', 'revoked')",
            name=op.f("ck_worker_capability_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"], ["worker.id"], name=op.f("fk_worker_capability_worker_id_worker")
        ),
        sa.PrimaryKeyConstraint("worker_id", "capability", name=op.f("pk_worker_capability")),
    )
    op.create_index(
        op.f("ix_worker_capability_capability_status"),
        "worker_capability",
        ["capability", "status"],
        unique=False,
    )
    op.create_table(
        "worker_credential",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("worker_id", sa.UUID(), nullable=False),
        sa.Column(
            "token_sha256",
            sa.Text(),
            nullable=False,
            comment="SHA-256 of the token; never the token",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "token_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_worker_credential_token_sha256_format")
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"], ["worker.id"], name=op.f("fk_worker_credential_worker_id_worker")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_worker_credential")),
        sa.UniqueConstraint("token_sha256", name=op.f("uq_worker_credential_token_sha256")),
    )
    op.create_index(
        op.f("ix_worker_credential_worker_id"), "worker_credential", ["worker_id"], unique=False
    )
    op.create_table(
        "workflow_definition_normalization",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("definition_version_id", sa.UUID(), nullable=False),
        sa.Column("target_schema_version", sa.Integer(), nullable=False),
        sa.Column("chain_fingerprint", sa.Text(), nullable=False),
        sa.Column("source_payload_sha256", sa.Text(), nullable=False),
        sa.Column("normalized_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("normalized_sha256", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "chain_fingerprint ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_workflow_definition_normalization_chain_fingerprint_format"),
        ),
        sa.CheckConstraint(
            "normalized_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_workflow_definition_normalization_normalized_sha256_format"),
        ),
        sa.CheckConstraint(
            "source_payload_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_workflow_definition_normalization_source_sha256_format"),
        ),
        sa.ForeignKeyConstraint(
            ["definition_version_id"],
            ["workflow_definition_version.id"],
            name=op.f(
                "fk_workflow_definition_normalization_definition_version_id_workflow_definition_version"
            ),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_definition_normalization")),
        sa.UniqueConstraint(
            "definition_version_id",
            "target_schema_version",
            "chain_fingerprint",
            name=op.f(
                "uq_workflow_definition_normalization_definition_version_id_target_schema_version_chain_fingerprint"
            ),
        ),
        comment="Derived cache; rows are never updated, only discarded and rebuilt",
    )
    op.create_table(
        "workflow_instance",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workflow_id", sa.UUID(), nullable=False),
        sa.Column(
            "definition_version_id",
            sa.UUID(),
            nullable=False,
            comment="Pinned at creation; never changes",
        ),
        sa.Column("normalized_schema_version", sa.Integer(), nullable=False),
        sa.Column("chain_fingerprint", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("state_reason_code", sa.Text(), nullable=True),
        sa.Column("priority", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "request",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_by", sa.Text(), nullable=False),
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
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "chain_fingerprint ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_workflow_instance_chain_fingerprint_format"),
        ),
        sa.CheckConstraint(
            "state IN ('PENDING', 'RUNNING', 'BLOCKED', 'CANCEL_REQUESTED', 'SUCCEEDED', 'FAILED', 'CANCELLED')",
            name=op.f("ck_workflow_instance_state_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["definition_version_id"],
            ["workflow_definition_version.id"],
            name=op.f("fk_workflow_instance_definition_version_id_workflow_definition_version"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflow_definition.id"],
            name=op.f("fk_workflow_instance_workflow_id_workflow_definition"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_instance")),
        sa.UniqueConstraint(
            "id",
            "definition_version_id",
            name=op.f("uq_workflow_instance_id_definition_version_id"),
        ),
    )
    op.create_index(
        op.f("ix_workflow_instance_definition_version_id_state"),
        "workflow_instance",
        ["definition_version_id", "state"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workflow_instance_state_created_at"),
        "workflow_instance",
        ["state", "created_at"],
        unique=False,
    )
    op.create_table(
        "workflow_version_node",
        sa.Column("definition_version_id", sa.UUID(), nullable=False),
        sa.Column("node_id", sa.Text(), nullable=False),
        sa.Column("task_type", sa.Text(), nullable=False),
        sa.Column("task_class", sa.Text(), nullable=False),
        sa.Column("spec", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["definition_version_id"],
            ["workflow_definition_version.id"],
            name=op.f("fk_workflow_version_node_definition_version_id_workflow_definition_version"),
        ),
        sa.PrimaryKeyConstraint(
            "definition_version_id", "node_id", name=op.f("pk_workflow_version_node")
        ),
    )
    op.create_table(
        "workflow_version_projection",
        sa.Column("definition_version_id", sa.UUID(), nullable=False),
        sa.Column("projection_version", sa.Integer(), nullable=False),
        sa.Column("source_payload_sha256", sa.Text(), nullable=False),
        sa.Column("node_count", sa.Integer(), nullable=False),
        sa.Column("edge_count", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.Text(), nullable=False),
        sa.Column(
            "built_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_workflow_version_projection_content_sha256_format"),
        ),
        sa.CheckConstraint(
            "source_payload_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_workflow_version_projection_source_sha256_format"),
        ),
        sa.CheckConstraint(
            "node_count >= 1 AND edge_count >= 0",
            name=op.f("ck_workflow_version_projection_counts_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["definition_version_id"],
            ["workflow_definition_version.id"],
            name=op.f(
                "fk_workflow_version_projection_definition_version_id_workflow_definition_version"
            ),
        ),
        sa.PrimaryKeyConstraint(
            "definition_version_id", name=op.f("pk_workflow_version_projection")
        ),
        comment="Projection metadata used for drift detection",
    )
    op.create_table(
        "intake_record",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("package_id", sa.Text(), nullable=False),
        sa.Column("package_revision", sa.Text(), nullable=False),
        sa.Column(
            "content_sha256",
            sa.Text(),
            nullable=False,
            comment="Canonical hash of package and decision record; one revision has one content",
        ),
        sa.Column(
            "package",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="Editorial handoff document as received",
        ),
        sa.Column("decision_record", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("decision_id", sa.Text(), nullable=False),
        sa.Column(
            "assets",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="Verified artifact identities",
        ),
        sa.Column(
            "warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="Warnings returned with the acceptance",
        ),
        sa.Column("submitter_credential_id", sa.UUID(), nullable=False),
        sa.Column("correlation_id", sa.Text(), nullable=True),
        sa.Column("workflow_instance_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_intake_record_content_sha256_format")
        ),
        sa.ForeignKeyConstraint(
            ["submitter_credential_id"],
            ["submitter_credential.id"],
            name=op.f("fk_intake_record_submitter_credential_id_submitter_credential"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id"],
            ["workflow_instance.id"],
            name=op.f("fk_intake_record_workflow_instance_id_workflow_instance"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_intake_record")),
        sa.UniqueConstraint("decision_id", name=op.f("uq_intake_record_decision_id")),
        sa.UniqueConstraint(
            "package_id",
            "package_revision",
            name=op.f("uq_intake_record_package_id_package_revision"),
        ),
        sa.UniqueConstraint(
            "workflow_instance_id", name=op.f("uq_intake_record_workflow_instance_id")
        ),
        comment="Accepted packages only. Immutable: UPDATE, DELETE, and TRUNCATE are rejected",
    )
    op.create_table(
        "task_instance",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workflow_instance_id", sa.UUID(), nullable=False),
        sa.Column("definition_version_id", sa.UUID(), nullable=False),
        sa.Column("node_id", sa.Text(), nullable=False),
        sa.Column("task_class", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("state_reason_code", sa.Text(), nullable=True),
        sa.Column(
            "state_changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("priority", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "ready_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="Eligible since; basis for aging",
        ),
        sa.Column(
            "next_eligible_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="End of retry backoff",
        ),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "generation",
            sa.BigInteger(),
            server_default=sa.text("0"),
            nullable=False,
            comment="Fencing token",
        ),
        sa.Column("current_attempt_id", sa.UUID(), nullable=True),
        sa.Column("timeout_seconds", sa.Integer(), nullable=True),
        sa.Column("phase", sa.Text(), nullable=True),
        sa.Column("progress_percent", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("progress_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_by", sa.Text(), nullable=True),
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
        sa.CheckConstraint(
            "state IN ('PENDING', 'READY', 'DISPATCHED', 'CLAIMED', 'RUNNING', 'RETRY_WAIT', 'CANCEL_REQUESTED', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'HOLD')",
            name=op.f("ck_task_instance_state_valid"),
        ),
        sa.CheckConstraint(
            "attempt_count >= 0 AND generation >= 0", name=op.f("ck_task_instance_counters_valid")
        ),
        sa.CheckConstraint(
            "progress_percent IS NULL OR (progress_percent >= 0 AND progress_percent <= 100)",
            name=op.f("ck_task_instance_progress_range"),
        ),
        sa.CheckConstraint(
            "timeout_seconds IS NULL OR timeout_seconds > 0",
            name=op.f("ck_task_instance_timeout_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["definition_version_id", "node_id"],
            ["workflow_version_node.definition_version_id", "workflow_version_node.node_id"],
            name=op.f("fk_task_instance_definition_version_id_node_id_workflow_version_node"),
            initially="IMMEDIATE",
            deferrable=True,
        ),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id", "definition_version_id"],
            ["workflow_instance.id", "workflow_instance.definition_version_id"],
            name=op.f(
                "fk_task_instance_workflow_instance_id_definition_version_id_workflow_instance"
            ),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_task_instance")),
        sa.UniqueConstraint(
            "workflow_instance_id",
            "node_id",
            name=op.f("uq_task_instance_workflow_instance_id_node_id"),
        ),
    )
    op.create_index(
        op.f("ix_task_instance_state_priority_ready_at"),
        "task_instance",
        ["state", "priority", "ready_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_task_instance_workflow_instance_id_state"),
        "task_instance",
        ["workflow_instance_id", "state"],
        unique=False,
    )
    op.create_table(
        "workflow_version_edge",
        sa.Column("definition_version_id", sa.UUID(), nullable=False),
        sa.Column("edge_id", sa.Text(), nullable=False),
        sa.Column("source_node_id", sa.Text(), nullable=False),
        sa.Column("target_node_id", sa.Text(), nullable=False),
        sa.Column(
            "artifact_contracts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source_node_id <> target_node_id", name=op.f("ck_workflow_version_edge_no_self_loop")
        ),
        sa.ForeignKeyConstraint(
            ["definition_version_id", "source_node_id"],
            ["workflow_version_node.definition_version_id", "workflow_version_node.node_id"],
            name=op.f(
                "fk_workflow_version_edge_definition_version_id_source_node_id_workflow_version_node"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["definition_version_id", "target_node_id"],
            ["workflow_version_node.definition_version_id", "workflow_version_node.node_id"],
            name=op.f(
                "fk_workflow_version_edge_definition_version_id_target_node_id_workflow_version_node"
            ),
        ),
        sa.PrimaryKeyConstraint(
            "definition_version_id", "edge_id", name=op.f("pk_workflow_version_edge")
        ),
    )
    op.create_index(
        op.f("ix_workflow_version_edge_definition_version_id_target_node_id"),
        "workflow_version_edge",
        ["definition_version_id", "target_node_id"],
        unique=False,
    )
    op.create_table(
        "task_attempt",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("task_id", sa.UUID(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column("state", sa.Text(), server_default=sa.text("'DISPATCHED'"), nullable=False),
        sa.Column("worker_id", sa.UUID(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_class", sa.Text(), nullable=True),
        sa.Column("failure_reason_code", sa.Text(), nullable=True),
        sa.Column("failure_detail", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("checkpoint_artifact_id", sa.UUID(), nullable=True),
        sa.Column(
            "placement",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="Candidate set, ranking factors, rejection reasons",
        ),
        sa.Column(
            "execution",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="Adapter versions, acceleration mode actually used",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "failure_class IS NULL OR failure_class IN ('transient', 'fatal', 'unknown')",
            name=op.f("ck_task_attempt_failure_class_valid"),
        ),
        sa.CheckConstraint(
            "state IN ('DISPATCHED', 'CLAIMED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT', 'FENCED')",
            name=op.f("ck_task_attempt_state_valid"),
        ),
        sa.CheckConstraint(
            "attempt_number >= 1 AND generation >= 1",
            name=op.f("ck_task_attempt_counters_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["task_instance.id"], name=op.f("fk_task_attempt_task_id_task_instance")
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"], ["worker.id"], name=op.f("fk_task_attempt_worker_id_worker")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_task_attempt")),
        sa.UniqueConstraint(
            "task_id", "attempt_number", name=op.f("uq_task_attempt_task_id_attempt_number")
        ),
        sa.UniqueConstraint(
            "task_id", "generation", name=op.f("uq_task_attempt_task_id_generation")
        ),
    )
    op.create_index(
        op.f("ix_task_attempt_state_lease_expires_at"),
        "task_attempt",
        ["state", "lease_expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_task_attempt_worker_id_state"),
        "task_attempt",
        ["worker_id", "state"],
        unique=False,
    )
    op.create_table(
        "task_dependency",
        sa.Column("workflow_instance_id", sa.UUID(), nullable=False),
        sa.Column("predecessor_task_id", sa.UUID(), nullable=False),
        sa.Column("successor_task_id", sa.UUID(), nullable=False),
        sa.Column("edge_id", sa.Text(), nullable=False),
        sa.Column(
            "required_artifacts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("satisfied_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "predecessor_task_id <> successor_task_id",
            name=op.f("ck_task_dependency_no_self_dependency"),
        ),
        sa.ForeignKeyConstraint(
            ["predecessor_task_id"],
            ["task_instance.id"],
            name=op.f("fk_task_dependency_predecessor_task_id_task_instance"),
        ),
        sa.ForeignKeyConstraint(
            ["successor_task_id"],
            ["task_instance.id"],
            name=op.f("fk_task_dependency_successor_task_id_task_instance"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id"],
            ["workflow_instance.id"],
            name=op.f("fk_task_dependency_workflow_instance_id_workflow_instance"),
        ),
        sa.PrimaryKeyConstraint("successor_task_id", "edge_id", name=op.f("pk_task_dependency")),
    )
    op.create_index(
        op.f("ix_task_dependency_predecessor_task_id"),
        "task_dependency",
        ["predecessor_task_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_task_dependency_workflow_instance_id"),
        "task_dependency",
        ["workflow_instance_id"],
        unique=False,
    )
    op.create_table(
        "artifact",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("artifact_type", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("storage_provider", sa.Text(), nullable=False),
        sa.Column(
            "object_key",
            sa.Text(),
            nullable=False,
            comment="Provider-neutral key, never a host path",
        ),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("sha256", sa.Text(), nullable=True),
        sa.Column("produced_by_attempt_id", sa.UUID(), nullable=True),
        sa.Column(
            "provenance",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "rights",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("promoted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "output_slot",
            sa.Text(),
            nullable=True,
            comment="Output slot of the producing attempt; null for uploads",
        ),
        sa.CheckConstraint(
            "object_key !~ '^/' AND object_key !~ '(^|/)\\.\\.(/|$)' AND object_key !~ '^[A-Za-z]:'",
            name=op.f("ck_artifact_object_key_not_a_path"),
        ),
        sa.CheckConstraint(
            "sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_artifact_sha256_format")
        ),
        sa.CheckConstraint(
            "state <> 'PROMOTED' OR promoted_at IS NOT NULL",
            name=op.f("ck_artifact_promoted_has_timestamp"),
        ),
        sa.CheckConstraint(
            "state IN ('PENDING', 'VALIDATED', 'PROMOTED', 'INVALID')",
            name=op.f("ck_artifact_state_valid"),
        ),
        sa.CheckConstraint(
            "state NOT IN ('VALIDATED', 'PROMOTED') OR (sha256 IS NOT NULL AND size_bytes IS NOT NULL)",
            name=op.f("ck_artifact_validated_has_integrity"),
        ),
        sa.CheckConstraint(
            "size_bytes IS NULL OR size_bytes >= 0", name=op.f("ck_artifact_size_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["produced_by_attempt_id"],
            ["task_attempt.id"],
            name=op.f("fk_artifact_produced_by_attempt_id_task_attempt"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_artifact")),
        sa.UniqueConstraint(
            "storage_provider", "object_key", name=op.f("uq_artifact_storage_provider_object_key")
        ),
    )
    op.create_index(
        "ix_artifact_pending",
        "artifact",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("state = 'PENDING'"),
    )
    op.create_index("ix_artifact_sha256", "artifact", ["sha256"], unique=False)
    op.create_index(
        "uq_artifact_attempt_output_slot",
        "artifact",
        ["produced_by_attempt_id", "output_slot"],
        unique=True,
        postgresql_where=sa.text("output_slot IS NOT NULL AND state <> 'INVALID'"),
    )
    op.create_table(
        "dispatch_outbox",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("task_id", sa.UUID(), nullable=False),
        sa.Column("attempt_id", sa.UUID(), nullable=False),
        sa.Column(
            "message",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="dispatch-message contract",
        ),
        sa.Column(
            "queue",
            sa.Text(),
            server_default=sa.text("'dispatch'"),
            nullable=False,
            comment="Dramatiq queue of the node that owns the selected worker",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("publish_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["task_attempt.id"],
            name=op.f("fk_dispatch_outbox_attempt_id_task_attempt"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["task_instance.id"], name=op.f("fk_dispatch_outbox_task_id_task_instance")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dispatch_outbox")),
        sa.UniqueConstraint("attempt_id", name=op.f("uq_dispatch_outbox_attempt_id")),
    )
    op.create_index(
        "ix_dispatch_outbox_unpublished",
        "dispatch_outbox",
        ["id"],
        unique=False,
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.create_table(
        "approval",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("workflow_instance_id", sa.UUID(), nullable=False),
        sa.Column("artifact_id", sa.UUID(), nullable=False),
        sa.Column("artifact_sha256", sa.Text(), nullable=False),
        sa.Column("destination", sa.Text(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column(
            "decided_by", sa.Text(), nullable=False, comment="OIDC sub of the person who decided"
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "qc_result_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="QC evidence at decision time",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "artifact_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_approval_artifact_sha256_format")
        ),
        sa.CheckConstraint(
            "decision IN ('APPROVED', 'REJECTED')", name=op.f("ck_approval_decision_valid")
        ),
        sa.CheckConstraint(
            "destination ~ '^[a-z][a-z0-9_-]{0,62}$'", name=op.f("ck_approval_destination_format")
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["artifact.id"], name=op.f("fk_approval_artifact_id_artifact")
        ),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id"],
            ["workflow_instance.id"],
            name=op.f("fk_approval_workflow_instance_id_workflow_instance"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval")),
        sa.UniqueConstraint(
            "id", "artifact_id", "destination", name=op.f("uq_approval_id_artifact_id_destination")
        ),
        comment="Owner decisions, append-only; the latest per artifact and destination governs",
    )
    op.create_index(
        op.f("ix_approval_artifact_id_destination_id"),
        "approval",
        ["artifact_id", "destination", "id"],
        unique=False,
    )
    op.create_table(
        "qc_result",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("task_id", sa.UUID(), nullable=False),
        sa.Column("attempt_id", sa.UUID(), nullable=False),
        sa.Column("report_artifact_id", sa.UUID(), nullable=False),
        sa.Column("subject_artifact_id", sa.UUID(), nullable=False),
        sa.Column("checker", sa.Text(), nullable=False),
        sa.Column("checker_version", sa.Text(), nullable=False),
        sa.Column("verdict", sa.Text(), nullable=False),
        sa.Column("findings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("verdict IN ('PASS', 'FAIL')", name=op.f("ck_qc_result_verdict_valid")),
        sa.ForeignKeyConstraint(
            ["attempt_id"], ["task_attempt.id"], name=op.f("fk_qc_result_attempt_id_task_attempt")
        ),
        sa.ForeignKeyConstraint(
            ["report_artifact_id"],
            ["artifact.id"],
            name=op.f("fk_qc_result_report_artifact_id_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["subject_artifact_id"],
            ["artifact.id"],
            name=op.f("fk_qc_result_subject_artifact_id_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["task_instance.id"], name=op.f("fk_qc_result_task_id_task_instance")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_qc_result")),
        sa.UniqueConstraint("report_artifact_id", name=op.f("uq_qc_result_report_artifact_id")),
        comment="One row per accepted QC report. Immutable",
    )
    op.create_index(
        op.f("ix_qc_result_subject_artifact_id"), "qc_result", ["subject_artifact_id"], unique=False
    )
    op.create_index(op.f("ix_qc_result_task_id"), "qc_result", ["task_id"], unique=False)
    op.create_table(
        "task_artifact",
        sa.Column("task_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("artifact_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('input', 'output', 'checkpoint')", name=op.f("ck_task_artifact_role_valid")
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["artifact.id"], name=op.f("fk_task_artifact_artifact_id_artifact")
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["task_instance.id"], name=op.f("fk_task_artifact_task_id_task_instance")
        ),
        sa.PrimaryKeyConstraint("task_id", "role", "name", name=op.f("pk_task_artifact")),
    )
    op.create_index(
        op.f("ix_task_artifact_artifact_id"), "task_artifact", ["artifact_id"], unique=False
    )
    op.create_table(
        "publication",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("approval_id", sa.BigInteger(), nullable=False),
        sa.Column("artifact_id", sa.UUID(), nullable=False),
        sa.Column("destination", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["approval_id", "artifact_id", "destination"],
            ["approval.id", "approval.artifact_id", "approval.destination"],
            name=op.f("fk_publication_approval_id_artifact_id_destination_approval"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_publication")),
        sa.UniqueConstraint(
            "artifact_id", "destination", name=op.f("uq_publication_artifact_id_destination")
        ),
        comment="Publishing handoffs. A trigger refuses one without a governing approval",
    )
    op.create_table(
        "publication_attempt",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("publication_id", sa.UUID(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "remote_id", sa.Text(), nullable=True, comment="The platform's ID of the uploaded video"
        ),
        sa.Column("remote_url", sa.Text(), nullable=True),
        sa.Column(
            "error_code", sa.Text(), nullable=True, comment="Stable code of the last failure"
        ),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "thumbnail_state",
            sa.Text(),
            nullable=True,
            comment="NULL when the handoff has no thumbnail",
        ),
        sa.Column("thumbnail_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("thumbnail_next_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "thumbnail_error",
            sa.Text(),
            nullable=True,
            comment="Stable code of the last thumbnail failure",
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
        sa.CheckConstraint(
            "(state = 'PUBLISHED') = (remote_id IS NOT NULL)",
            name=op.f("ck_publication_attempt_remote_id_iff_published"),
        ),
        sa.CheckConstraint(
            "state IN ('UPLOADING', 'RETRY_WAIT', 'PUBLISHED', 'FAILED')",
            name=op.f("ck_publication_attempt_state_valid"),
        ),
        sa.CheckConstraint(
            "thumbnail_state IS NULL OR thumbnail_state IN ('PENDING', 'SET', 'FAILED')",
            name=op.f("ck_publication_attempt_thumbnail_state_valid"),
        ),
        sa.CheckConstraint("attempts >= 1", name=op.f("ck_publication_attempt_attempts_positive")),
        sa.ForeignKeyConstraint(
            ["publication_id"],
            ["publication.id"],
            name=op.f("fk_publication_attempt_publication_id_publication"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_publication_attempt")),
        sa.UniqueConstraint("publication_id", name=op.f("uq_publication_attempt_publication_id")),
        comment="How far the upload of one handoff got. One row per handoff; the handoff is immutable",
    )
    op.create_table(
        "publication_plan",
        sa.Column("publication_id", sa.UUID(), nullable=False),
        sa.Column(
            "overrides",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
            comment="What the owner edited at handoff; wins over the handoff and the defaults",
        ),
        sa.Column(
            "publish_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the platform should publish",
        ),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "jsonb_typeof(overrides) = 'object'", name=op.f("ck_publication_plan_overrides_object")
        ),
        sa.ForeignKeyConstraint(
            ["publication_id"],
            ["publication.id"],
            name=op.f("fk_publication_plan_publication_id_publication"),
        ),
        sa.PrimaryKeyConstraint("publication_id", name=op.f("pk_publication_plan")),
        comment="How the owner wants one handoff published. Written with the handoff",
    )

    # Foreign keys that close reference cycles, added once both tables exist.
    op.create_foreign_key(
        op.f("fk_workflow_definition_active_version_id_workflow_definition_version"),
        "workflow_definition",
        "workflow_definition_version",
        ["active_version_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_task_instance_current_attempt_id_task_attempt"),
        "task_instance",
        "task_attempt",
        ["current_attempt_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_task_attempt_checkpoint_artifact_id_artifact"),
        "task_attempt",
        "artifact",
        ["checkpoint_artifact_id"],
        ["id"],
    )

    for statement in TRIGGERS:
        op.execute(statement)


# Rules that columns and constraints cannot express. Each violation raises
# SQLSTATE 23000 with a message starting with "ve.", which the application maps
# to a stable error code.
TRIGGERS = [
    """
    CREATE FUNCTION ve_reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION USING ERRCODE = '23000', MESSAGE = TG_ARGV[0];
    END
    $$
    """,
    """
    CREATE FUNCTION ve_reject_instance_repin() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF NEW.workflow_id IS DISTINCT FROM OLD.workflow_id
           OR NEW.definition_version_id IS DISTINCT FROM OLD.definition_version_id
           OR NEW.normalized_schema_version IS DISTINCT FROM OLD.normalized_schema_version
           OR NEW.chain_fingerprint IS DISTINCT FROM OLD.chain_fingerprint THEN
            RAISE EXCEPTION USING ERRCODE = '23000',
                MESSAGE = 've.instance_pinned: a workflow instance keeps its definition version';
        END IF;
        RETURN NEW;
    END
    $$
    """,
    # Published versions are immutable and retained indefinitely (lifecycle decision, section 2).
    """
    CREATE TRIGGER workflow_definition_version_immutable
    BEFORE UPDATE OR DELETE ON workflow_definition_version
    FOR EACH ROW EXECUTE FUNCTION ve_reject_change('ve.version_immutable: published versions cannot change or be deleted')
    """,
    """
    CREATE TRIGGER workflow_definition_version_no_truncate
    BEFORE TRUNCATE ON workflow_definition_version
    FOR EACH STATEMENT EXECUTE FUNCTION ve_reject_change('ve.version_immutable: published versions cannot be truncated')
    """,
    # Derived rows are rebuilt by delete and insert, never edited in place.
    """
    CREATE TRIGGER workflow_definition_normalization_no_update
    BEFORE UPDATE ON workflow_definition_normalization
    FOR EACH ROW EXECUTE FUNCTION ve_reject_change('ve.derived_immutable: normalized definitions are rebuilt, not edited')
    """,
    """
    CREATE TRIGGER workflow_version_node_no_update
    BEFORE UPDATE ON workflow_version_node
    FOR EACH ROW EXECUTE FUNCTION ve_reject_change('ve.derived_immutable: projections are rebuilt, not edited')
    """,
    """
    CREATE TRIGGER workflow_version_edge_no_update
    BEFORE UPDATE ON workflow_version_edge
    FOR EACH ROW EXECUTE FUNCTION ve_reject_change('ve.derived_immutable: projections are rebuilt, not edited')
    """,
    # Audit history is append-only.
    """
    CREATE TRIGGER audit_event_append_only
    BEFORE UPDATE OR DELETE ON audit_event
    FOR EACH ROW EXECUTE FUNCTION ve_reject_change('ve.audit_append_only: audit events cannot change or be deleted')
    """,
    """
    CREATE TRIGGER audit_event_no_truncate
    BEFORE TRUNCATE ON audit_event
    FOR EACH STATEMENT EXECUTE FUNCTION ve_reject_change('ve.audit_append_only: audit events cannot be truncated')
    """,
    # Workflow instances stay pinned to their definition version.
    """
    CREATE TRIGGER workflow_instance_pinned
    BEFORE UPDATE ON workflow_instance
    FOR EACH ROW EXECUTE FUNCTION ve_reject_instance_repin()
    """,
    # Accepted intake records are the history of what was imported and under which decision.
    """
    CREATE TRIGGER intake_record_immutable
    BEFORE UPDATE OR DELETE ON intake_record
    FOR EACH ROW EXECUTE FUNCTION ve_reject_change('ve.intake_immutable: intake records cannot change or be deleted')
    """,
    """
    CREATE TRIGGER intake_record_no_truncate
    BEFORE TRUNCATE ON intake_record
    FOR EACH STATEMENT EXECUTE FUNCTION ve_reject_change('ve.intake_immutable: intake records cannot be truncated')
    """,
    # The gate lives in the database too, so no code path can publish without an approval. The
    # advisory lock serializes decisions and handoffs of one artifact and destination; the
    # application takes the same lock (ve_orchestrator.publication).
    """
    CREATE FUNCTION ve_require_approval() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
        latest record;
    BEGIN
        PERFORM pg_advisory_xact_lock(hashtextextended(
            'publication:' || NEW.artifact_id::text || ':' || NEW.destination, 0));
        SELECT id, decision INTO latest FROM approval
        WHERE artifact_id = NEW.artifact_id AND destination = NEW.destination
        ORDER BY id DESC LIMIT 1;
        IF latest.id IS DISTINCT FROM NEW.approval_id
           OR latest.decision IS DISTINCT FROM 'APPROVED' THEN
            RAISE EXCEPTION USING ERRCODE = '23000',
                MESSAGE = 've.publication_not_approved: the governing decision is not an approval';
        END IF;
        RETURN NEW;
    END
    $$
    """,
    """
    CREATE FUNCTION ve_reject_late_decision() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        PERFORM pg_advisory_xact_lock(hashtextextended(
            'publication:' || NEW.artifact_id::text || ':' || NEW.destination, 0));
        IF EXISTS (SELECT 1 FROM publication
                   WHERE artifact_id = NEW.artifact_id AND destination = NEW.destination) THEN
            RAISE EXCEPTION USING ERRCODE = '23000',
                MESSAGE = 've.approval_after_handoff: the artifact was already handed off';
        END IF;
        RETURN NEW;
    END
    $$
    """,
    """
    CREATE TRIGGER publication_requires_approval
    BEFORE INSERT ON publication
    FOR EACH ROW EXECUTE FUNCTION ve_require_approval()
    """,
    """
    CREATE TRIGGER approval_before_handoff
    BEFORE INSERT ON approval
    FOR EACH ROW EXECUTE FUNCTION ve_reject_late_decision()
    """,
    *(
        statement
        for table in ("qc_result", "approval", "publication")
        for statement in (
            f"""
            CREATE TRIGGER {table}_immutable
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION ve_reject_change(
                've.{table}_immutable: rows cannot change or be deleted')
            """,
            f"""
            CREATE TRIGGER {table}_no_truncate
            BEFORE TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION ve_reject_change(
                've.{table}_immutable: the table cannot be truncated')
            """,
        )
    ),
]


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only.")
