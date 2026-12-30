"""Remove the retired publish.tiktok.zernio.enabled setting.

The managed key is no longer part of the server contract; any stored value is
ignored and must be deleted so it cannot be reactivated. Destinations are not
enabled by this migration: readiness still follows publishing_destination.enabled
and the existing binding/credential checks.

Revision ID: 0048
Revises: 0047
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0048"
down_revision: str | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("DELETE FROM app_setting WHERE key = 'publish.tiktok.zernio.enabled'"))


def downgrade() -> None:
    # The key cannot be restored meaningfully; leave it absent on rollback.
    pass
