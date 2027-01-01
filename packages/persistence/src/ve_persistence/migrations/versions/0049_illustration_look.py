"""Remember that a library illustration was looked at, once for the life of the picture.

An AI picture made before the look existed can be reused by a later Video. The first Video that
uses it has it looked at; the answer is kept by the picture's hash so no later Video asks again.

Revision ID: 0049
Revises: 0048
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0049"
down_revision: str | None = "0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE TABLE illustration_look ("
            "sha256 text PRIMARY KEY, "
            "problem text, "
            "looked_at timestamptz NOT NULL DEFAULT now(), "
            "CONSTRAINT ck_illustration_look_sha256_format CHECK (sha256 ~ '^[0-9a-f]{64}$'))"
        )
    )
    op.execute(
        sa.text(
            "COMMENT ON TABLE illustration_look IS "
            "'A library illustration looked at once: the problem found, or none'"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE illustration_look"))
