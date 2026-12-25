"""Let a Studio credential carry the scope ``editorial_submit``.

An external agent uses such a token to send a finished editorial package (EEI-01). Additive: no
existing credential changes. The downgrade removes these tokens, because the older check refuses
the scope; the requests made with them stay.

Revision ID: 0039
Revises: 0038
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT = "scopes_valid"
TABLE = "studio_runner_credential"
OLD = "('runner', 'request')"
NEW = "('runner', 'request', 'editorial_submit')"
COMMENT = "One of runner, request"


def _apply(scopes: str, comment: str, previous: str) -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, f"scopes IN {scopes}")
    op.alter_column(TABLE, "scopes", comment=comment, existing_comment=previous)


def upgrade() -> None:
    _apply(NEW, f"{COMMENT}, editorial_submit", COMMENT)


def downgrade() -> None:
    op.execute(f"DELETE FROM {TABLE} WHERE scopes = 'editorial_submit'")  # noqa: S608
    _apply(OLD, COMMENT, f"{COMMENT}, editorial_submit")
