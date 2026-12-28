"""Shared publishing accounts, staged uploads, and a narrower finality guard.

``publishing_account`` is one login at a platform that several destinations may use: one
Instagram account serves more than one brand. YouTube destinations keep their own credential.

``publication_attempt`` learns the two moments a staged platform needs to survive a crash: which
container holds the bytes, and when publishing it was asked for. ``PROCESSING`` is the state in
between, where nothing is public yet.

The finality guard lets the owner send the very bytes that made a video final, or a protected copy
of the same master, to a platform other than YouTube. Revisions, new content, automatic approvals
and a second YouTube upload stay refused (docs/architecture/video-finality.md).

Revision ID: 0044
Revises: 0043
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FINAL_OF_INSTANCE = """
    SELECT v.video_id FROM intake_record r
    JOIN video_package vp
      ON vp.package_id = r.package_id AND vp.package_revision = r.package_revision
    JOIN video v ON v.video_id = vp.video_id
    WHERE r.workflow_instance_id = {instance} AND v.finalized_at IS NOT NULL
"""
_BY_APPROVAL = "(SELECT a.workflow_instance_id FROM approval a WHERE a.id = NEW.approval_id)"

# 0043: only an approval given before the video became final, of the same bytes.
_PLANNED = """
    AND NOT EXISTS (
        SELECT 1 FROM approval a
        JOIN publication f ON f.id = v.final_publication_id
        WHERE a.id = NEW.approval_id AND a.decision = 'APPROVED'
          AND a.artifact_id = f.artifact_id AND a.created_at <= v.finalized_at)
"""
# The published bytes, or a protected copy of the master they came from, to another platform.
_ELSEWHERE = """
    AND NOT EXISTS (
        SELECT 1 FROM publication f
        JOIN publishing_destination d ON d.id = NEW.destination AND d.platform <> 'youtube'
        LEFT JOIN media_protection fm ON fm.protected_artifact_id = f.artifact_id
        LEFT JOIN media_protection am ON am.protected_artifact_id = NEW.artifact_id
        WHERE f.id = v.final_publication_id AND {decision} = 'APPROVED'
          AND (NEW.artifact_id = f.artifact_id
               OR am.source_artifact_id IN (f.artifact_id, fm.source_artifact_id)))
"""
_DECISION = "(SELECT a.decision FROM approval a WHERE a.id = NEW.approval_id)"


def _guard(approval: str, handoff: str) -> str:
    by_instance = _FINAL_OF_INSTANCE.format(instance="NEW.workflow_instance_id") + approval
    by_approval = _FINAL_OF_INSTANCE.format(instance=_BY_APPROVAL) + handoff
    return f"""
        CREATE OR REPLACE FUNCTION ve_reject_final_video() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            final_video text;
        BEGIN
            IF TG_TABLE_NAME = 'video_package' THEN
                SELECT video_id INTO final_video FROM video
                WHERE video_id = NEW.video_id AND finalized_at IS NOT NULL;
            ELSIF TG_TABLE_NAME = 'approval' THEN
                IF NEW.decision NOT IN ('APPROVED', 'AUTO_APPROVED') THEN
                    RETURN NEW;
                END IF;
                {by_instance} INTO final_video;
            ELSE
                {by_approval} INTO final_video;
            END IF;
            IF final_video IS NOT NULL THEN
                RAISE EXCEPTION USING ERRCODE = '23000',
                    MESSAGE = 've.video_final: video ' || final_video || ' is final';
            END IF;
            RETURN NEW;
        END
        $$
    """  # noqa: S608 - fixed fragments only


def _states(*names: str) -> str:
    return "state IN (" + ", ".join(f"'{name}'" for name in names) + ")"


_BEFORE = ("UPLOADING", "RETRY_WAIT", "PUBLISHED", "FAILED", "UNCERTAIN")


def _replace_states(*names: str) -> None:
    name = op.f("ck_publication_attempt_state_valid")
    op.drop_constraint(name, "publication_attempt", type_="check")
    op.create_check_constraint(name, "publication_attempt", _states(*names))


def upgrade() -> None:
    op.create_table(
        "publishing_account",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("platform", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column(
            "remote_id", sa.Text(), comment="The platform's ID of the account, once verified"
        ),
        sa.Column("handle", sa.Text(), comment="The public name the platform shows"),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column(
            "token_expires_at",
            sa.DateTime(timezone=True),
            comment="When the platform said the token ends; NULL when it does not",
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
        sa.UniqueConstraint("id", "platform"),
        sa.UniqueConstraint("platform", "remote_id"),
        sa.CheckConstraint("id ~ '^[a-z][a-z0-9_-]{0,62}$'", name="id_format"),
        sa.CheckConstraint("platform = 'instagram'", name="platform_valid"),
        sa.CheckConstraint("length(label) BETWEEN 1 AND 80", name="label_length"),
        sa.CheckConstraint(
            "(remote_id IS NULL) = (verified_at IS NULL)", name="verified_has_remote_id"
        ),
        comment="One login at a platform, shared by the destinations that name it",
    )
    op.add_column(
        "publishing_destination",
        sa.Column("account_id", sa.Text(), comment="The shared account it publishes through"),
    )
    op.create_foreign_key(
        op.f("fk_publishing_destination_account_id_publishing_account"),
        "publishing_destination",
        "publishing_account",
        ["account_id", "platform"],
        ["id", "platform"],
    )

    op.alter_column("oauth_flow", "destination_id", nullable=True)
    op.add_column("oauth_flow", sa.Column("account_id", sa.Text()))
    op.create_foreign_key(
        op.f("fk_oauth_flow_account_id_publishing_account"),
        "oauth_flow",
        "publishing_account",
        ["account_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        op.f("ck_oauth_flow_one_target"),
        "oauth_flow",
        "(destination_id IS NULL) <> (account_id IS NULL)",
    )

    op.add_column(
        "publication_attempt",
        sa.Column("account_remote_id", sa.Text(), comment="The platform account the bytes went to"),
    )
    op.add_column(
        "publication_attempt",
        sa.Column("container_id", sa.Text(), comment="The unpublished upload at the platform"),
    )
    op.add_column(
        "publication_attempt", sa.Column("container_created_at", sa.DateTime(timezone=True))
    )
    op.add_column(
        "publication_attempt",
        sa.Column(
            "publish_requested_at",
            sa.DateTime(timezone=True),
            comment="Set before publishing is asked for: from then on a second post is possible",
        ),
    )
    op.add_column(
        "publication_attempt",
        sa.Column("checks", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "publication_attempt",
        sa.Column("sent_caption", sa.Text(), comment="The caption as sent, to recognize the post"),
    )
    _replace_states("UPLOADING", "PROCESSING", "RETRY_WAIT", "PUBLISHED", "FAILED", "UNCERTAIN")
    op.create_check_constraint(
        op.f("ck_publication_attempt_processing_has_container"),
        "publication_attempt",
        "state <> 'PROCESSING' OR container_id IS NOT NULL",
    )
    op.create_check_constraint(
        op.f("ck_publication_attempt_publish_has_container"),
        "publication_attempt",
        "publish_requested_at IS NULL OR container_id IS NOT NULL",
    )
    op.execute(
        _guard(_ELSEWHERE.format(decision="NEW.decision"), _ELSEWHERE.format(decision=_DECISION))
    )


def downgrade() -> None:
    op.execute(_guard("", _PLANNED))
    op.drop_constraint(
        op.f("ck_publication_attempt_publish_has_container"), "publication_attempt", type_="check"
    )
    op.drop_constraint(
        op.f("ck_publication_attempt_processing_has_container"),
        "publication_attempt",
        type_="check",
    )
    # The older code cannot follow a container: the owner decides what became of it.
    op.execute("UPDATE publication_attempt SET state = 'UNCERTAIN' WHERE state = 'PROCESSING'")
    _replace_states(*_BEFORE)
    for column in (
        "sent_caption",
        "checks",
        "publish_requested_at",
        "container_created_at",
        "container_id",
        "account_remote_id",
    ):
        op.drop_column("publication_attempt", column)
    op.execute("DELETE FROM oauth_flow WHERE destination_id IS NULL")
    op.drop_constraint(op.f("ck_oauth_flow_one_target"), "oauth_flow", type_="check")
    op.drop_column("oauth_flow", "account_id")
    op.alter_column("oauth_flow", "destination_id", nullable=False)
    op.drop_column("publishing_destination", "account_id")
    op.drop_table("publishing_account")
