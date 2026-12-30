"""Store the completed Zernio media URL so post creation can be retried after a crash.

The orchestrator must persist the URL returned by ``media.complete_media_upload`` before
creating the post; a retry after a crash or rate limit reuses the same URL and idempotency
key. The presigned upload URL is never stored.

Revision ID: 0047
Revises: 0046
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "zernio_upload",
        sa.Column(
            "media_url",
            sa.Text(),
            comment="HTTPS media URL from complete; never the presigned upload URL",
        ),
    )
    op.create_check_constraint(
        op.f("ck_zernio_upload_media_url_format"),
        "zernio_upload",
        r"media_url IS NULL OR media_url ~ '^https://media\.zernio\.com/[A-Za-z0-9_./-]+$'",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_zernio_upload_media_url_format"), "zernio_upload", type_="check")
    op.drop_column("zernio_upload", "media_url")
