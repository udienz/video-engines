"""QC results, owner approvals, and publishing handoffs.

Revision ID: 0007
Revises: 0006
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SHA256 = "~ '^[0-9a-f]{64}$'"


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "qc_result",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("task_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attempt_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_artifact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("subject_artifact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("checker", sa.Text(), nullable=False),
        sa.Column("checker_version", sa.Text(), nullable=False),
        sa.Column("verdict", sa.Text(), nullable=False),
        sa.Column("findings", postgresql.JSONB(), nullable=False),
        _created_at(),
        sa.CheckConstraint("verdict IN ('PASS', 'FAIL')", name=op.f("ck_qc_result_verdict_valid")),
        sa.ForeignKeyConstraint(
            ["task_id"], ["task_instance.id"], name=op.f("fk_qc_result_task_id_task_instance")
        ),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_qc_result")),
        sa.UniqueConstraint("report_artifact_id", name=op.f("uq_qc_result_report_artifact_id")),
        comment="One row per accepted QC report. Immutable",
    )
    op.create_index(op.f("ix_qc_result_subject_artifact_id"), "qc_result", ["subject_artifact_id"])
    op.create_index(op.f("ix_qc_result_task_id"), "qc_result", ["task_id"])

    op.create_table(
        "approval",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("workflow_instance_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("artifact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("artifact_sha256", sa.Text(), nullable=False),
        sa.Column("destination", sa.Text(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column(
            "decided_by", sa.Text(), nullable=False, comment="OIDC sub of the person who decided"
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "qc_result_ids",
            postgresql.JSONB(),
            nullable=False,
            comment="QC evidence at decision time",
        ),
        _created_at(),
        sa.CheckConstraint(
            "decision IN ('APPROVED', 'REJECTED')", name=op.f("ck_approval_decision_valid")
        ),
        sa.CheckConstraint(
            "destination ~ '^[a-z][a-z0-9_-]{0,62}$'",
            name=op.f("ck_approval_destination_format"),
        ),
        sa.CheckConstraint(
            f"artifact_sha256 {SHA256}", name=op.f("ck_approval_artifact_sha256_format")
        ),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id"],
            ["workflow_instance.id"],
            name=op.f("fk_approval_workflow_instance_id_workflow_instance"),
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["artifact.id"], name=op.f("fk_approval_artifact_id_artifact")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval")),
        sa.UniqueConstraint(
            "id",
            "artifact_id",
            "destination",
            name=op.f("uq_approval_id_artifact_id_destination"),
        ),
        comment="Owner decisions, append-only; the latest per artifact and destination governs",
    )
    op.create_index(
        op.f("ix_approval_artifact_id_destination_id"),
        "approval",
        ["artifact_id", "destination", "id"],
    )

    op.create_table(
        "publication",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("approval_id", sa.BigInteger(), nullable=False),
        sa.Column("artifact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("destination", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        _created_at(),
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
    for statement in TRIGGERS:
        op.execute(statement)


# The gate lives in the database too, so no code path can publish without an approval. The
# advisory lock serializes decisions and handoffs of one artifact and destination; the
# application takes the same lock (ve_orchestrator.publication).
TRIGGERS = [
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
