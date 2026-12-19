"""The visual asset registry: what the Studio may use in a scene (Visual Asset Studio A03).

Five tables hold the catalog, not the bytes: ``visual_asset`` is the thing itself, and each
``visual_asset_version`` is one set of bytes with its manifest and its files. The bytes stay in
the Artifact Store behind ``artifact_id``; a PROMOTED artifact means the bytes are durable, never
that the asset is approved. Approval is the version's own ``status``.

Two rules the columns cannot express, so they are triggers:

- A version's content is written once. The bytes, the manifest, the format and the source cannot
  change; a correction is a new version. Its status, approver, approval time and reason can.
- A validation is append-only. A failed check stays visible; the answer is a new validation.

A version that is approved cannot be deleted either, so quarantining and deprecating are the ways
to withdraw one.

Revision ID: 0023
Revises: 0022
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "visual_asset",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("slug", sa.Text(), nullable=False, comment="Stable identifier the API addresses"),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "category",
            sa.Text(),
            nullable=False,
            comment="character, place, prop, ... Not a closed enum",
        ),
        sa.Column(
            "tags",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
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
        sa.CheckConstraint(
            "slug ~ '^[a-z][a-z0-9_-]{0,62}$'",
            name=op.f("ck_visual_asset_slug_format"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_visual_asset")),
        sa.UniqueConstraint("slug", name=op.f("uq_visual_asset_slug")),
    )
    op.create_index(op.f("ix_visual_asset_name"), "visual_asset", ["name"], unique=False)
    op.create_index(op.f("ix_visual_asset_category"), "visual_asset", ["category"], unique=False)
    op.create_index(
        op.f("ix_visual_asset_tags"), "visual_asset", ["tags"], unique=False, postgresql_using="gin"
    )

    op.create_table(
        "visual_asset_source",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("creator", sa.Text(), nullable=True),
        sa.Column(
            "license_id",
            sa.Text(),
            nullable=True,
            comment="SPDX or the licence's own identifier (CC0-1.0, CC-BY-4.0)",
        ),
        sa.Column("license_url", sa.Text(), nullable=True),
        sa.Column(
            "attribution",
            sa.Text(),
            nullable=True,
            comment="The credit to reproduce when the asset is used",
        ),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "commercial_use",
            sa.Boolean(),
            nullable=True,
            comment="Null when the licence does not say",
        ),
        sa.Column("redistribution", sa.Boolean(), nullable=True),
        sa.Column("derivative_allowed", sa.Boolean(), nullable=True),
        sa.Column(
            "verification_status",
            sa.Text(),
            server_default=sa.text("'unverified'"),
            nullable=False,
            comment="Whether someone checked the licence and the evidence",
        ),
        sa.Column("checked_by", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "evidence_artifact_id",
            sa.Uuid(),
            nullable=True,
            comment="The screenshot or licence copy that was checked",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "verification_status IN ('unverified', 'verified', 'rejected')",
            name=op.f("ck_visual_asset_source_verification_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["evidence_artifact_id"],
            ["artifact.id"],
            name=op.f("fk_visual_asset_source_evidence_artifact_id_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_visual_asset_source")),
    )

    op.create_table(
        "visual_asset_version",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "artifact_id",
            sa.Uuid(),
            nullable=False,
            comment="The primary bytes; PROMOTED means durable, not that it is approved",
        ),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("format", sa.Text(), nullable=False, comment="glb, gltf, png, wav, ..."),
        sa.Column(
            "manifest",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
            comment="The asset manifest (schema_version, tags, capabilities, files)",
        ),
        sa.Column(
            "status",
            sa.Text(),
            server_default=sa.text("'draft'"),
            nullable=False,
            comment="Registry state; approval is this column, never artifact.state",
        ),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("approved_by", sa.Text(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "reason",
            sa.Text(),
            nullable=True,
            comment="Why the version was quarantined, deprecated or approved",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_visual_asset_version_version_positive")),
        sa.CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_visual_asset_version_sha256_format")
        ),
        sa.CheckConstraint(
            "format ~ '^[a-z][a-z0-9_-]{0,62}$'", name=op.f("ck_visual_asset_version_format_valid")
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'approved', 'quarantined', 'deprecated')",
            name=op.f("ck_visual_asset_version_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["visual_asset.id"],
            name=op.f("fk_visual_asset_version_asset_id_visual_asset"),
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifact.id"],
            name=op.f("fk_visual_asset_version_artifact_id_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["visual_asset_source.id"],
            name=op.f("fk_visual_asset_version_source_id_visual_asset_source"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_visual_asset_version")),
        sa.UniqueConstraint(
            "asset_id", "version", name=op.f("uq_visual_asset_version_asset_id_version")
        ),
    )
    op.create_index(
        op.f("ix_visual_asset_version_asset_id"), "visual_asset_version", ["asset_id"], unique=False
    )
    op.create_index(
        op.f("ix_visual_asset_version_status"), "visual_asset_version", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_visual_asset_version_sha256"), "visual_asset_version", ["sha256"], unique=False
    )

    op.create_table(
        "visual_asset_file",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column(
            "role", sa.Text(), nullable=False, comment="Which part of the asset this file is"
        ),
        sa.Column(
            "relative_path",
            sa.Text(),
            nullable=False,
            comment="Path inside the asset, relative and without any parent traversal",
        ),
        sa.Column("artifact_id", sa.Uuid(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('source', 'model', 'image', 'texture', 'preview', 'audio', 'document')",
            name=op.f("ck_visual_asset_file_role_valid"),
        ),
        sa.CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_visual_asset_file_sha256_format")
        ),
        sa.CheckConstraint("bytes >= 0", name=op.f("ck_visual_asset_file_bytes_not_negative")),
        sa.CheckConstraint(
            "relative_path <> '' AND relative_path !~ '^/' AND relative_path !~ '(^|/)\\.\\.(/|$)'",
            name=op.f("ck_visual_asset_file_relative_path_relative"),
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifact.id"],
            name=op.f("fk_visual_asset_file_artifact_id_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["visual_asset_version.id"],
            name=op.f("fk_visual_asset_file_version_id_visual_asset_version"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_visual_asset_file")),
        sa.UniqueConstraint(
            "version_id",
            "relative_path",
            name=op.f("uq_visual_asset_file_version_id_relative_path"),
        ),
    )
    op.create_index(
        op.f("ix_visual_asset_file_version_id"), "visual_asset_file", ["version_id"], unique=False
    )
    op.create_index(
        op.f("ix_visual_asset_file_artifact_id"), "visual_asset_file", ["artifact_id"], unique=False
    )

    op.create_table(
        "visual_asset_validation",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column(
            "validator_version",
            sa.Text(),
            nullable=False,
            comment="What ran, including its version",
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "report_artifact_id",
            sa.Uuid(),
            nullable=True,
            comment="The report the detail summarises, when there is one",
        ),
        sa.Column(
            "reviewer",
            sa.Text(),
            nullable=True,
            comment="Set when a person ran or confirmed the check",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('technical', 'visual', 'semantic')",
            name=op.f("ck_visual_asset_validation_kind_valid"),
        ),
        sa.CheckConstraint(
            "result IN ('pass', 'warn', 'fail')",
            name=op.f("ck_visual_asset_validation_result_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["report_artifact_id"],
            ["artifact.id"],
            name=op.f("fk_visual_asset_validation_report_artifact_id_artifact"),
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["visual_asset_version.id"],
            name=op.f("fk_visual_asset_validation_version_id_visual_asset_version"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_visual_asset_validation")),
    )
    op.create_index(
        op.f("ix_visual_asset_validation_version_id"),
        "visual_asset_validation",
        ["version_id"],
        unique=False,
    )

    # A version's content is written once; only its review state may move.
    op.execute(
        """
        CREATE FUNCTION ve_visual_asset_version_immutable()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.asset_id <> OLD.asset_id
                OR NEW.version <> OLD.version
                OR NEW.artifact_id <> OLD.artifact_id
                OR NEW.sha256 <> OLD.sha256
                OR NEW.format <> OLD.format
                OR NEW.manifest IS DISTINCT FROM OLD.manifest
                OR NEW.source_id IS DISTINCT FROM OLD.source_id
                OR NEW.created_by <> OLD.created_by
                OR NEW.created_at <> OLD.created_at THEN
                RAISE EXCEPTION USING ERRCODE = '23000',
                    MESSAGE = 've.visual_asset_version_immutable: a version''s content is written once; '
                              'correct it with a new version';
            END IF;
            IF OLD.status = 'approved' AND NEW.status = 'draft' THEN
                RAISE EXCEPTION USING ERRCODE = '23000',
                    MESSAGE = 've.visual_asset_version_status: an approved version is quarantined or '
                              'deprecated, never returned to draft';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER visual_asset_version_guard
        BEFORE UPDATE ON visual_asset_version
        FOR EACH ROW EXECUTE FUNCTION ve_visual_asset_version_immutable()
        """
    )
    op.execute(
        """
        CREATE FUNCTION ve_visual_asset_version_guard_delete()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF OLD.status = 'approved' THEN
                RAISE EXCEPTION USING ERRCODE = '23000',
                    MESSAGE = 've.visual_asset_version_approved_delete: an approved version is '
                              'deprecated, not deleted';
            END IF;
            RETURN OLD;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER visual_asset_version_no_delete
        BEFORE DELETE ON visual_asset_version
        FOR EACH ROW EXECUTE FUNCTION ve_visual_asset_version_guard_delete()
        """
    )

    # A version's files are a set: replacing one means a new version.
    op.execute(
        """
        CREATE FUNCTION ve_visual_asset_file_immutable()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION USING ERRCODE = '23000',
                MESSAGE = 've.visual_asset_file_immutable: the files of a version are written once; '
                          'correct them with a new version';
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER visual_asset_file_guard
        BEFORE UPDATE ON visual_asset_file
        FOR EACH ROW EXECUTE FUNCTION ve_visual_asset_file_immutable()
        """
    )

    # A validation is append-only: a failed check stays visible, the answer is a new validation.
    op.execute(
        """
        CREATE FUNCTION ve_visual_asset_validation_append_only()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION USING ERRCODE = '23000',
                MESSAGE = 've.visual_asset_validation_append_only: a validation is never changed or '
                          'deleted; record the new result as another validation';
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER visual_asset_validation_append_only
        BEFORE UPDATE OR DELETE ON visual_asset_validation
        FOR EACH ROW EXECUTE FUNCTION ve_visual_asset_validation_append_only()
        """
    )


def downgrade() -> None:
    raise NotImplementedError("migrations are forward-only")
