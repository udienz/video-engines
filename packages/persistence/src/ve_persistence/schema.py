"""PostgreSQL schema (SQLAlchemy Core) for the Video Engines control plane.

This module is the source for Alembic autogenerate. Every change here needs a
migration in ``ve_persistence/migrations/versions``; CI fails when the two
differ. Rules that columns and constraints cannot express (immutability,
append-only audit, instance pinning) are database triggers created in the
migrations. The table design is documented in docs/architecture/data-model.md.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=NAMING_CONVENTION)

SHA256_CHECK = "~ '^[0-9a-f]{64}$'"
IDENTIFIER_CHECK = "~ '^[a-z][a-z0-9_-]{0,62}$'"

WORKFLOW_INSTANCE_STATES = (
    "PENDING",
    "RUNNING",
    "BLOCKED",
    "CANCEL_REQUESTED",
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
)
TASK_STATES = (
    "PENDING",
    "READY",
    "DISPATCHED",
    "CLAIMED",
    "RUNNING",
    "RETRY_WAIT",
    "CANCEL_REQUESTED",
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
    "HOLD",
)
ATTEMPT_STATES = (
    "DISPATCHED",
    "CLAIMED",
    "RUNNING",
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
    "TIMED_OUT",
    "FENCED",
)
FAILURE_CLASSES = ("transient", "fatal", "unknown")
NODE_STATES = ("ONLINE", "OFFLINE", "MAINTENANCE", "DISABLED")
WORKER_STATES = ("REGISTERED", "ONLINE", "DRAINING", "OFFLINE", "DISABLED")
CAPABILITY_STATUSES = ("advertised", "validated", "revoked")
ARTIFACT_STATES = ("PENDING", "VALIDATED", "PROMOTED", "INVALID", "QUARANTINED")
ARTIFACT_ROLES = ("input", "output", "checkpoint")
ACTOR_TYPES = ("user", "system", "worker")
AUTH_USER_KINDS = ("oidc", "local")
AUTH_USER_STATUSES = ("active", "disabled", "archived")
AUTH_ROLES = ("owner", "operator", "viewer", "test")
AUTH_SESSION_METHODS = ("oidc", "password")


FOOTAGE_REQUEST_STATES = (
    "pending",
    "running",
    "searched",
    "downloading",
    "done",
    "partial",
    "failed",
)
FOOTAGE_PROVIDERS = ("pexels", "pixabay")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _uuid_pk() -> Column[object]:
    return Column(
        "id", UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )


def _created_at() -> Column[object]:
    return Column(
        "created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


def _updated_at() -> Column[object]:
    return Column(
        "updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


# --- Workflow definitions ---------------------------------------------------

workflow_definition = Table(
    "workflow_definition",
    metadata,
    _uuid_pk(),
    Column("key", Text, nullable=False, unique=True),
    Column("display_name", Text, nullable=False),
    Column("description", Text),
    Column("owner_subject", Text, nullable=False, comment="OIDC sub of the owning principal"),
    Column(
        "active_version_id",
        UUID(as_uuid=True),
        ForeignKey("workflow_definition_version.id", use_alter=True),
        comment="Version used for new instances; changes only by publish or rollback",
    ),
    _created_at(),
    _updated_at(),
    CheckConstraint(f"key {IDENTIFIER_CHECK}", name="key_format"),
)

workflow_draft = Table(
    "workflow_draft",
    metadata,
    Column(
        "workflow_id",
        UUID(as_uuid=True),
        ForeignKey("workflow_definition.id"),
        primary_key=True,
        comment="Primary key enforces at most one mutable draft per workflow",
    ),
    Column("revision", BigInteger, nullable=False, server_default=text("1")),
    Column("schema_version", Integer, nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("updated_by", Text, nullable=False),
    _created_at(),
    _updated_at(),
    CheckConstraint("revision >= 1", name="revision_positive"),
)

workflow_definition_version = Table(
    "workflow_definition_version",
    metadata,
    _uuid_pk(),
    Column("workflow_id", UUID(as_uuid=True), ForeignKey("workflow_definition.id"), nullable=False),
    Column("version_number", Integer, nullable=False),
    Column("schema_version", Integer, nullable=False),
    Column("payload", JSONB, nullable=False, comment="Canonical definition; immutable"),
    Column("payload_sha256", Text, nullable=False),
    Column("validator_version", Text, nullable=False),
    Column("published_by", Text, nullable=False),
    Column("published_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("workflow_id", "version_number"),
    CheckConstraint("version_number >= 1", name="version_number_positive"),
    CheckConstraint("schema_version >= 1", name="schema_version_positive"),
    CheckConstraint(f"payload_sha256 {SHA256_CHECK}", name="payload_sha256_format"),
)

workflow_version_projection = Table(
    "workflow_version_projection",
    metadata,
    Column(
        "definition_version_id",
        UUID(as_uuid=True),
        ForeignKey("workflow_definition_version.id"),
        primary_key=True,
    ),
    Column("projection_version", Integer, nullable=False),
    Column("source_payload_sha256", Text, nullable=False),
    Column("node_count", Integer, nullable=False),
    Column("edge_count", Integer, nullable=False),
    Column("content_sha256", Text, nullable=False),
    Column("built_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint(f"source_payload_sha256 {SHA256_CHECK}", name="source_sha256_format"),
    CheckConstraint(f"content_sha256 {SHA256_CHECK}", name="content_sha256_format"),
    CheckConstraint("node_count >= 1 AND edge_count >= 0", name="counts_valid"),
    comment="Projection metadata used for drift detection",
)

workflow_version_node = Table(
    "workflow_version_node",
    metadata,
    Column(
        "definition_version_id",
        UUID(as_uuid=True),
        ForeignKey("workflow_definition_version.id"),
        nullable=False,
    ),
    Column("node_id", Text, nullable=False),
    Column("task_type", Text, nullable=False),
    Column("task_class", Text, nullable=False),
    Column("spec", JSONB, nullable=False),
    PrimaryKeyConstraint("definition_version_id", "node_id"),
)

workflow_version_edge = Table(
    "workflow_version_edge",
    metadata,
    Column("definition_version_id", UUID(as_uuid=True), nullable=False),
    Column("edge_id", Text, nullable=False),
    Column("source_node_id", Text, nullable=False),
    Column("target_node_id", Text, nullable=False),
    Column("artifact_contracts", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    PrimaryKeyConstraint("definition_version_id", "edge_id"),
    ForeignKeyConstraint(
        ["definition_version_id", "source_node_id"],
        ["workflow_version_node.definition_version_id", "workflow_version_node.node_id"],
    ),
    ForeignKeyConstraint(
        ["definition_version_id", "target_node_id"],
        ["workflow_version_node.definition_version_id", "workflow_version_node.node_id"],
    ),
    CheckConstraint("source_node_id <> target_node_id", name="no_self_loop"),
    Index(None, "definition_version_id", "target_node_id"),
)

workflow_definition_normalization = Table(
    "workflow_definition_normalization",
    metadata,
    _uuid_pk(),
    Column(
        "definition_version_id",
        UUID(as_uuid=True),
        ForeignKey("workflow_definition_version.id"),
        nullable=False,
    ),
    Column("target_schema_version", Integer, nullable=False),
    Column("chain_fingerprint", Text, nullable=False),
    Column("source_payload_sha256", Text, nullable=False),
    Column("normalized_payload", JSONB, nullable=False),
    Column("normalized_sha256", Text, nullable=False),
    _created_at(),
    UniqueConstraint("definition_version_id", "target_schema_version", "chain_fingerprint"),
    CheckConstraint(f"source_payload_sha256 {SHA256_CHECK}", name="source_sha256_format"),
    CheckConstraint(f"normalized_sha256 {SHA256_CHECK}", name="normalized_sha256_format"),
    CheckConstraint(f"chain_fingerprint {SHA256_CHECK}", name="chain_fingerprint_format"),
    comment="Derived cache; rows are never updated, only discarded and rebuilt",
)

# --- Workflow and task instances ---------------------------------------------

workflow_instance = Table(
    "workflow_instance",
    metadata,
    _uuid_pk(),
    Column("workflow_id", UUID(as_uuid=True), ForeignKey("workflow_definition.id"), nullable=False),
    Column(
        "definition_version_id",
        UUID(as_uuid=True),
        ForeignKey("workflow_definition_version.id"),
        nullable=False,
        comment="Pinned at creation; never changes",
    ),
    Column("normalized_schema_version", Integer, nullable=False),
    Column("chain_fingerprint", Text, nullable=False),
    Column("state", Text, nullable=False, server_default=text("'PENDING'")),
    Column("state_reason_code", Text),
    Column("priority", Integer, nullable=False, server_default=text("0")),
    Column("request", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("created_by", Text, nullable=False),
    _created_at(),
    _updated_at(),
    Column("completed_at", DateTime(timezone=True)),
    Column(
        "superseded_at",
        DateTime(timezone=True),
        comment="Set when a later accepted package revision of the same Video won",
    ),
    Column(
        "superseded_by_instance_id",
        UUID(as_uuid=True),
        ForeignKey(
            "workflow_instance.id",
            use_alter=True,
            name="fk_workflow_instance_superseded_by_instance_id_workflow_instance",
        ),
        comment="The active production of that later revision",
    ),
    UniqueConstraint("id", "definition_version_id"),
    CheckConstraint(_in("state", WORKFLOW_INSTANCE_STATES), name="state_valid"),
    CheckConstraint(
        "(superseded_at IS NULL) = (superseded_by_instance_id IS NULL)",
        name="superseded_pair_valid",
    ),
    CheckConstraint(f"chain_fingerprint {SHA256_CHECK}", name="chain_fingerprint_format"),
    Index(None, "definition_version_id", "state"),
    Index(None, "state", "created_at"),
)

task_instance = Table(
    "task_instance",
    metadata,
    _uuid_pk(),
    Column("workflow_instance_id", UUID(as_uuid=True), nullable=False),
    Column("definition_version_id", UUID(as_uuid=True), nullable=False),
    Column("node_id", Text, nullable=False),
    Column("task_class", Text, nullable=False),
    Column("state", Text, nullable=False, server_default=text("'PENDING'")),
    Column("state_reason_code", Text),
    Column(
        "state_changed_at", DateTime(timezone=True), nullable=False, server_default=text("now()")
    ),
    Column("priority", Integer, nullable=False, server_default=text("0")),
    Column("ready_at", DateTime(timezone=True), comment="Eligible since; basis for aging"),
    Column("next_eligible_at", DateTime(timezone=True), comment="End of retry backoff"),
    Column("attempt_count", Integer, nullable=False, server_default=text("0")),
    Column(
        "generation", BigInteger, nullable=False, server_default=text("0"), comment="Fencing token"
    ),
    Column(
        "current_attempt_id",
        UUID(as_uuid=True),
        ForeignKey("task_attempt.id", use_alter=True),
    ),
    Column("timeout_seconds", Integer),
    Column("phase", Text),
    Column("progress_percent", Numeric(5, 2)),
    Column("progress_updated_at", DateTime(timezone=True)),
    Column("cancel_requested_at", DateTime(timezone=True)),
    Column("cancel_requested_by", Text),
    _created_at(),
    _updated_at(),
    UniqueConstraint("workflow_instance_id", "node_id"),
    ForeignKeyConstraint(
        ["workflow_instance_id", "definition_version_id"],
        ["workflow_instance.id", "workflow_instance.definition_version_id"],
    ),
    ForeignKeyConstraint(
        ["definition_version_id", "node_id"],
        ["workflow_version_node.definition_version_id", "workflow_version_node.node_id"],
        # Deferrable so a projection rebuild can delete and re-insert nodes that
        # tasks reference, inside one transaction (SET CONSTRAINTS ... DEFERRED).
        deferrable=True,
        initially="IMMEDIATE",
    ),
    CheckConstraint(_in("state", TASK_STATES), name="state_valid"),
    CheckConstraint("attempt_count >= 0 AND generation >= 0", name="counters_valid"),
    CheckConstraint("timeout_seconds IS NULL OR timeout_seconds > 0", name="timeout_positive"),
    CheckConstraint(
        "progress_percent IS NULL OR (progress_percent >= 0 AND progress_percent <= 100)",
        name="progress_range",
    ),
    Index(None, "state", "priority", "ready_at"),
    Index(None, "workflow_instance_id", "state"),
)

task_dependency = Table(
    "task_dependency",
    metadata,
    Column(
        "workflow_instance_id",
        UUID(as_uuid=True),
        ForeignKey("workflow_instance.id"),
        nullable=False,
    ),
    Column(
        "predecessor_task_id", UUID(as_uuid=True), ForeignKey("task_instance.id"), nullable=False
    ),
    Column("successor_task_id", UUID(as_uuid=True), ForeignKey("task_instance.id"), nullable=False),
    Column("edge_id", Text, nullable=False),
    Column("required_artifacts", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("satisfied_at", DateTime(timezone=True)),
    PrimaryKeyConstraint("successor_task_id", "edge_id"),
    CheckConstraint("predecessor_task_id <> successor_task_id", name="no_self_dependency"),
    Index(None, "predecessor_task_id"),
    Index(None, "workflow_instance_id"),
)

# --- Execution: nodes, workers, attempts, dispatch ---------------------------

node = Table(
    "node",
    metadata,
    _uuid_pk(),
    Column("name", Text, nullable=False, unique=True),
    Column("state", Text, nullable=False, server_default=text("'OFFLINE'")),
    Column("hardware", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("last_seen_at", DateTime(timezone=True)),
    _created_at(),
    _updated_at(),
    CheckConstraint(_in("state", NODE_STATES), name="state_valid"),
)

worker = Table(
    "worker",
    metadata,
    _uuid_pk(),
    Column("node_id", UUID(as_uuid=True), ForeignKey("node.id"), nullable=False),
    Column("name", Text, nullable=False),
    Column("state", Text, nullable=False, server_default=text("'REGISTERED'")),
    Column("max_concurrency", Integer, nullable=False),
    Column("runtime", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("last_heartbeat_at", DateTime(timezone=True)),
    Column("telemetry", JSONB),
    Column("telemetry_at", DateTime(timezone=True)),
    _created_at(),
    _updated_at(),
    UniqueConstraint("node_id", "name"),
    CheckConstraint(_in("state", WORKER_STATES), name="state_valid"),
    CheckConstraint("max_concurrency >= 1", name="max_concurrency_positive"),
)

worker_capability = Table(
    "worker_capability",
    metadata,
    Column("worker_id", UUID(as_uuid=True), ForeignKey("worker.id"), nullable=False),
    Column("capability", Text, nullable=False),
    Column("capability_version", Text),
    Column("status", Text, nullable=False),
    Column("validated_at", DateTime(timezone=True)),
    Column("details", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    PrimaryKeyConstraint("worker_id", "capability"),
    CheckConstraint(_in("status", CAPABILITY_STATUSES), name="status_valid"),
    CheckConstraint(
        "status <> 'validated' OR validated_at IS NOT NULL", name="validated_has_timestamp"
    ),
    Index(None, "capability", "status"),
)

worker_credential = Table(
    "worker_credential",
    metadata,
    _uuid_pk(),
    Column("worker_id", UUID(as_uuid=True), ForeignKey("worker.id"), nullable=False),
    Column("token_sha256", Text, nullable=False, comment="SHA-256 of the token; never the token"),
    _created_at(),
    Column("revoked_at", DateTime(timezone=True)),
    UniqueConstraint("token_sha256"),
    CheckConstraint("token_sha256 " + SHA256_CHECK, name="token_sha256_format"),
    Index(None, "worker_id"),
)

task_attempt = Table(
    "task_attempt",
    metadata,
    _uuid_pk(),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task_instance.id"), nullable=False),
    Column("attempt_number", Integer, nullable=False),
    Column("generation", BigInteger, nullable=False),
    Column("state", Text, nullable=False, server_default=text("'DISPATCHED'")),
    Column("worker_id", UUID(as_uuid=True), ForeignKey("worker.id")),
    Column("lease_expires_at", DateTime(timezone=True)),
    Column("last_heartbeat_at", DateTime(timezone=True)),
    Column("claimed_at", DateTime(timezone=True)),
    Column("started_at", DateTime(timezone=True)),
    Column("deadline_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    Column("failure_class", Text),
    Column("failure_reason_code", Text),
    Column("failure_detail", JSONB),
    Column("checkpoint_artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id", use_alter=True)),
    Column("placement", JSONB, comment="Candidate set, ranking factors, rejection reasons"),
    Column("execution", JSONB, comment="Adapter versions, acceleration mode actually used"),
    _created_at(),
    UniqueConstraint("task_id", "attempt_number"),
    UniqueConstraint("task_id", "generation"),
    CheckConstraint(_in("state", ATTEMPT_STATES), name="state_valid"),
    CheckConstraint(
        "failure_class IS NULL OR " + _in("failure_class", FAILURE_CLASSES),
        name="failure_class_valid",
    ),
    CheckConstraint("attempt_number >= 1 AND generation >= 1", name="counters_positive"),
    Index(None, "state", "lease_expires_at"),
    Index(None, "worker_id", "state"),
)

dispatch_outbox = Table(
    "dispatch_outbox",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task_instance.id"), nullable=False),
    Column("attempt_id", UUID(as_uuid=True), ForeignKey("task_attempt.id"), nullable=False),
    Column("message", JSONB, nullable=False, comment="dispatch-message contract"),
    Column(
        "queue",
        Text,
        nullable=False,
        server_default=text("'dispatch'"),
        comment="Dramatiq queue of the node that owns the selected worker",
    ),
    _created_at(),
    Column("published_at", DateTime(timezone=True)),
    Column("publish_attempts", Integer, nullable=False, server_default=text("0")),
    Column("last_error_code", Text),
    UniqueConstraint("attempt_id"),
    Index("ix_dispatch_outbox_unpublished", "id", postgresql_where=text("published_at IS NULL")),
)

# --- Artifacts -----------------------------------------------------------------

artifact = Table(
    "artifact",
    metadata,
    _uuid_pk(),
    Column("artifact_type", Text, nullable=False),
    Column("media_type", Text),
    Column("state", Text, nullable=False, server_default=text("'PENDING'")),
    Column("storage_provider", Text, nullable=False),
    Column("object_key", Text, nullable=False, comment="Provider-neutral key, never a host path"),
    Column("size_bytes", BigInteger),
    Column("sha256", Text),
    Column("produced_by_attempt_id", UUID(as_uuid=True), ForeignKey("task_attempt.id")),
    Column("provenance", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("rights", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    _created_at(),
    Column("promoted_at", DateTime(timezone=True)),
    Column("output_slot", Text, comment="Output slot of the producing attempt; null for uploads"),
    UniqueConstraint("storage_provider", "object_key"),
    # One live artifact per output slot of an attempt, so a repeated handoff cannot fork it.
    Index(
        "uq_artifact_attempt_output_slot",
        "produced_by_attempt_id",
        "output_slot",
        unique=True,
        postgresql_where=text("output_slot IS NOT NULL AND state <> 'INVALID'"),
    ),
    # The maintenance loop looks only at unfinished promotions.
    Index("ix_artifact_pending", "created_at", postgresql_where=text("state = 'PENDING'")),
    Index("ix_artifact_sha256", "sha256"),
    CheckConstraint(_in("state", ARTIFACT_STATES), name="state_valid"),
    CheckConstraint(
        "object_key !~ '^/' AND object_key !~ '(^|/)\\.\\.(/|$)' AND object_key !~ '^[A-Za-z]:'",
        name="object_key_not_a_path",
    ),
    CheckConstraint("sha256 IS NULL OR sha256 " + SHA256_CHECK, name="sha256_format"),
    CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="size_non_negative"),
    CheckConstraint(
        "state NOT IN ('VALIDATED', 'PROMOTED') OR (sha256 IS NOT NULL AND size_bytes IS NOT NULL)",
        name="validated_has_integrity",
    ),
    CheckConstraint(
        "state <> 'PROMOTED' OR promoted_at IS NOT NULL", name="promoted_has_timestamp"
    ),
)

task_artifact = Table(
    "task_artifact",
    metadata,
    Column("task_id", UUID(as_uuid=True), ForeignKey("task_instance.id"), nullable=False),
    Column("role", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    _created_at(),
    PrimaryKeyConstraint("task_id", "role", "name"),
    CheckConstraint(_in("role", ARTIFACT_ROLES), name="role_valid"),
    Index(None, "artifact_id"),
)

# --- Notifications -------------------------------------------------------------

notification = Table(
    "notification",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("kind", Text, nullable=False),
    Column("dedupe_key", Text, nullable=False, comment="One notification per key"),
    Column("payload", JSONB, nullable=False),
    _created_at(),
    Column(
        "next_attempt_at", DateTime(timezone=True), nullable=False, server_default=text("now()")
    ),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    Column("last_error_code", Text),
    Column("sent_at", DateTime(timezone=True)),
    UniqueConstraint("dedupe_key"),
    CheckConstraint("attempts >= 0", name="attempts_non_negative"),
    Index("ix_notification_pending", "next_attempt_at", postgresql_where=text("sent_at IS NULL")),
    comment="Written in the same transaction as the event; delivered by senders",
)

# --- Telegram interactive control (APO-02) -----------------------------------------
# A Telegram user is linked to an application user by a one-time code created in the dashboard.
# A Telegram action is a one-time, expiring capability bound to the notification, environment,
# action name and target generation; the Telegram callback carries only a random token whose
# SHA-256 is stored here.

TELEGRAM_ACTIONS = ("studio.task.retry", "task.retry")
TELEGRAM_ENTITY_TYPES = ("studio_task", "task")

telegram_identity = Table(
    "telegram_identity",
    metadata,
    Column("telegram_user_id", BigInteger, primary_key=True),
    Column(
        "subject",
        Text,
        ForeignKey("app_user.subject", ondelete="CASCADE"),
        nullable=False,
        comment="The application user this Telegram account acts for",
    ),
    Column("linked_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    comment="Authorized Telegram identities linked from the dashboard (APO-02)",
)

telegram_link_code = Table(
    "telegram_link_code",
    metadata,
    Column("code_sha256", Text, primary_key=True),
    Column(
        "subject",
        Text,
        ForeignKey("app_user.subject", ondelete="CASCADE"),
        nullable=False,
        comment="The user who created the code in the dashboard",
    ),
    _created_at(),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("used_at", DateTime(timezone=True)),
    CheckConstraint("code_sha256 " + SHA256_CHECK, name="code_sha256_format"),
    Index(None, "subject"),
    comment="One-time code the user sends to the bot as /link CODE; single use and short lived",
)

telegram_action = Table(
    "telegram_action",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column(
        "notification_id",
        BigInteger,
        ForeignKey("notification.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("action", Text, nullable=False),
    Column("entity_type", Text, nullable=False),
    Column("entity_id", Text, nullable=False),
    Column(
        "generation",
        BigInteger,
        nullable=False,
        comment="Fencing value of the target when the button was created",
    ),
    Column("environment", Text, nullable=False, comment="Deployment environment of the action"),
    Column("token_sha256", Text, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("used_at", DateTime(timezone=True)),
    Column("used_by", Text, comment="Subject of the linked user who used the action"),
    Column("result_code", Text),
    _created_at(),
    UniqueConstraint("notification_id", "action"),
    CheckConstraint("action IN ('studio.task.retry', 'task.retry')", name="action_valid"),
    CheckConstraint("entity_type IN ('studio_task', 'task')", name="entity_type_valid"),
    CheckConstraint("generation >= 0", name="generation_non_negative"),
    CheckConstraint("token_sha256 " + SHA256_CHECK, name="token_sha256_format"),
    CheckConstraint("environment <> ''", name="environment_not_empty"),
    CheckConstraint("(used_at IS NULL) = (used_by IS NULL)", name="used_pair_valid"),
    Index(None, "notification_id"),
    comment="One-time scoped Telegram decision token (APO-02)",
)

# --- Editorial intake -----------------------------------------------------------

submitter_credential = Table(
    "submitter_credential",
    metadata,
    _uuid_pk(),
    Column("name", Text, nullable=False, comment="Service that submits assets and packages"),
    Column("token_sha256", Text, nullable=False, comment="SHA-256 of the token; never the token"),
    _created_at(),
    Column("revoked_at", DateTime(timezone=True)),
    UniqueConstraint("token_sha256"),
    CheckConstraint(f"name {IDENTIFIER_CHECK}", name="name_format"),
    CheckConstraint("token_sha256 " + SHA256_CHECK, name="token_sha256_format"),
    Index(None, "name"),
)

intake_record = Table(
    "intake_record",
    metadata,
    _uuid_pk(),
    Column("package_id", Text, nullable=False),
    Column("package_revision", Text, nullable=False),
    Column(
        "content_sha256",
        Text,
        nullable=False,
        comment="Canonical hash of package and decision record; one revision has one content",
    ),
    Column("package", JSONB, nullable=False, comment="Editorial handoff document as received"),
    Column("decision_record", JSONB, nullable=False),
    Column("decision_id", Text, nullable=False),
    Column("assets", JSONB, nullable=False, comment="Verified artifact identities"),
    Column("warnings", JSONB, nullable=False, comment="Warnings returned with the acceptance"),
    Column(
        "submitter_credential_id",
        UUID(as_uuid=True),
        ForeignKey("submitter_credential.id"),
        nullable=False,
    ),
    Column("correlation_id", Text),
    Column(
        "render_fingerprint",
        Text,
        comment=(
            "SHA-256 of the render inputs; null for a package accepted before this column. "
            "Never rewritten (the table is immutable)"
        ),
    ),
    Column(
        "workflow_instance_id",
        UUID(as_uuid=True),
        ForeignKey("workflow_instance.id"),
        nullable=False,
    ),
    _created_at(),
    UniqueConstraint("package_id", "package_revision"),
    UniqueConstraint("decision_id"),
    UniqueConstraint("workflow_instance_id"),
    CheckConstraint(f"content_sha256 {SHA256_CHECK}", name="content_sha256_format"),
    CheckConstraint(
        f"render_fingerprint IS NULL OR render_fingerprint {SHA256_CHECK}",
        name="render_fingerprint_format",
    ),
    comment="Accepted packages only. Immutable: UPDATE, DELETE, and TRUNCATE are rejected",
)

# The publication metadata of an accepted revision can change until its handoff; the record itself
# cannot (trigger), so each change is a row here. The latest row overlays the package's metadata.
INTAKE_METADATA_FIELDS = (
    "description",
    "tags",
    "license",
    "embeddable",
    "public_stats_viewable",
    "contains_synthetic_media",
    "category_id",
    "localizations",
)

intake_metadata_update = Table(
    "intake_metadata_update",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("intake_record_id", UUID(as_uuid=True), ForeignKey("intake_record.id"), nullable=False),
    Column("metadata", JSONB, nullable=False, comment="The metadata fields of the resubmission"),
    Column("content_sha256", Text, nullable=False),
    Column("submitted_by", Text, nullable=False),
    _created_at(),
    Index(None, "intake_record_id", "id"),
    comment="Append-only changes to the publication metadata of an accepted package revision",
)

# --- Videos ------------------------------------------------------------------------
# The video behind a package (intake contract v2). A family is one episode; a video is one
# language, format, and edition of it. Written by intake only, never changed afterwards.

VIDEO_FORMATS = ("short", "long")

video_family = Table(
    "video_family",
    metadata,
    Column("family_id", Text, primary_key=True, comment="fam_<ULID>, opaque"),
    Column("family_slug", Text, nullable=False, comment="First segment of every video_id"),
    Column("topic_id", Text, nullable=False),
    Column("series_id", Text),
    Column("episode_number", Integer),
    _created_at(),
    UniqueConstraint("family_slug"),
    UniqueConstraint("series_id", "episode_number"),
    CheckConstraint("family_id ~ '^fam_[0-9A-HJKMNP-TV-Z]{26}$'", name="family_id_format"),
    CheckConstraint("(series_id IS NULL) = (episode_number IS NULL)", name="series_has_episode"),
    comment="One episode. Immutable: UPDATE, DELETE, and TRUNCATE are rejected",
)

video = Table(
    "video",
    metadata,
    Column("video_id", Text, primary_key=True, comment="<family_slug>_<lang>_<format>_<edition>"),
    Column("family_id", Text, ForeignKey("video_family.family_id"), nullable=False),
    Column("lang", Text, nullable=False, comment="Primary subtag of language; part of video_id"),
    Column("language", Text, nullable=False, comment="BCP 47, as the first package stated it"),
    Column("format", Text, nullable=False),
    Column("edition", Text, nullable=False),
    _created_at(),
    Column(
        "finalized_at",
        DateTime(timezone=True),
        comment="Set once, at the first upload to the brand's YouTube destination",
    ),
    Column("final_publication_id", UUID(as_uuid=True), ForeignKey("publication.id")),
    Column("final_package_revision", Text),
    UniqueConstraint("family_id", "lang", "format", "edition"),
    CheckConstraint(_in("format", VIDEO_FORMATS), name="format_valid"),
    CheckConstraint(
        "(finalized_at IS NULL) = (final_publication_id IS NULL) "
        "AND (finalized_at IS NULL) = (final_package_revision IS NULL)",
        name="finality_complete",
    ),
    comment=(
        "One language, format, and edition of an episode. Identity never changes; finality is "
        "set once (ve.video_final)"
    ),
)

VIDEO_ALIAS_KINDS = ("package_id", "deliverable_id")

video_alias = Table(
    "video_alias",
    metadata,
    Column("alias_kind", Text, nullable=False),
    Column(
        "alias_id", Text, nullable=False, comment="An ID editorial used before video_id existed"
    ),
    Column("video_id", Text, ForeignKey("video.video_id"), nullable=False),
    _created_at(),
    PrimaryKeyConstraint("alias_kind", "alias_id"),
    CheckConstraint(_in("alias_kind", VIDEO_ALIAS_KINDS), name="alias_kind_valid"),
    Index(None, "video_id"),
    comment="Old package and deliverable IDs that name a video. Immutable like video_family",
)

video_package = Table(
    "video_package",
    metadata,
    Column("package_id", Text, nullable=False),
    Column("package_revision", Text, nullable=False),
    Column("video_id", Text, ForeignKey("video.video_id"), nullable=False),
    Column("video_revision", Integer, nullable=False, comment="Content version; never goes down"),
    _created_at(),
    PrimaryKeyConstraint("package_id", "package_revision"),
    ForeignKeyConstraint(
        ["package_id", "package_revision"],
        ["intake_record.package_id", "intake_record.package_revision"],
    ),
    CheckConstraint("video_revision >= 1", name="video_revision_positive"),
    Index(None, "video_id", "video_revision"),
    comment="Which video an accepted package revision belongs to. Immutable like video_family",
)

# --- Inventory ---------------------------------------------------------------------
# A read-only register of every editorial package and its history, fed by two official
# producers. Nothing in the production path reads or writes these tables.

INVENTORY_PRODUCERS = ("video_editorial", "git_repository", "studio")
# The lifecycle of Video Editorial (docs/editorial-lifecycle.md), in lower case.
EDITORIAL_STATUSES = (
    "draft",
    "in_research",
    "in_review",
    "revision_required",
    "approved",
    "approved_for_handoff",
    "on_hold",
    "rejected",
    "superseded",
)
# One row per artifact of the editorial pipeline; a handoff is the last stage.
ARTIFACT_TYPES = ("topic", "research", "concept", "treatment", "deliverable", "handoff")

inventory_credential = Table(
    "inventory_credential",
    metadata,
    _uuid_pk(),
    Column("producer", Text, nullable=False, comment="The one producer this token speaks for"),
    Column("token_sha256", Text, nullable=False, comment="SHA-256 of the token; never the token"),
    _created_at(),
    Column("revoked_at", DateTime(timezone=True)),
    UniqueConstraint("token_sha256"),
    CheckConstraint(_in("producer", INVENTORY_PRODUCERS), name="producer_valid"),
    CheckConstraint("token_sha256 " + SHA256_CHECK, name="token_sha256_format"),
    Index(None, "producer"),
    comment="Separate from submitter_credential: an intake token is not an inventory token",
)

inventory_item = Table(
    "inventory_item",
    metadata,
    Column("package_id", Text, nullable=False),
    Column("package_revision", Text, nullable=False, comment="Compared as exact text"),
    Column(
        "artifact_type", Text, nullable=False, comment="Pipeline stage; set once, never changed"
    ),
    Column("topic_id", Text, comment="The Topic this artifact belongs to; set once when known"),
    Column(
        "video_id",
        Text,
        comment=(
            "The Video this artifact belongs to; set once when known. Not a foreign key: "
            "a producer may know the Video before intake does"
        ),
    ),
    Column("title", Text, comment="Written by video_editorial only"),
    Column(
        "title_observed_at",
        DateTime(timezone=True),
        comment="observed_at of the request that set the title; an older value is ignored",
    ),
    Column("editorial_status", Text, comment="Null until video_editorial reports one"),
    Column(
        "editorial_status_at",
        DateTime(timezone=True),
        comment="occurred_at of the event that set the status",
    ),
    Column("editorial_status_event_id", Text, comment="event_id of that event; breaks ties"),
    Column("editorial_synced_at", DateTime(timezone=True)),
    Column("repository", JSONB, comment="url, path, branch, commit; written by git_repository"),
    Column("repository_synced_at", DateTime(timezone=True)),
    Column(
        "repository_observed_at",
        DateTime(timezone=True),
        comment="observed_at of the request that set the repository; an older value is ignored",
    ),
    Column("created_by_producer", Text, nullable=False),
    _created_at(),
    PrimaryKeyConstraint("package_id", "package_revision"),
    CheckConstraint(
        f"editorial_status IS NULL OR {_in('editorial_status', EDITORIAL_STATUSES)}",
        name="editorial_status_valid",
    ),
    CheckConstraint(_in("created_by_producer", INVENTORY_PRODUCERS), name="created_by_valid"),
    CheckConstraint(_in("artifact_type", ARTIFACT_TYPES), name="artifact_type_valid"),
    Index(None, "video_id"),
    comment="One row per (package_id, package_revision); each field has one authoritative producer",
)

LABEL_KINDS = ("topic", "series", "family")

inventory_label = Table(
    "inventory_label",
    metadata,
    Column("kind", Text, nullable=False),
    Column("label_id", Text, nullable=False),
    Column("title", Text, nullable=False, comment="Written by video_editorial only"),
    Column(
        "observed_at",
        DateTime(timezone=True),
        nullable=False,
        comment="observed_at of the request that set the title; an older value is ignored",
    ),
    _created_at(),
    PrimaryKeyConstraint("kind", "label_id"),
    CheckConstraint(_in("kind", LABEL_KINDS), name="kind_valid"),
    comment="A readable title for a Topic, Series, or Family id; the id stays the key",
)

inventory_event = Table(
    "inventory_event",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("package_id", Text, nullable=False),
    Column("package_revision", Text, nullable=False),
    Column("producer", Text, nullable=False),
    Column("event_id", Text, nullable=False, comment="Chosen by the producer; stable on replay"),
    Column("kind", Text, nullable=False, comment="editorial.* or repository.*"),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("recorded_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("from_status", Text, comment="Item status when the event arrived"),
    Column("to_status", Text),
    Column(
        "late",
        Boolean,
        nullable=False,
        server_default=text("false"),
        comment="Older than the status already held; stored, but the item is unchanged",
    ),
    Column("payload_sha256", Text, nullable=False),
    Column("detail", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    ForeignKeyConstraint(
        ["package_id", "package_revision"],
        ["inventory_item.package_id", "inventory_item.package_revision"],
    ),
    UniqueConstraint("producer", "event_id"),
    CheckConstraint(_in("producer", INVENTORY_PRODUCERS), name="producer_valid"),
    CheckConstraint(
        "(producer IN ('video_editorial', 'studio') AND kind LIKE 'editorial.%') "
        "OR (producer = 'git_repository' AND kind LIKE 'repository.%')",
        name="kind_matches_producer",
    ),
    CheckConstraint(
        f"(from_status IS NULL OR {_in('from_status', EDITORIAL_STATUSES)}) "
        f"AND (to_status IS NULL OR {_in('to_status', EDITORIAL_STATUSES)})",
        name="status_valid",
    ),
    CheckConstraint("payload_sha256 " + SHA256_CHECK, name="payload_sha256_format"),
    Index(None, "package_id", "package_revision", "occurred_at"),
    comment="Append-only: UPDATE, DELETE, and TRUNCATE are rejected",
)

# --- Liveness ------------------------------------------------------------------

service_heartbeat = Table(
    "service_heartbeat",
    metadata,
    Column("service", Text, primary_key=True),
    Column("beat_at", DateTime(timezone=True), nullable=False),
    comment="The last completed pass of a background loop, for the owner's status view",
)

# --- Quality control, approval, and publishing handoff -------------------------

QC_VERDICTS = ("PASS", "FAIL")
APPROVAL_DECISIONS = ("APPROVED", "REJECTED", "AUTO_APPROVED")
AUTO_ACTOR = "system:automatic-private"
PUBLISHING_PLATFORMS = ("youtube", "instagram", "tiktok")
# Platforms whose login belongs to a shared account, not to each destination.
ACCOUNT_PLATFORMS = ("instagram", "tiktok")
# PROCESSING: the platform holds the bytes and nothing is public yet (ve_orchestrator.staged).
# UNCERTAIN: the bytes may have arrived; only the owner moves it on (ve_orchestrator.publishing).
PUBLICATION_ATTEMPT_STATES = (
    "UPLOADING",
    "PROCESSING",
    "RETRY_WAIT",
    "PUBLISHED",
    "FAILED",
    "UNCERTAIN",
)

qc_result = Table(
    "qc_result",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("task_id", UUID(as_uuid=True), ForeignKey("task_instance.id"), nullable=False),
    Column("attempt_id", UUID(as_uuid=True), ForeignKey("task_attempt.id"), nullable=False),
    Column("report_artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("subject_artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("checker", Text, nullable=False),
    Column("checker_version", Text, nullable=False),
    Column("verdict", Text, nullable=False),
    Column("findings", JSONB, nullable=False),
    _created_at(),
    UniqueConstraint("report_artifact_id"),
    CheckConstraint(_in("verdict", QC_VERDICTS), name="verdict_valid"),
    Index(None, "subject_artifact_id"),
    Index(None, "task_id"),
    comment="One row per accepted QC report. Immutable",
)

approval = Table(
    "approval",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column(
        "workflow_instance_id",
        UUID(as_uuid=True),
        ForeignKey("workflow_instance.id"),
        nullable=False,
    ),
    Column("artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("artifact_sha256", Text, nullable=False),
    Column("destination", Text, nullable=False),
    Column("decision", Text, nullable=False),
    Column(
        "qc_override",
        Boolean,
        nullable=False,
        server_default=text("false"),
        comment="The owner explicitly approved despite failed QC",
    ),
    Column(
        "decided_by",
        Text,
        nullable=False,
        comment="OIDC sub of the person who decided; the fixed system identity for AUTO_APPROVED",
    ),
    Column("reason", Text),
    Column("qc_result_ids", JSONB, nullable=False, comment="QC evidence at decision time"),
    Column(
        "policy",
        JSONB,
        comment="For AUTO_APPROVED only: the conditions as evaluated, private and unscheduled",
    ),
    _created_at(),
    UniqueConstraint("id", "artifact_id", "destination"),
    CheckConstraint(_in("decision", APPROVAL_DECISIONS), name="decision_valid"),
    CheckConstraint(
        "NOT qc_override OR (decision = 'APPROVED' AND length(btrim(coalesce(reason, ''))) > 0 "
        "AND jsonb_array_length(qc_result_ids) > 0)",
        name="qc_override_requires_reason",
    ),
    CheckConstraint(
        "(decision = 'AUTO_APPROVED' AND policy IS NOT NULL "
        "AND policy ->> 'visibility' = 'private' "
        "AND policy -> 'publish_at' = 'null'::jsonb "
        f"AND decided_by = '{AUTO_ACTOR}') "
        "OR (decision <> 'AUTO_APPROVED' AND policy IS NULL AND decided_by <> "
        f"'{AUTO_ACTOR}')",
        name="auto_policy",
    ),
    CheckConstraint(f"destination {IDENTIFIER_CHECK}", name="destination_format"),
    CheckConstraint(f"artifact_sha256 {SHA256_CHECK}", name="artifact_sha256_format"),
    Index(None, "artifact_id", "destination", "id"),
    comment="Owner decisions, append-only; the latest per artifact and destination governs",
)

publication = Table(
    "publication",
    metadata,
    _uuid_pk(),
    Column("approval_id", BigInteger, nullable=False),
    Column("artifact_id", UUID(as_uuid=True), nullable=False),
    Column("destination", Text, nullable=False),
    Column("created_by", Text, nullable=False),
    _created_at(),
    UniqueConstraint("artifact_id", "destination"),
    ForeignKeyConstraint(
        ["approval_id", "artifact_id", "destination"],
        ["approval.id", "approval.artifact_id", "approval.destination"],
    ),
    comment="Publishing handoffs. A trigger refuses one without a governing approval",
)

# --- Protected deliverables ----------------------------------------------------
# docs/architecture/media-protection.md

protection_logo = Table(
    "protection_logo",
    metadata,
    Column("version", Integer, Identity(always=True), primary_key=True),
    Column("artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("sha256", Text, nullable=False),
    Column("created_by", Text, nullable=False),
    _created_at(),
    CheckConstraint(f"sha256 {SHA256_CHECK}", name="sha256_format"),
    comment="Every shared logo the owner saved; the newest is the one in use",
)

media_protection = Table(
    "media_protection",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("source_artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column(
        "production_instance_id",
        UUID(as_uuid=True),
        ForeignKey("workflow_instance.id"),
        nullable=False,
    ),
    Column(
        "protection_instance_id",
        UUID(as_uuid=True),
        ForeignKey("workflow_instance.id"),
        nullable=False,
    ),
    Column("logo_version", Integer, ForeignKey("protection_logo.version"), nullable=False),
    Column("brand_id", Text),
    Column("protected_artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id")),
    Column("protected_sha256", Text),
    Column("fingerprint", JSONB),
    Column("created_by", Text, nullable=False),
    _created_at(),
    UniqueConstraint("protection_instance_id"),
    UniqueConstraint("protected_artifact_id"),
    CheckConstraint(
        "(protected_artifact_id IS NULL) = (protected_sha256 IS NULL)", name="protected_complete"
    ),
    Index(None, "source_artifact_id", "id"),
    comment="One protection run of a clean master; the master itself is never published",
)

publishing_footer = Table(
    "publishing_footer",
    metadata,
    Column("version", Integer, Identity(always=True), primary_key=True),
    Column("document", JSONB, nullable=False),
    Column("created_by", Text, nullable=False),
    _created_at(),
    CheckConstraint("jsonb_typeof(document) = 'object'", name="document_object"),
    comment="Every description footer the owner saved; the newest is the one in use",
)

# --- Managed configuration ----------------------------------------------------
# docs/decisions/mvp-publishing-destinations.md and mvp-managed-configuration.md

publishing_account = Table(
    "publishing_account",
    metadata,
    Column("id", Text, primary_key=True),
    Column("platform", Text, nullable=False),
    Column("label", Text, nullable=False),
    Column("remote_id", Text, comment="The platform's ID of the account, once verified"),
    Column("handle", Text, comment="The public name the platform shows"),
    Column("verified_at", DateTime(timezone=True)),
    Column(
        "token_expires_at",
        DateTime(timezone=True),
        comment="When the platform said the token ends; NULL when it does not",
    ),
    Column(
        "token_version",
        Integer,
        nullable=False,
        server_default=text("0"),
        comment="Bumped on every stored token; an older refresh cannot overwrite a newer one",
    ),
    Column(
        "permissions",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        comment="Account capabilities the platform reported, such as publish or draft",
    ),
    _created_at(),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("id", "platform"),
    UniqueConstraint("platform", "remote_id"),
    CheckConstraint(f"id {IDENTIFIER_CHECK}", name="id_format"),
    CheckConstraint(_in("platform", ACCOUNT_PLATFORMS), name="platform_valid"),
    CheckConstraint("jsonb_typeof(permissions) = 'object'", name="permissions_object"),
    CheckConstraint("length(label) BETWEEN 1 AND 80", name="label_length"),
    CheckConstraint("(remote_id IS NULL) = (verified_at IS NULL)", name="verified_has_remote_id"),
    comment="One login at a platform, shared by the destinations that name it",
)

publishing_destination = Table(
    "publishing_destination",
    metadata,
    Column("id", Text, primary_key=True),
    Column("platform", Text, nullable=False),
    Column("brand_id", Text, nullable=False),
    Column("label", Text, nullable=False),
    Column("enabled", Boolean, nullable=False, server_default=text("false")),
    Column(
        "auto_private",
        Boolean,
        nullable=False,
        server_default=text("false"),
        comment="The owner allows an automatic private upload here, without a per-video approval",
    ),
    Column(
        "defaults",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        comment="Values for fields the handoff leaves empty (license, embeddable, and so on)",
    ),
    Column("profile_url", Text, comment="Public address of the official channel"),
    Column("profile_label", Text, comment="Public name of the official channel"),
    Column("account_id", Text, comment="The shared account it publishes through"),
    _created_at(),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("platform", "brand_id"),
    ForeignKeyConstraint(
        ["account_id", "platform"],
        ["publishing_account.id", "publishing_account.platform"],
    ),
    CheckConstraint(f"id {IDENTIFIER_CHECK}", name="id_format"),
    CheckConstraint(_in("platform", PUBLISHING_PLATFORMS), name="platform_valid"),
    CheckConstraint(f"brand_id {IDENTIFIER_CHECK}", name="brand_id_format"),
    CheckConstraint("length(label) BETWEEN 1 AND 80", name="label_length"),
    CheckConstraint("jsonb_typeof(defaults) = 'object'", name="defaults_object"),
    comment="Where a deliverable can be published. One per platform and brand",
)

credential = Table(
    "credential",
    metadata,
    Column("name", Text, primary_key=True),
    Column("ciphertext", LargeBinary, nullable=False, comment="AES-GCM; never returned by an API"),
    Column("key_id", Text, nullable=False, comment="Which encryption key sealed it"),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_by", Text, nullable=False),
    Column(
        "exported_at",
        DateTime(timezone=True),
        comment="When the plain value was last written to a file on the host, if it needs one",
    ),
    Column(
        "confirmed_at",
        DateTime(timezone=True),
        comment="When the owner last confirmed a copy outside the server",
    ),
    Column(
        "rejected_at",
        DateTime(timezone=True),
        comment="When the platform last refused this credential; a newer value clears it",
    ),
    CheckConstraint("name ~ '^[a-z][a-z0-9_.:-]{0,126}$'", name="name_format"),
    CheckConstraint("length(ciphertext) BETWEEN 29 AND 16384", name="ciphertext_size"),
    comment="Encrypted service credentials, entered in the dashboard",
)

# --- Footage service ----------------------------------------------------------
# docs/decisions/mvp-footage-service.md and docs/architecture/footage-service-contract.md

footage_request = Table(
    "footage_request",
    metadata,
    _uuid_pk(),
    Column(
        "submitter_credential_id",
        UUID(as_uuid=True),
        ForeignKey("submitter_credential.id"),
        nullable=False,
    ),
    Column("package_id", Text, nullable=False),
    Column("package_revision", Text, nullable=False),
    Column("round", Integer, nullable=False),
    Column(
        "content_sha256",
        Text,
        nullable=False,
        comment="Canonical hash of the request body; the same body is the same request",
    ),
    Column("request", JSONB, nullable=False, comment="footage-request document as received"),
    Column("state", Text, nullable=False, server_default=text("'pending'")),
    Column(
        "items",
        JSONB,
        nullable=False,
        server_default=text("'[]'::jsonb"),
        comment="Per item: id, state, and for a failure its code and message",
    ),
    Column(
        "claimed_at",
        DateTime(timezone=True),
        comment="When the loop or a footage worker took the request; the lease clock",
    ),
    Column(
        "hits",
        JSONB,
        comment="Per item: the ranked search hits a footage worker downloads; null until searched",
    ),
    Column(
        "generation",
        Integer,
        nullable=False,
        server_default=text("0"),
        comment="Counts the claims by a footage worker; a call with another value is stale",
    ),
    _created_at(),
    _updated_at(),
    UniqueConstraint("submitter_credential_id", "content_sha256"),
    # The loop looks only at open requests.
    Index(
        "ix_footage_request_open",
        "created_at",
        postgresql_where=text("state IN ('pending', 'running')"),
    ),
    CheckConstraint(_in("state", FOOTAGE_REQUEST_STATES), name="state_valid"),
    CheckConstraint("content_sha256 " + SHA256_CHECK, name="content_sha256_format"),
    CheckConstraint("round BETWEEN 0 AND 2", name="round_range"),
    comment="Footage requests from editorial: which stock pictures a package revision needs",
)

footage_candidate = Table(
    "footage_candidate",
    metadata,
    _uuid_pk(),
    Column("request_id", UUID(as_uuid=True), ForeignKey("footage_request.id"), nullable=False),
    Column("item_id", Text, nullable=False),
    Column("rank", Integer, nullable=False, comment="1 is the best candidate of the item"),
    Column("artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("sha256", Text, nullable=False),
    Column("provider", Text, nullable=False),
    Column("source_url", Text, nullable=False, comment="Page at the provider; never carries a key"),
    Column("author", Text, nullable=False),
    Column("license", Text, nullable=False),
    Column("mime_type", Text, nullable=False),
    Column("width", Integer, nullable=False),
    Column("height", Integer, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    Column(
        "duration_seconds",
        Numeric(8, 3),
        comment="Length of a video candidate, read from the file; null for a photo",
    ),
    _created_at(),
    UniqueConstraint("request_id", "item_id", "rank"),
    Index("ix_footage_candidate_sha256", "sha256"),
    CheckConstraint("rank BETWEEN 1 AND 3", name="rank_range"),
    CheckConstraint(_in("provider", FOOTAGE_PROVIDERS), name="provider_valid"),
    CheckConstraint("sha256 " + SHA256_CHECK, name="sha256_format"),
    comment="Stored candidates of a footage request, with their provenance",
)

footage_cache = Table(
    "footage_cache",
    metadata,
    Column("cache_key", Text, primary_key=True, comment="Provider and search; never a key"),
    Column("response", JSONB, nullable=False, comment="The provider's search answer"),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Index("ix_footage_cache_expires_at", "expires_at"),
    comment="Provider search answers kept for 24 hours, as the Pixabay terms require",
)

publication_attempt = Table(
    "publication_attempt",
    metadata,
    _uuid_pk(),
    Column("publication_id", UUID(as_uuid=True), ForeignKey("publication.id"), nullable=False),
    Column("state", Text, nullable=False),
    Column("attempts", Integer, nullable=False, server_default=text("1")),
    Column("remote_id", Text, comment="The platform's ID of the uploaded video"),
    Column("remote_url", Text),
    Column("error_code", Text, comment="Stable code of the last failure"),
    Column("next_attempt_at", DateTime(timezone=True)),
    Column("account_remote_id", Text, comment="The platform account the bytes went to"),
    Column("container_id", Text, comment="The unpublished upload at the platform"),
    Column("container_created_at", DateTime(timezone=True)),
    Column(
        "tiktok_share_id",
        Text,
        comment="TikTok publish task ID of the active attempt; never the post ID",
    ),
    Column(
        "publish_requested_at",
        DateTime(timezone=True),
        comment="Set before publishing is asked for: from then on a second post is possible",
    ),
    Column("checks", Integer, nullable=False, server_default=text("0")),
    Column("sent_caption", Text, comment="The caption as sent, to recognize the post"),
    Column("thumbnail_state", Text, comment="NULL when the handoff has no thumbnail"),
    Column("thumbnail_attempts", Integer, nullable=False, server_default=text("0")),
    Column("thumbnail_next_at", DateTime(timezone=True)),
    Column("thumbnail_error", Text, comment="Stable code of the last thumbnail failure"),
    Column("playlist_id", Text, comment="Playlist the video goes into"),
    Column("playlist_state", Text, comment="NULL when no playlist is chosen"),
    Column("playlist_attempts", Integer, nullable=False, server_default=text("0")),
    Column("playlist_next_at", DateTime(timezone=True)),
    Column("playlist_error", Text, comment="Stable code of the last playlist failure"),
    _created_at(),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("publication_id"),
    CheckConstraint(
        "thumbnail_state IS NULL OR thumbnail_state IN ('PENDING', 'SET', 'FAILED')",
        name="thumbnail_state_valid",
    ),
    CheckConstraint(
        "playlist_state IS NULL OR playlist_state IN ('PENDING', 'ADDED', 'FAILED')",
        name="playlist_state_valid",
    ),
    CheckConstraint(_in("state", PUBLICATION_ATTEMPT_STATES), name="state_valid"),
    CheckConstraint("attempts >= 1", name="attempts_positive"),
    CheckConstraint(
        "state <> 'PROCESSING' OR ((container_id IS NOT NULL) <> (tiktok_share_id IS NOT NULL))",
        name="processing_has_container",
    ),
    CheckConstraint(
        "container_id IS NULL OR tiktok_share_id IS NULL", name="one_container_reference"
    ),
    CheckConstraint(
        "publish_requested_at IS NULL OR container_id IS NOT NULL", name="publish_has_container"
    ),
    CheckConstraint(
        "(state = 'PUBLISHED') = (remote_id IS NOT NULL)", name="remote_id_iff_published"
    ),
    # One platform video is one upload: recording it twice would count one video twice.
    Index(None, "remote_id", unique=True, postgresql_where=text("remote_id IS NOT NULL")),
    comment="How far the upload of one handoff got. One row per handoff; the handoff is immutable",
)

publication_metadata_update = Table(
    "publication_metadata_update",
    metadata,
    _uuid_pk(),
    Column("publication_id", UUID(as_uuid=True), ForeignKey("publication.id"), nullable=False),
    Column(
        "idempotency_key",
        Text,
        nullable=False,
        comment="Chosen by the caller; the same key with the same changes is a replay",
    ),
    Column("requested_by", Text, nullable=False, comment="The owner's subject"),
    Column("requested_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("changes", JSONB, nullable=False, comment="Only the fields the owner asked to change"),
    Column(
        "before",
        JSONB,
        comment="The agreed fields as the platform showed them before the change",
    ),
    Column(
        "after", JSONB, comment="The same fields as the platform returned them after the change"
    ),
    Column("state", Text, nullable=False, server_default=text("'PENDING'")),
    Column("error_code", Text),
    Column("finished_at", DateTime(timezone=True)),
    UniqueConstraint("publication_id", "idempotency_key"),
    CheckConstraint("state IN ('PENDING', 'APPLIED', 'FAILED')", name="state_valid"),
    CheckConstraint("(state = 'APPLIED') = (after IS NOT NULL)", name="applied_has_after"),
    CheckConstraint("(state = 'FAILED') = (error_code IS NOT NULL)", name="failed_has_error"),
    Index(None, "publication_id", "requested_at"),
    comment="A pending row becomes applied or failed once; after that it never changes",
)

publication_plan = Table(
    "publication_plan",
    metadata,
    Column("publication_id", UUID(as_uuid=True), ForeignKey("publication.id"), primary_key=True),
    Column(
        "overrides",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        comment="What the owner edited at handoff; wins over the handoff and the defaults",
    ),
    Column("publish_at", DateTime(timezone=True), comment="When the platform should publish"),
    Column("footer", JSONB, comment="The description footer as approved"),
    Column(
        "target_plan",
        JSONB,
        comment="The reviewed snapshot of the target (mode, file, caption, flags, cover)",
    ),
    Column("snapshot_version", Text, comment="Hash binding the reviewed snapshot"),
    Column("created_by", Text, nullable=False),
    _created_at(),
    CheckConstraint("jsonb_typeof(overrides) = 'object'", name="overrides_object"),
    CheckConstraint(
        "target_plan IS NULL OR jsonb_typeof(target_plan) = 'object'", name="target_plan_object"
    ),
    comment="How the owner wants one handoff published. Written with the handoff",
)

tiktok_snapshot = Table(
    "tiktok_snapshot",
    metadata,
    Column("publication_id", UUID(as_uuid=True), ForeignKey("publication.id"), primary_key=True),
    Column(
        "provider",
        Text,
        nullable=False,
        server_default=text("'native'"),
        comment="Provider that produced this snapshot: native or zernio; old rows are native",
    ),
    Column("account_id", Text, nullable=False),
    Column("account_remote_id", Text, nullable=False, comment="The open_id (business_id)"),
    Column("mode", Text, nullable=False, comment="public or draft"),
    Column("payload_version", Integer, nullable=False, server_default=text("1")),
    Column("artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("sha256", Text, nullable=False),
    Column("caption", Text, nullable=False),
    Column("brand_organic", Boolean, nullable=False, server_default=text("false")),
    Column("branded_content", Boolean, nullable=False, server_default=text("false")),
    Column("ai_generated", Boolean, nullable=False, server_default=text("false")),
    Column("disable_comment", Boolean, nullable=False, server_default=text("false")),
    Column("disable_duet", Boolean, nullable=False, server_default=text("false")),
    Column("disable_stitch", Boolean, nullable=False, server_default=text("false")),
    Column("thumbnail_offset_ms", Integer),
    Column("publish_at", DateTime(timezone=True)),
    Column(
        "dedupe_key",
        Text,
        nullable=False,
        comment="Account + source master + revision: blocks a second send on the same account",
    ),
    _created_at(),
    CheckConstraint(_in("mode", ("public", "draft")), name="mode_valid"),
    CheckConstraint(_in("provider", ("native", "zernio")), name="provider_valid"),
    CheckConstraint(f"sha256 {SHA256_CHECK}", name="sha256_format"),
    CheckConstraint(
        "thumbnail_offset_ms IS NULL OR thumbnail_offset_ms >= 0",
        name="thumbnail_offset_nonnegative",
    ),
    Index(None, "dedupe_key"),
    comment="Immutable TikTok snapshot of one publication, written with the handoff",
)

tiktok_attempt = Table(
    "tiktok_attempt",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("publication_id", UUID(as_uuid=True), ForeignKey("publication.id"), nullable=False),
    Column("generation", Integer, nullable=False),
    Column(
        "provider",
        Text,
        nullable=False,
        server_default=text("'native'"),
        comment="Provider that produced this attempt: native or zernio; old rows are native",
    ),
    Column(
        "idempotency_key", Text, comment="Persistent provider idempotency key for this generation"
    ),
    Column("payload_digest", Text, comment="SHA-256 of the exact create payload body"),
    Column("zernio_upload_id", Text, comment="Zernio media upload ID; never a presigned URL"),
    Column("status_uncertain", Boolean, nullable=False, server_default=text("false")),
    Column("uncertainty_reason", Text, comment="Stable reason when the outcome is uncertain"),
    Column("reconcile_required", Boolean, nullable=False, server_default=text("false")),
    Column("account_remote_id", Text, nullable=False),
    Column("state", Text, nullable=False),
    Column(
        "intent_at",
        DateTime(timezone=True),
        comment="Committed before the one POST; NULL means no publish call may have happened",
    ),
    Column("mode", Text, nullable=False),
    Column("payload_version", Integer, nullable=False),
    Column("request_id", Text, comment="TikTok request_id of the publish call, for tracing"),
    Column("share_id", Text, comment="TikTok publish task ID (publish_id)"),
    Column("platform_status", Text, comment="Last status seen at TikTok"),
    Column("error_code", Text),
    Column("next_check_at", DateTime(timezone=True)),
    Column("lease_until", DateTime(timezone=True)),
    Column("checks", Integer, nullable=False, server_default=text("0")),
    Column("retries", Integer, nullable=False, server_default=text("0")),
    _created_at(),
    _updated_at(),
    UniqueConstraint("publication_id", "generation"),
    CheckConstraint(_in("state", PUBLICATION_ATTEMPT_STATES), name="state_valid"),
    CheckConstraint(_in("mode", ("public", "draft")), name="mode_valid"),
    CheckConstraint(_in("provider", ("native", "zernio")), name="provider_valid"),
    CheckConstraint("generation >= 1", name="generation_positive"),
    CheckConstraint("share_id IS NULL OR length(share_id) > 0", name="share_id_nonempty"),
    CheckConstraint("request_id IS NULL OR length(request_id) > 0", name="request_id_nonempty"),
    CheckConstraint(
        "idempotency_key IS NULL OR length(idempotency_key) > 0", name="idempotency_key_nonempty"
    ),
    CheckConstraint(
        "payload_digest IS NULL OR payload_digest " + SHA256_CHECK, name="payload_digest_format"
    ),
    CheckConstraint(
        "zernio_upload_id IS NULL OR length(zernio_upload_id) > 0",
        name="zernio_upload_id_nonempty",
    ),
    CheckConstraint(
        "provider = 'zernio' OR (idempotency_key IS NULL AND payload_digest IS NULL "
        "AND zernio_upload_id IS NULL)",
        name="native_has_no_zernio_state",
    ),
    CheckConstraint(
        "provider = 'native' OR (idempotency_key IS NOT NULL AND payload_digest IS NOT NULL)",
        name="zernio_requires_intent_state",
    ),
    Index(
        None,
        "account_remote_id",
        "share_id",
        unique=True,
        postgresql_where=text("share_id IS NOT NULL"),
    ),
    Index(
        "uq_tiktok_attempt_idempotency_key",
        "idempotency_key",
        unique=True,
        postgresql_where=text("idempotency_key IS NOT NULL"),
    ),
    Index(
        "uq_tiktok_attempt_zernio_upload_id",
        "zernio_upload_id",
        unique=True,
        postgresql_where=text("zernio_upload_id IS NOT NULL"),
    ),
    Index(None, "publication_id", "generation"),
    comment="History of TikTok publish attempts per publication and generation",
)

tiktok_post_id = Table(
    "tiktok_post_id",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("publication_id", UUID(as_uuid=True), ForeignKey("publication.id"), nullable=False),
    Column("account_remote_id", Text, nullable=False),
    Column("post_id", Text, nullable=False),
    Column("is_primary", Boolean, nullable=False, server_default=text("false")),
    _created_at(),
    UniqueConstraint("account_remote_id", "post_id"),
    UniqueConstraint("publication_id", "post_id"),
    CheckConstraint("length(post_id) > 0", name="post_id_nonempty"),
    Index(
        None,
        "publication_id",
        unique=True,
        postgresql_where=text("is_primary"),
    ),
    comment="Every post ID TikTok returned for one publication; the first valid one is primary",
)

tiktok_grant = Table(
    "tiktok_grant",
    metadata,
    _uuid_pk(),
    Column("token_sha256", Text, nullable=False),
    Column("publication_id", UUID(as_uuid=True), ForeignKey("publication.id"), nullable=False),
    Column("generation", Integer, nullable=False),
    Column("artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("sha256", Text, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True)),
    _created_at(),
    UniqueConstraint("token_sha256"),
    CheckConstraint(f"token_sha256 {SHA256_CHECK}", name="token_sha256_format"),
    CheckConstraint(f"sha256 {SHA256_CHECK}", name="sha256_format"),
    Index(None, "publication_id", "generation"),
    comment="Short-lived media grant for a TikTok attempt; the token itself is never stored",
)

tiktok_manual_export = Table(
    "tiktok_manual_export",
    metadata,
    _uuid_pk(),
    Column("artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("destination_id", Text, ForeignKey("publishing_destination.id"), nullable=False),
    Column("video_id", Text),
    Column("sha256", Text, nullable=False),
    Column("state", Text, nullable=False, server_default=text("'AWAITING'")),
    Column("document", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("note", Text),
    Column("created_by", Text, nullable=False),
    Column("confirmed_by", Text),
    Column("confirmed_at", DateTime(timezone=True)),
    _created_at(),
    CheckConstraint("state IN ('AWAITING', 'CONFIRMED', 'CANCELLED')", name="state_valid"),
    CheckConstraint(f"sha256 {SHA256_CHECK}", name="sha256_format"),
    CheckConstraint("jsonb_typeof(document) = 'object'", name="document_object"),
    CheckConstraint(
        "(state = 'CONFIRMED') = (confirmed_at IS NOT NULL)", name="confirmed_has_time"
    ),
    Index(None, "destination_id", "artifact_id", "state"),
    Index(
        "uq_tiktok_manual_export_active_artifact_destination",
        "artifact_id",
        "destination_id",
        unique=True,
        postgresql_where=text("state IN ('AWAITING', 'CONFIRMED')"),
    ),
    comment="Manual TikTok export evidence, apart from API results; never PUBLISHED",
)

zernio_credential = Table(
    "zernio_credential",
    metadata,
    Column(
        "credential_name",
        Text,
        ForeignKey("credential.name", ondelete="CASCADE"),
        primary_key=True,
        comment="Vault entry that holds the sealed Zernio API key",
    ),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("credential_name = 'zernio.api_key'", name="singleton_key"),
    comment="Write-only Zernio API key reference; no secret is stored in this table",
)

zernio_binding = Table(
    "zernio_binding",
    metadata,
    Column(
        "destination_id",
        Text,
        ForeignKey("publishing_destination.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("brand_id", Text, nullable=False),
    Column("profile_id", Text, nullable=False),
    Column("account_id", Text, nullable=False, comment="Zernio TikTok account ID, never remote_id"),
    Column("connection_id", Text),
    Column(
        "credential_name",
        Text,
        nullable=False,
        server_default=text("'zernio.api_key'"),
    ),
    _created_at(),
    _updated_at(),
    UniqueConstraint("profile_id", "account_id"),
    CheckConstraint(f"brand_id {IDENTIFIER_CHECK}", name="brand_id_format"),
    CheckConstraint("length(profile_id) > 0", name="profile_id_nonempty"),
    CheckConstraint("length(account_id) > 0", name="account_id_nonempty"),
    CheckConstraint(
        "connection_id IS NULL OR length(connection_id) > 0", name="connection_id_nonempty"
    ),
    CheckConstraint("credential_name = 'zernio.api_key'", name="credential_name_valid"),
    Index(None, "brand_id"),
    comment="Explicit profile and TikTok account binding per publishing destination",
)

zernio_oauth_flow = Table(
    "zernio_oauth_flow",
    metadata,
    Column("state_sha256", Text, primary_key=True),
    Column("owner_subject", Text, nullable=False),
    Column("destination_id", Text, ForeignKey("publishing_destination.id", ondelete="CASCADE")),
    Column("profile_id", Text, nullable=False),
    Column("connection_id", Text),
    Column("option_ids", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("redirect_url", Text, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("consumed_at", DateTime(timezone=True)),
    _created_at(),
    CheckConstraint(f"state_sha256 {SHA256_CHECK}", name="state_sha256_format"),
    CheckConstraint("length(profile_id) > 0", name="profile_id_nonempty"),
    CheckConstraint("length(owner_subject) > 0", name="owner_subject_nonempty"),
    CheckConstraint(
        "connection_id IS NULL OR length(connection_id) > 0", name="connection_id_nonempty"
    ),
    CheckConstraint("jsonb_typeof(option_ids) = 'array'", name="option_ids_array"),
    CheckConstraint("redirect_url ~ '^https://'", name="redirect_url_https"),
    Index(None, "owner_subject", "expires_at"),
    comment="Owner-bound, single-use Zernio connection transaction reference",
)

zernio_upload = Table(
    "zernio_upload",
    metadata,
    Column("id", Text, primary_key=True, comment="Zernio media upload ID"),
    Column("publication_id", UUID(as_uuid=True), ForeignKey("publication.id"), nullable=False),
    Column("generation", Integer, nullable=False),
    Column("artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("provider", Text, nullable=False, server_default=text("'zernio'")),
    Column("state", Text, nullable=False),
    Column("bytes_sent", BigInteger, nullable=False, server_default=text("0")),
    Column("sha256", Text),
    Column(
        "media_url",
        Text,
        comment="HTTPS media URL from complete; never the presigned upload URL",
    ),
    Column("lease_until", DateTime(timezone=True)),
    Column("next_check_at", DateTime(timezone=True)),
    Column("reason", Text),
    _created_at(),
    _updated_at(),
    UniqueConstraint("publication_id", "generation"),
    CheckConstraint("length(id) > 0", name="id_nonempty"),
    CheckConstraint("generation >= 1", name="generation_positive"),
    CheckConstraint("provider = 'zernio'", name="provider_valid"),
    CheckConstraint(
        _in(
            "state",
            (
                "UPLOAD_REQUESTED",
                "UPLOAD_URL_READY",
                "UPLOAD_PUT_AMBIGUOUS",
                "UPLOAD_COMPLETE_PENDING",
                "UPLOAD_CONFIRMED",
                "UPLOAD_FAILED",
            ),
        ),
        name="state_valid",
    ),
    CheckConstraint("bytes_sent >= 0", name="bytes_sent_nonnegative"),
    CheckConstraint("sha256 IS NULL OR sha256 " + SHA256_CHECK, name="sha256_format"),
    CheckConstraint(
        r"media_url IS NULL OR media_url ~ '^https://media\.zernio\.com/[A-Za-z0-9_./-]+$'",
        name="media_url_format",
    ),
    CheckConstraint(
        "state <> 'UPLOAD_CONFIRMED' OR (sha256 IS NOT NULL AND bytes_sent > 0)",
        name="confirmed_has_hash",
    ),
    Index(None, "publication_id", "generation"),
    comment="Zernio upload progress per publication generation; never stores presigned URLs",
)

oauth_flow = Table(
    "oauth_flow",
    metadata,
    Column("state_sha256", Text, primary_key=True),
    Column(
        "destination_id",
        Text,
        ForeignKey("publishing_destination.id", ondelete="CASCADE"),
    ),
    Column("account_id", Text, ForeignKey("publishing_account.id", ondelete="CASCADE")),
    Column("owner_subject", Text, nullable=False),
    Column("code_verifier", Text, nullable=False),
    Column("redirect_uri", Text, nullable=False),
    _created_at(),
    CheckConstraint("state_sha256 ~ '^[0-9a-f]{64}$'", name="state_sha256_format"),
    CheckConstraint("(destination_id IS NULL) <> (account_id IS NULL)", name="one_target"),
    Index(None, "created_at"),
    comment="A platform login the owner started from the dashboard; single use",
)

app_setting = Table(
    "app_setting",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", JSONB, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_by", Text, nullable=False),
    CheckConstraint("key ~ '^[a-z][a-z0-9_.]{0,62}$'", name="key_format"),
    comment="Non-secret settings edited in the dashboard; the database wins over the environment",
)

illustration_look = Table(
    "illustration_look",
    metadata,
    Column("sha256", Text, primary_key=True),
    Column("problem", Text),
    Column("looked_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
    comment="A library illustration looked at once: the problem found, or none",
)

# --- Audit ---------------------------------------------------------------------

audit_event = Table(
    "audit_event",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("occurred_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("actor_type", Text, nullable=False),
    Column("actor_id", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("entity_type", Text, nullable=False),
    Column("entity_id", Text, nullable=False),
    Column("reason_code", Text),
    Column("reason", Text),
    Column("before", JSONB),
    Column("after", JSONB),
    Column("correlation", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    CheckConstraint(_in("actor_type", ACTOR_TYPES), name="actor_type_valid"),
    Index(None, "entity_type", "entity_id", "occurred_at"),
    Index(None, "occurred_at"),
    comment="Append-only: UPDATE, DELETE, and TRUNCATE are rejected by triggers",
)

# --- Owner authentication -----------------------------------------------------

owner_login_flow = Table(
    "owner_login_flow",
    metadata,
    Column("state_sha256", Text, primary_key=True),
    Column("nonce", Text, nullable=False),
    Column("code_verifier", Text, nullable=False),
    Column("redirect_uri", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("state_sha256 ~ '^[0-9a-f]{64}$'", name="state_sha256_format"),
)

owner_session = Table(
    "owner_session",
    metadata,
    Column("token_sha256", Text, primary_key=True),
    Column("csrf_sha256", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("display_name", Text, comment="The name authentik gave at sign-in, if any"),
    Column(
        "method",
        Text,
        nullable=False,
        server_default=text("'oidc'"),
        comment="How this session authenticated",
    ),
    Column(
        "auth_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
        comment="When the user last proved their identity",
    ),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    CheckConstraint("token_sha256 ~ '^[0-9a-f]{64}$'", name="token_sha256_format"),
    CheckConstraint("csrf_sha256 ~ '^[0-9a-f]{64}$'", name="csrf_sha256_format"),
    CheckConstraint(_in("method", AUTH_SESSION_METHODS), name="method_valid"),
    CheckConstraint(
        "display_name IS NULL OR length(display_name) BETWEEN 1 AND 64",
        name="display_name_length",
    ),
    Index(None, "expires_at"),
)

OWNER_LOCALES = ("en", "id")

owner_preference = Table(
    "owner_preference",
    metadata,
    # One row per authenticated subject, not per session: the choice follows the account to any
    # browser and any device/decision K-E3.
    Column(
        "subject",
        Text,
        primary_key=True,
        comment="The OIDC subject of the account, as owner_session.subject holds it",
    ),
    Column(
        "locale",
        Text,
        nullable=False,
        server_default=text("'id'"),
        comment="The dashboard language this account chose; the catalogs live in the dashboard",
    ),
    _created_at(),
    _updated_at(),
    CheckConstraint(_in("locale", OWNER_LOCALES), name="locale_valid"),
    comment="Per-account dashboard preferences; a missing row means the deployment default",
)

owner_view = Table(
    "owner_view",
    metadata,
    Column("subject", Text, primary_key=True),
    Column("view", Text, primary_key=True),
    Column("settings", JSONB, nullable=False),
    _created_at(),
    _updated_at(),
    comment="How one account wants one dashboard list; a missing row means the defaults",
)

owner_auth_rate = Table(
    "owner_auth_rate",
    metadata,
    Column("bucket", Text, primary_key=True),
    Column("window_start", DateTime(timezone=True), primary_key=True),
    Column("attempts", Integer, nullable=False),
    CheckConstraint("attempts > 0", name="attempts_positive"),
)

# --- Named users and per-deployment membership (E-AUTH) ----------------------
# The owner registry of this deployment. ``subject`` is the canonical identity key the session
# and preference rows already use: an OIDC subject, or ``local:<login>`` for a local account.
app_user = Table(
    "app_user",
    metadata,
    Column(
        "subject",
        Text,
        primary_key=True,
        comment="Canonical identity: OIDC subject, or local:<login> for a password account",
    ),
    Column("kind", Text, nullable=False, comment="oidc or local"),
    Column("issuer", Text, comment="Pinned OIDC issuer for an oidc identity; null for local"),
    Column("login", Text, comment="Local password login name; null for an OIDC identity"),
    Column("display_name", Text, nullable=False),
    Column("role", Text, nullable=False, server_default=text("'viewer'")),
    Column("status", Text, nullable=False, server_default=text("'active'")),
    Column(
        "password_hash",
        Text,
        comment="Argon2id hash of a local credential; null when no local password is set",
    ),
    Column("password_updated_at", DateTime(timezone=True)),
    Column("last_login_at", DateTime(timezone=True)),
    Column(
        "expires_at",
        DateTime(timezone=True),
        comment="Expiry of a temporary test membership; null means no expiry",
    ),
    _created_at(),
    _updated_at(),
    Column("created_by", Text),
    CheckConstraint(_in("kind", AUTH_USER_KINDS), name="kind_valid"),
    CheckConstraint(_in("status", AUTH_USER_STATUSES), name="status_valid"),
    CheckConstraint(_in("role", AUTH_ROLES), name="role_valid"),
    CheckConstraint(
        "(kind = 'oidc' AND issuer IS NOT NULL AND login IS NULL) "
        "OR (kind = 'local' AND issuer IS NULL AND login IS NOT NULL)",
        name="kind_fields",
    ),
    CheckConstraint("role <> 'test' OR expires_at IS NOT NULL", name="test_has_expiry"),
    UniqueConstraint("login"),
    comment="Named users with a role and status, per deployment (E-AUTH)",
)

# An invitation binds an intended OIDC account by trusted issuer and verified email. Redeeming it
# happens inside a real OIDC login; the row is single-use and cannot be moved to another identity.
app_invitation = Table(
    "app_invitation",
    metadata,
    _uuid_pk(),
    Column("issuer", Text, nullable=False, comment="The trusted OIDC issuer of the intended user"),
    Column(
        "email",
        Text,
        nullable=False,
        comment="Lowercased verified email claim the invitation is bound to",
    ),
    Column("role", Text, nullable=False, server_default=text("'viewer'")),
    Column("display_name", Text),
    Column("created_by", Text, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("redeemed_subject", Text),
    Column("redeemed_at", DateTime(timezone=True)),
    _created_at(),
    CheckConstraint(_in("role", AUTH_ROLES), name="role_valid"),
    Index(
        "uq_app_invitation_pending",
        "issuer",
        "email",
        unique=True,
        postgresql_where=text("redeemed_at IS NULL"),
    ),
    comment="One-time invitations for OIDC users; redeemed through a real login (E-AUTH)",
)


# --- Studio: the editorial catalog and queue for Videos with owner = studio -----------
# Design: docs/architecture/studio.md. Request input and documents are immutable or
# append-only (triggers in migration 0013).

STUDIO_INPUT_TYPES = ("brief", "raw_script")
STUDIO_MODES = ("automatic", "assisted", "manual")
STUDIO_OWNERS = ("git", "studio")
STUDIO_SCOPES = ("topic", "family", "video")
STUDIO_REQUEST_STATUSES = ("accepted", "rejected")
STUDIO_TASK_KINDS = (
    "discover",
    "develop",
    "revise",
    "package",
    "translate",
    "scene_visual",
)
STUDIO_TASK_STATES = ("queued", "claimed", "succeeded", "failed", "hold", "cancelled")
STUDIO_GATES = ("script_review", "pre_handoff")
STUDIO_GATE_STATES = ("pending", "approved", "rejected", "auto")
STUDIO_FAILURE_CLASSES = ("retryable", "input", "fatal")
STUDIO_CREDENTIAL_SCOPES = ("runner", "request", "editorial_submit")

studio_preset = Table(
    "studio_preset",
    metadata,
    Column("preset_key", Text, primary_key=True),
    Column("title", Text, nullable=False),
    Column("brand_id", Text, nullable=False),
    Column("format", Text, nullable=False),
    Column("defaults", JSONB, nullable=False, comment="Duration, fps, aspect, voice, gate policy"),
    Column("source_sha", Text, nullable=False, comment="video-editorial commit it came from"),
    Column("active", Boolean, nullable=False, server_default=text("true")),
    _created_at(),
    _updated_at(),
    CheckConstraint(f"preset_key {IDENTIFIER_CHECK}", name="preset_key_format"),
    CheckConstraint(_in("format", VIDEO_FORMATS), name="format_valid"),
    comment="Synced from video-editorial config/presets by python -m ve_api.studio.presets",
)

studio_profile = Table(
    "studio_profile",
    metadata,
    Column("profile_key", Text, primary_key=True),
    Column(
        "title",
        Text,
        nullable=False,
        comment="The owner's name for the profile; stable ids are profile_key, never the title",
    ),
    Column("preset_key", Text, ForeignKey("studio_preset.preset_key"), nullable=False),
    Column(
        "configuration",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        comment="Editorial and production settings validated against the base preset; the "
        "request override keys and schedule configuration keys share these names",
    ),
    Column("archived_at", DateTime(timezone=True)),
    _created_at(),
    _updated_at(),
    CheckConstraint(f"profile_key {IDENTIFIER_CHECK}", name="profile_key_format"),
    Index(None, "preset_key"),
    comment="Owner-managed editorial profiles (VE-FUTURE-020); never touched by preset sync",
)

studio_topic = Table(
    "studio_topic",
    metadata,
    Column("topic_id", Text, primary_key=True),
    Column("title", Text, nullable=False),
    Column("brand_id", Text, nullable=False),
    Column("taxonomy", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("owner", Text, nullable=False, server_default=text("'studio'")),
    _created_at(),
    CheckConstraint(_in("owner", STUDIO_OWNERS), name="owner_valid"),
)

studio_family = Table(
    "studio_family",
    metadata,
    Column("family_id", Text, primary_key=True),
    Column("family_slug", Text, nullable=False, comment="Frozen once created"),
    Column("title", Text, nullable=False),
    Column("topic_id", Text, ForeignKey("studio_topic.topic_id")),
    Column("series_id", Text),
    Column("episode_number", Integer),
    Column("owner", Text, nullable=False, server_default=text("'studio'")),
    _created_at(),
    UniqueConstraint("family_slug"),
    CheckConstraint(_in("owner", STUDIO_OWNERS), name="owner_valid"),
)

studio_video = Table(
    "studio_video",
    metadata,
    Column("video_id", Text, primary_key=True, comment="<family_slug>_<lang>_<format>_<edition>"),
    Column("family_id", Text, ForeignKey("studio_family.family_id"), nullable=False),
    Column("language", Text, nullable=False),
    Column("format", Text, nullable=False),
    Column("edition", Text, nullable=False),
    Column("preset_key", Text, ForeignKey("studio_preset.preset_key"), nullable=False),
    Column("mode", Text, nullable=False),
    Column("owner", Text, nullable=False, server_default=text("'studio'")),
    Column("editorial_status", Text, nullable=False, server_default=text("'draft'")),
    Column("video_revision", Integer, nullable=False, server_default=text("1")),
    Column("next_package_seq", Integer, nullable=False, server_default=text("1")),
    Column("gate_policy", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column(
        "tts_override",
        JSONB,
        comment="The voice profile (engine, model, voice or nfe) the owner chose for this Video; "
        "null means the global studio.tts.* settings",
    ),
    Column(
        "visual_style",
        Text,
        comment="The visual style the owner corrected for this Video; null means the style its "
        "first request asked for. Values are validated by the API (studio.preflight.STYLES)",
    ),
    Column(
        "target_platforms",
        JSONB,
        comment="The publishing platforms the owner corrected for this Video; null means the "
        "targets the package report carries",
    ),
    Column(
        "production_skill",
        Text,
        comment="The production skill the Video was created with; null means Automatic "
        "(video-write)",
    ),
    Column(
        "production_skill_digest",
        Text,
        comment="SHA-256 of the selected production skill's SKILL.md at creation, pinned by "
        "runner/provenance.json",
    ),
    Column(
        "production_skill_version",
        Integer,
        comment="The pinned custom skill version; null for a system skill or Automatic",
    ),
    _created_at(),
    _updated_at(),
    CheckConstraint(_in("mode", STUDIO_MODES), name="mode_valid"),
    CheckConstraint(_in("owner", STUDIO_OWNERS), name="owner_valid"),
    CheckConstraint(_in("format", VIDEO_FORMATS), name="format_valid"),
    CheckConstraint(_in("editorial_status", EDITORIAL_STATUSES), name="status_valid"),
    CheckConstraint("video_revision >= 1 AND next_package_seq >= 1", name="counters_positive"),
    Index(None, "family_id"),
)

studio_request = Table(
    "studio_request",
    metadata,
    Column(
        "request_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("actor_type", Text, nullable=False),
    Column("actor", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("input_type", Text, nullable=False),
    Column("input_text", Text, nullable=False, comment="Exactly as given; immutable"),
    Column("preset_key", Text, ForeignKey("studio_preset.preset_key"), nullable=False),
    Column("mode", Text, nullable=False),
    Column("language", Text, nullable=False),
    Column("overrides", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("request_sha256", Text, nullable=False, comment="Of the canonical request body"),
    Column("status", Text, nullable=False, server_default=text("'accepted'")),
    Column("video_id", Text, ForeignKey("studio_video.video_id")),
    Column("schedule_key", Text, ForeignKey("studio_schedule.schedule_key")),
    Column(
        "profile_key",
        Text,
        ForeignKey("studio_profile.profile_key"),
        comment="The profile whose settings the request was created with; effective values are "
        "snapshotted in overrides, so editing the profile never rewrites this request",
    ),
    Column("shadow", Boolean, nullable=False, server_default=text("false")),
    _created_at(),
    UniqueConstraint("actor", "idempotency_key"),
    CheckConstraint(_in("input_type", STUDIO_INPUT_TYPES), name="input_type_valid"),
    CheckConstraint(_in("mode", STUDIO_MODES), name="mode_valid"),
    CheckConstraint(_in("status", STUDIO_REQUEST_STATUSES), name="status_valid"),
    CheckConstraint("length(input_text) BETWEEN 1 AND 50000", name="input_text_length"),
    CheckConstraint("request_sha256 " + SHA256_CHECK, name="request_sha256_format"),
)

studio_task = Table(
    "studio_task",
    metadata,
    Column(
        "task_id", UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    ),
    Column("video_id", Text, ForeignKey("studio_video.video_id"), comment="Null for discover"),
    Column("request_id", UUID(as_uuid=True), ForeignKey("studio_request.request_id")),
    Column("kind", Text, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'queued'")),
    Column("priority", Integer, nullable=False, server_default=text("100")),
    Column("input", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    Column("max_attempts", Integer, nullable=False, server_default=text("2")),
    Column("not_before", DateTime(timezone=True)),
    Column("hold_reason", Text),
    _created_at(),
    _updated_at(),
    CheckConstraint(_in("kind", STUDIO_TASK_KINDS), name="kind_valid"),
    CheckConstraint(_in("status", STUDIO_TASK_STATES), name="status_valid"),
    CheckConstraint("attempts >= 0 AND max_attempts >= 1", name="attempts_valid"),
    Index(None, "status", "priority", "created_at"),
    Index(None, "video_id"),
    comment="The editorial queue; separate from the engine's task_instance",
)

studio_task_attempt = Table(
    "studio_task_attempt",
    metadata,
    Column(
        "attempt_id", UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    ),
    Column("task_id", UUID(as_uuid=True), ForeignKey("studio_task.task_id"), nullable=False),
    Column("generation", Integer, nullable=False, comment="Fencing: stale calls get 409"),
    Column("runner", Text, nullable=False),
    Column("lease_expires_at", DateTime(timezone=True), nullable=False),
    Column("heartbeat_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("outcome", Text),
    Column("failure_class", Text),
    Column("reason_code", Text),
    Column("usage", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("log_artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id")),
    _created_at(),
    UniqueConstraint("task_id", "generation"),
    CheckConstraint(
        "failure_class IS NULL OR " + _in("failure_class", STUDIO_FAILURE_CLASSES),
        name="failure_class_valid",
    ),
    Index(None, "task_id"),
)

studio_document = Table(
    "studio_document",
    metadata,
    _uuid_pk(),
    Column("scope_type", Text, nullable=False),
    Column("scope_id", Text, nullable=False),
    Column("path", Text, nullable=False, comment="Relative path in the workdir; the identity"),
    Column("version", Integer, nullable=False),
    Column("kind", Text, nullable=False),
    Column("media_type", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("body_sha256", Text, nullable=False),
    Column("created_by", Text, nullable=False),
    Column("attempt_id", UUID(as_uuid=True), ForeignKey("studio_task_attempt.attempt_id")),
    _created_at(),
    UniqueConstraint("scope_type", "scope_id", "path", "version"),
    CheckConstraint(_in("scope_type", STUDIO_SCOPES), name="scope_type_valid"),
    CheckConstraint("version >= 1", name="version_positive"),
    CheckConstraint("body_sha256 " + SHA256_CHECK, name="body_sha256_format"),
    comment="Append-only: the latest version of a path is its highest version",
)

studio_asset = Table(
    "studio_asset",
    metadata,
    _uuid_pk(),
    Column("scope_type", Text, nullable=False),
    Column("scope_id", Text, nullable=False),
    Column("asset_id", Text, nullable=False),
    Column("artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("path", Text, nullable=False),
    Column("role", Text, nullable=False),
    Column("rights", Text),
    Column("provenance", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("locked", Boolean, nullable=False, server_default=text("false")),
    Column("chosen_by", Text),
    Column("superseded_by", UUID(as_uuid=True), ForeignKey("studio_asset.id")),
    Column("scene_id", Text, comment="The scene this asset is the picture of, or a candidate for"),
    Column(
        "candidate_of",
        UUID(as_uuid=True),
        ForeignKey("studio_asset.id"),
        comment="Set on an option that is not in use; the asset it could replace",
    ),
    Column(
        "stale_upstream",
        Boolean,
        nullable=False,
        server_default=text("false"),
        comment="The scene's visual brief changed after this asset was locked",
    ),
    _created_at(),
    UniqueConstraint("scope_type", "scope_id", "asset_id"),
    CheckConstraint(_in("scope_type", STUDIO_SCOPES), name="scope_type_valid"),
)

STUDIO_SCENE_STRATEGIES = (
    "footage_evidence",
    "footage_illustrative",
    "archival_image",
    "animation_scientific",
    "animation_explanatory",
    "data_viz",
    "motion_graphic",
    "still_image",
)  # the shot kinds of visual-plan.v1

studio_scene = Table(
    "studio_scene",
    metadata,
    Column("family_id", Text, ForeignKey("studio_family.family_id"), primary_key=True),
    Column("scene_id", Text, primary_key=True),
    Column("position", Integer, nullable=False),
    Column("visual_brief", Text),
    Column("strategy", Text),
    _created_at(),
    _updated_at(),
    CheckConstraint(
        "strategy IS NULL OR " + _in("strategy", STUDIO_SCENE_STRATEGIES), name="strategy_valid"
    ),
    comment="What a scene should show; the Videos of a Family share it",
)

STUDIO_COST_SOURCES = ("session", "image")
# How sure the ledger is about an amount: the session reported it, it is derived from measured
# history, or the engine reported nothing at all.
STUDIO_COST_BASES = ("actual", "estimated", "unknown")

studio_cost = Table(
    "studio_cost",
    metadata,
    _uuid_pk(),
    Column(
        "attempt_id",
        UUID(as_uuid=True),
        ForeignKey("studio_task_attempt.attempt_id"),
        nullable=False,
    ),
    Column("task_id", UUID(as_uuid=True), ForeignKey("studio_task.task_id"), nullable=False),
    Column("video_id", Text, ForeignKey("studio_video.video_id")),
    Column("preset_key", Text),
    Column("kind", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("engine", Text),
    Column("basis", Text, nullable=False, server_default="actual"),
    Column("usd", Numeric(12, 6), nullable=False),
    _created_at(),
    UniqueConstraint("attempt_id", "source"),
    Index(None, "created_at"),
    Index(None, "video_id"),
    Index(None, "engine"),
    CheckConstraint("usd >= 0", name="usd_non_negative"),
    CheckConstraint(_in("source", STUDIO_COST_SOURCES), name="source_valid"),
    CheckConstraint(_in("basis", STUDIO_COST_BASES), name="basis_valid"),
    comment="What a finished attempt cost, as the session or the image generator reported it",
)

studio_gate = Table(
    "studio_gate",
    metadata,
    _uuid_pk(),
    Column("video_id", Text, ForeignKey("studio_video.video_id"), nullable=False),
    Column("video_revision", Integer, nullable=False),
    Column("gate", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("decided_by", Text),
    Column("reason", Text),
    Column("report", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    _created_at(),
    UniqueConstraint("video_id", "video_revision", "gate"),
    CheckConstraint(_in("gate", STUDIO_GATES), name="gate_valid"),
    CheckConstraint(_in("status", STUDIO_GATE_STATES), name="status_valid"),
)

studio_runner_credential = Table(
    "studio_runner_credential",
    metadata,
    _uuid_pk(),
    Column("name", Text, nullable=False),
    Column("token_sha256", Text, nullable=False, comment="SHA-256 of the token; never the token"),
    Column("scopes", Text, nullable=False, comment="One of runner, request, editorial_submit"),
    _created_at(),
    Column("revoked_at", DateTime(timezone=True)),
    UniqueConstraint("token_sha256"),
    CheckConstraint(f"name {IDENTIFIER_CHECK}", name="name_format"),
    CheckConstraint(_in("scopes", STUDIO_CREDENTIAL_SCOPES), name="scopes_valid"),
    CheckConstraint("token_sha256 " + SHA256_CHECK, name="token_sha256_format"),
    Index(None, "name"),
)

studio_schedule = Table(
    "studio_schedule",
    metadata,
    Column("schedule_key", Text, primary_key=True),
    Column("cron", Text, nullable=False, comment="Asia/Jakarta"),
    Column("configuration", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("archived_at", DateTime(timezone=True)),
    Column("preset_key", Text, ForeignKey("studio_preset.preset_key"), nullable=False),
    Column(
        "profile_key",
        Text,
        ForeignKey("studio_profile.profile_key"),
        comment="The profile the schedule was last saved from; the resolved settings live in "
        "configuration and are only refreshed by an explicit reapply",
    ),
    Column("mode", Text, nullable=False),
    Column("last_fired_at", DateTime(timezone=True)),
    Column("active", Boolean, nullable=False, server_default=text("true")),
    Column(
        "shadow",
        Boolean,
        nullable=False,
        server_default=text("false"),
        comment="Videos made by a shadow schedule stop at script_review and are never sent",
    ),
    Column("next_fire_at", DateTime(timezone=True), comment="The next cron occurrence"),
    Column(
        "production_skill",
        Text,
        comment="The production skill a fired schedule requests; null means Automatic",
    ),
    CheckConstraint(_in("mode", STUDIO_MODES), name="mode_valid"),
)

# --- Visual asset registry: the pictures, models and sounds a scene can use -----------
# The registry is the catalog; the bytes stay in the Artifact Store under ``artifact_id``.
# A version is one set of bytes with its manifest, its files and where it came from. Creating a
# version is the only way to change content: the migration makes its content columns and its
# files immutable, and makes the validations append-only (Visual Asset Studio plan, section 14).

VISUAL_ASSET_VERSION_STATES = ("draft", "approved", "quarantined", "deprecated")
VISUAL_ASSET_FILE_ROLES = (
    "source",
    "model",
    "image",
    "texture",
    "preview",
    "audio",
    "document",
)
VISUAL_ASSET_VALIDATION_KINDS = ("technical", "visual", "semantic")
VISUAL_ASSET_VALIDATION_RESULTS = ("pass", "warn", "fail")
VISUAL_ASSET_SOURCE_VERIFICATIONS = ("unverified", "verified", "rejected")

visual_asset = Table(
    "visual_asset",
    metadata,
    _uuid_pk(),
    Column("slug", Text, nullable=False, comment="Stable identifier the API addresses"),
    Column("name", Text, nullable=False),
    Column("description", Text),
    Column(
        "category",
        Text,
        nullable=False,
        comment="character, place, prop, ... Not a closed enum",
    ),
    Column(
        "tags",
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'::text[]"),
    ),
    _created_at(),
    _updated_at(),
    UniqueConstraint("slug"),
    CheckConstraint(f"slug {IDENTIFIER_CHECK}", name="slug_format"),
    Index(None, "name"),
    Index(None, "category"),
    Index(None, "tags", postgresql_using="gin"),
)

visual_asset_source = Table(
    "visual_asset_source",
    metadata,
    _uuid_pk(),
    Column("source_url", Text),
    Column("creator", Text),
    Column("license_id", Text, comment="SPDX or the licence's own identifier (CC0-1.0, CC-BY-4.0)"),
    Column("license_url", Text),
    Column("attribution", Text, comment="The credit to reproduce when the asset is used"),
    Column("retrieved_at", DateTime(timezone=True)),
    Column("commercial_use", Boolean, comment="Null when the licence does not say"),
    Column("redistribution", Boolean),
    Column("derivative_allowed", Boolean),
    Column(
        "verification_status",
        Text,
        nullable=False,
        server_default=text("'unverified'"),
        comment="Whether someone checked the licence and the evidence",
    ),
    Column("checked_by", Text),
    Column("checked_at", DateTime(timezone=True)),
    Column(
        "evidence_artifact_id",
        UUID(as_uuid=True),
        ForeignKey("artifact.id"),
        comment="The screenshot or licence copy that was checked",
    ),
    _created_at(),
    CheckConstraint(
        _in("verification_status", VISUAL_ASSET_SOURCE_VERIFICATIONS),
        name="verification_status_valid",
    ),
)

visual_asset_version = Table(
    "visual_asset_version",
    metadata,
    _uuid_pk(),
    Column("asset_id", UUID(as_uuid=True), ForeignKey("visual_asset.id"), nullable=False),
    Column("version", Integer, nullable=False),
    Column(
        "artifact_id",
        UUID(as_uuid=True),
        ForeignKey("artifact.id"),
        nullable=False,
        comment="The primary bytes; PROMOTED means durable, not that it is approved",
    ),
    Column("sha256", Text, nullable=False),
    Column("format", Text, nullable=False, comment="glb, gltf, png, wav, ..."),
    Column(
        "manifest",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        comment="The asset manifest (schema_version, tags, capabilities, files)",
    ),
    Column(
        "status",
        Text,
        nullable=False,
        server_default=text("'draft'"),
        comment="Registry state; approval is this column, never artifact.state",
    ),
    Column("source_id", UUID(as_uuid=True), ForeignKey("visual_asset_source.id")),
    Column("created_by", Text, nullable=False),
    Column("approved_by", Text),
    Column("approved_at", DateTime(timezone=True)),
    Column(
        "reason",
        Text,
        comment="Why the version was quarantined, deprecated or approved",
    ),
    _created_at(),
    UniqueConstraint("asset_id", "version"),
    CheckConstraint("version > 0", name="version_positive"),
    CheckConstraint("sha256 " + SHA256_CHECK, name="sha256_format"),
    CheckConstraint(f"format {IDENTIFIER_CHECK}", name="format_valid"),
    CheckConstraint(_in("status", VISUAL_ASSET_VERSION_STATES), name="status_valid"),
    Index(None, "asset_id"),
    Index(None, "status"),
    Index(None, "sha256"),
)

visual_asset_file = Table(
    "visual_asset_file",
    metadata,
    _uuid_pk(),
    Column(
        "version_id",
        UUID(as_uuid=True),
        ForeignKey("visual_asset_version.id"),
        nullable=False,
    ),
    Column("role", Text, nullable=False, comment="Which part of the asset this file is"),
    Column(
        "relative_path",
        Text,
        nullable=False,
        comment="Path inside the asset, relative and without any parent traversal",
    ),
    Column("artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("sha256", Text, nullable=False),
    Column("bytes", BigInteger, nullable=False),
    _created_at(),
    UniqueConstraint("version_id", "relative_path"),
    CheckConstraint(_in("role", VISUAL_ASSET_FILE_ROLES), name="role_valid"),
    CheckConstraint("sha256 " + SHA256_CHECK, name="sha256_format"),
    CheckConstraint("bytes >= 0", name="bytes_not_negative"),
    CheckConstraint(
        "relative_path <> '' AND relative_path !~ '^/' AND relative_path !~ '(^|/)\\.\\.(/|$)'",
        name="relative_path_relative",
    ),
    Index(None, "version_id"),
    Index(None, "artifact_id"),
)

visual_asset_validation = Table(
    "visual_asset_validation",
    metadata,
    _uuid_pk(),
    Column(
        "version_id",
        UUID(as_uuid=True),
        ForeignKey("visual_asset_version.id"),
        nullable=False,
    ),
    Column("validator_version", Text, nullable=False, comment="What ran, including its version"),
    Column("kind", Text, nullable=False),
    Column("result", Text, nullable=False),
    Column("detail", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column(
        "report_artifact_id",
        UUID(as_uuid=True),
        ForeignKey("artifact.id"),
        comment="The report the detail summarises, when there is one",
    ),
    Column("reviewer", Text, comment="Set when a person ran or confirmed the check"),
    _created_at(),
    CheckConstraint(_in("kind", VISUAL_ASSET_VALIDATION_KINDS), name="kind_valid"),
    CheckConstraint(_in("result", VISUAL_ASSET_VALIDATION_RESULTS), name="result_valid"),
    Index(None, "version_id"),
)

# --- Visual asset work: imports, jobs, schedules (Visual Asset Studio B01/B03) ---------------
# The registry stores what an asset is; these tables store the work done to it. A batch is one
# import request and its items, a job is one bounded unit the coordinator runs, and a schedule is
# a cron a job is created from. All three are plain rows: the API may restart at any moment and the
# coordinator resumes from what the rows say, with a lease and a generation to fence stale results.

VISUAL_ASSET_JOB_KINDS = ("import", "preview", "validate", "acquire", "generate")
VISUAL_ASSET_JOB_STATES = (
    "queued",
    "running",
    "retry_wait",
    "paused",
    "needs_action",
    "succeeded",
    "failed",
    "cancelled",
)
VISUAL_ASSET_BATCH_STATES = ("queued", "running", "succeeded", "partial", "failed", "cancelled")
VISUAL_ASSET_BATCH_ITEM_STATES = ("queued", "running", "succeeded", "failed", "cancelled")

visual_asset_batch = Table(
    "visual_asset_batch",
    metadata,
    _uuid_pk(),
    Column(
        "client_key",
        Text,
        comment="The Idempotency-Key the owner sent; a repeat of it returns this batch",
    ),
    Column("status", Text, nullable=False, server_default=text("'queued'")),
    Column("total", Integer, nullable=False, server_default=text("0")),
    Column("succeeded", Integer, nullable=False, server_default=text("0")),
    Column("failed", Integer, nullable=False, server_default=text("0")),
    Column("created_by", Text, nullable=False),
    _created_at(),
    _updated_at(),
    UniqueConstraint("client_key"),
    CheckConstraint(_in("status", VISUAL_ASSET_BATCH_STATES), name="status_valid"),
)

visual_asset_batch_item = Table(
    "visual_asset_batch_item",
    metadata,
    _uuid_pk(),
    Column(
        "batch_id",
        UUID(as_uuid=True),
        ForeignKey("visual_asset_batch.id"),
        nullable=False,
    ),
    Column("item_key", Text, nullable=False, comment="The caller's key, unique inside the batch"),
    Column("state", Text, nullable=False, server_default=text("'queued'")),
    Column("payload", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("asset_id", UUID(as_uuid=True), ForeignKey("visual_asset.id")),
    Column("version_id", UUID(as_uuid=True), ForeignKey("visual_asset_version.id")),
    Column("error_code", Text),
    Column("error_detail", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    _created_at(),
    _updated_at(),
    UniqueConstraint("batch_id", "item_key"),
    CheckConstraint(_in("state", VISUAL_ASSET_BATCH_ITEM_STATES), name="state_valid"),
    Index(None, "batch_id", "state"),
)

visual_asset_job = Table(
    "visual_asset_job",
    metadata,
    _uuid_pk(),
    Column("kind", Text, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'queued'")),
    Column("batch_id", UUID(as_uuid=True), ForeignKey("visual_asset_batch.id")),
    Column("batch_item_id", UUID(as_uuid=True), ForeignKey("visual_asset_batch_item.id")),
    Column("asset_id", UUID(as_uuid=True), ForeignKey("visual_asset.id")),
    Column("version_id", UUID(as_uuid=True), ForeignKey("visual_asset_version.id")),
    Column(
        "fingerprint",
        Text,
        comment="Deterministic identity of the work; the same fingerprint reuses a result",
    ),
    Column("params", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("result", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("reason", Text, comment="The stable code of the last failure or the deferral"),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    Column(
        "next_attempt_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    ),
    Column("lease_owner", Text),
    Column("lease_expires_at", DateTime(timezone=True)),
    Column("generation", Integer, nullable=False, server_default=text("0")),
    Column("created_by", Text, nullable=False),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    _created_at(),
    _updated_at(),
    CheckConstraint(_in("kind", VISUAL_ASSET_JOB_KINDS), name="kind_valid"),
    CheckConstraint(_in("status", VISUAL_ASSET_JOB_STATES), name="status_valid"),
    Index(None, "status", "next_attempt_at"),
    Index(None, "kind"),
    Index(None, "batch_id"),
    Index(None, "version_id"),
    Index(None, "fingerprint"),
)

visual_asset_schedule = Table(
    "visual_asset_schedule",
    metadata,
    _uuid_pk(),
    Column("name", Text, nullable=False),
    Column("cron", Text, nullable=False, comment="Five-field cron in Asia/Jakarta"),
    Column("kind", Text, nullable=False, comment="The job kind a fire creates"),
    Column("params", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("enabled", Boolean, nullable=False, server_default=text("false")),
    Column(
        "last_fire_key",
        Text,
        comment="The scheduled instant already fired, so a repeated tick never doubles a run",
    ),
    Column("last_fired_at", DateTime(timezone=True)),
    Column("next_fire_at", DateTime(timezone=True)),
    Column("created_by", Text, nullable=False),
    _created_at(),
    _updated_at(),
    UniqueConstraint("name"),
    CheckConstraint(_in("kind", VISUAL_ASSET_JOB_KINDS), name="kind_valid"),
    Index(None, "enabled", "next_fire_at"),
)


# --- Visual requirements and asset demands (Visual Asset Studio C01/C02) ----------------------
# A requirement is what one revision of a Video must show; it is derived from the session's
# sidecar (or, for older sessions, from the scene assets they already declare) and is never an
# allowlist: the category and features are free text, and a need with no compatible asset becomes
# a demand instead of a failed session. A demand is the persistent request the owner fulfils, and
# one demand serves every requirement that is compatible with it. A binding freezes the exact
# asset version a package used, so a later quarantine never silently changes what was rendered.

VISUAL_REQUIREMENT_RESOLUTIONS = (
    "unresolved",  # not resolved yet, or resolved to nothing by a disabled feature
    "reusable",  # an approved asset version already satisfies it
    "demand",  # it waits for a demand the owner fulfils
    "satisfied",  # its demand was fulfilled
    "optional_missing",  # optional, and nothing compatible exists; never blocks packaging
    "cancelled",  # the demand or the requirement was cancelled
    "capability_gap",  # required, and nothing can satisfy it; demands are off, reason recorded
    "made",  # the Video's own scenes draw it; never blocks packaging
)
VISUAL_DEMAND_STATES = ("open", "satisfied", "paused", "cancelled")
VISUAL_CANDIDATE_STATES = ("proposed", "approved", "rejected", "quarantined")
VISUAL_PROJECTIONS = ("flat", "layered", "perspective", "any")
VISUAL_FACTUALITY = ("expressive", "documentary", "illustrative", "any")

visual_requirement = Table(
    "visual_requirement",
    metadata,
    _uuid_pk(),
    Column("video_id", Text, ForeignKey("studio_video.video_id"), nullable=False),
    Column("video_revision", Integer, nullable=False),
    Column("requirement_key", Text, nullable=False, comment="Stable inside one Video revision"),
    Column("concept", Text, nullable=False),
    Column("category", Text, nullable=False, comment="character, prop, place, diagram, ..."),
    Column("scene_ids", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("shot_ids", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("required", Boolean, nullable=False, server_default=text("true")),
    Column("projection", Text, nullable=False, server_default=text("'any'")),
    Column("style", Text),
    Column("features", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("actions", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("factuality", Text, nullable=False, server_default=text("'any'")),
    Column("preferred_formats", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("continuity_key", Text),
    Column(
        "source",
        Text,
        nullable=False,
        server_default=text("'sidecar'"),
        comment="sidecar (the session wrote it) or scenes (derived from the declared assets)",
    ),
    Column("resolution", Text, nullable=False, server_default=text("'unresolved'")),
    Column("resolved_version_id", UUID(as_uuid=True), ForeignKey("visual_asset_version.id")),
    Column("demand_id", UUID(as_uuid=True), ForeignKey("visual_demand.id")),
    Column("resolution_reason", Text),
    _created_at(),
    _updated_at(),
    UniqueConstraint("video_id", "video_revision", "requirement_key"),
    CheckConstraint(_in("projection", VISUAL_PROJECTIONS), name="projection_valid"),
    CheckConstraint(_in("factuality", VISUAL_FACTUALITY), name="factuality_valid"),
    CheckConstraint(_in("source", ("sidecar", "scenes")), name="source_valid"),
    CheckConstraint(_in("resolution", VISUAL_REQUIREMENT_RESOLUTIONS), name="resolution_valid"),
    Index("ix_visual_requirement_video", "video_id", "video_revision"),
    Index("ix_visual_requirement_demand", "demand_id"),
)

visual_demand = Table(
    "visual_demand",
    metadata,
    _uuid_pk(),
    Column(
        "fingerprint",
        Text,
        nullable=False,
        comment="Compatibility fingerprint: one open demand per distinct need",
    ),
    Column("concept", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("projection", Text, nullable=False, server_default=text("'any'")),
    Column("style", Text),
    Column("features", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("actions", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("factuality", Text, nullable=False, server_default=text("'any'")),
    Column("preferred_formats", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("state", Text, nullable=False, server_default=text("'open'")),
    Column("priority", Integer, nullable=False, server_default=text("50")),
    Column("waiting_reason", Text),
    Column(
        "search",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        comment="What the automatic search learned: names, tried catalog entries, why it stopped",
    ),
    Column("satisfied_asset_id", UUID(as_uuid=True), ForeignKey("visual_asset.id")),
    Column("satisfied_version_id", UUID(as_uuid=True), ForeignKey("visual_asset_version.id")),
    Column("created_by", Text, nullable=False),
    Column("closed_at", DateTime(timezone=True)),
    _created_at(),
    _updated_at(),
    CheckConstraint(_in("state", VISUAL_DEMAND_STATES), name="state_valid"),
    CheckConstraint("priority >= 0 AND priority <= 100", name="priority_range"),
    Index(None, "state", "priority"),
    Index(
        "ix_visual_demand_pending_fingerprint",
        "fingerprint",
        unique=True,
        postgresql_where=text("state IN ('open', 'paused')"),
    ),
)

visual_demand_candidate = Table(
    "visual_demand_candidate",
    metadata,
    _uuid_pk(),
    Column("demand_id", UUID(as_uuid=True), ForeignKey("visual_demand.id"), nullable=False),
    Column("asset_id", UUID(as_uuid=True), ForeignKey("visual_asset.id"), nullable=False),
    Column("version_id", UUID(as_uuid=True), ForeignKey("visual_asset_version.id"), nullable=False),
    Column("status", Text, nullable=False, server_default=text("'proposed'")),
    Column("note", Text),
    Column("created_by", Text, nullable=False),
    Column("decided_by", Text),
    Column("decided_at", DateTime(timezone=True)),
    _created_at(),
    _updated_at(),
    UniqueConstraint("demand_id", "version_id"),
    CheckConstraint(_in("status", VISUAL_CANDIDATE_STATES), name="status_valid"),
    Index("ix_visual_demand_candidate_demand", "demand_id", "status"),
)

visual_binding = Table(
    "visual_binding",
    metadata,
    _uuid_pk(),
    Column("video_id", Text, ForeignKey("studio_video.video_id"), nullable=False),
    Column("video_revision", Integer, nullable=False),
    Column("requirement_key", Text, nullable=False),
    Column("demand_id", UUID(as_uuid=True), ForeignKey("visual_demand.id")),
    Column("asset_id", UUID(as_uuid=True), ForeignKey("visual_asset.id"), nullable=False),
    Column("version_id", UUID(as_uuid=True), ForeignKey("visual_asset_version.id"), nullable=False),
    Column("artifact_id", UUID(as_uuid=True), ForeignKey("artifact.id"), nullable=False),
    Column("sha256", Text, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    Column("format", Text, nullable=False),
    Column(
        "files",
        JSONB,
        nullable=False,
        server_default=text("'[]'::jsonb"),
        comment="Every file of the version: role, path, sha256, bytes, artifact id",
    ),
    Column("scene_ids", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("continuity_key", Text),
    _created_at(),
    _updated_at(),
    UniqueConstraint("video_id", "video_revision", "requirement_key"),
    CheckConstraint("sha256 " + SHA256_CHECK, name="sha256_format"),
    CheckConstraint("size_bytes >= 0", name="size_not_negative"),
    Index("ix_visual_binding_video", "video_id", "video_revision"),
    Index("ix_visual_binding_version", "version_id"),
)

# --- Skills managed from the dashboard ------------------------------------------------
# System skills live in the runner bundle and stay pinned by runner/provenance.json. A custom
# skill is the same kind of package (SKILL.md plus supporting files), stored as immutable
# versions; each version's files are artifacts in the artifact store. Removing a skill keeps its
# versions so queued, running, and historical productions can still materialize the version they
# pinned.

SKILL_VALIDATION_STATES = ("pending", "validated", "failed")

studio_skill = Table(
    "studio_skill",
    metadata,
    Column("name", Text, primary_key=True, comment="The skill identifier in .claude/skills"),
    Column("enabled", Boolean, nullable=False, server_default=text("false")),
    Column("current_version", Integer),
    Column("source", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("removed_at", DateTime(timezone=True)),
    _created_at(),
    _updated_at(),
    CheckConstraint("name ~ '^[a-z][a-z0-9-]{1,63}$'", name="name_format"),
    CheckConstraint("current_version IS NULL OR current_version >= 1", name="version_positive"),
)

studio_skill_version = Table(
    "studio_skill_version",
    metadata,
    Column("skill_name", Text, ForeignKey("studio_skill.name"), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("digest", Text, nullable=False, comment="SHA-256 of the canonical package manifest"),
    Column("skill_md_sha256", Text, nullable=False, comment="SHA-256 of SKILL.md"),
    Column(
        "manifest",
        JSONB,
        nullable=False,
        comment="Every file of the version: path, sha256, bytes, artifact id",
    ),
    Column("metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column(
        "validation",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        comment="status, findings, validated_at, validated_by",
    ),
    Column("source", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("created_by", Text, nullable=False),
    _created_at(),
    CheckConstraint("version >= 1", name="version_positive"),
    CheckConstraint("digest " + SHA256_CHECK, name="digest_format"),
    CheckConstraint("skill_md_sha256 " + SHA256_CHECK, name="skill_md_sha256_format"),
)
