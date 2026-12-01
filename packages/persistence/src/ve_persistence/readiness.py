"""Readiness check: the database schema matches the migrations in this code."""

from __future__ import annotations

import psycopg
from alembic.script import ScriptDirectory

from ve_persistence.migrate import alembic_config, code_head
from ve_shared.health import DependencyCheck, DependencyCheckError

SCHEMA_OUTDATED = "dependency.schema_outdated"
SCHEMA_MISSING = "dependency.schema_missing"
SCHEMA_AHEAD = "dependency.schema_unknown_revision"


def schema_check(url: str, timeout: float) -> DependencyCheck:
    expected = code_head()

    async def run() -> None:
        async with await psycopg.AsyncConnection.connect(
            url, connect_timeout=max(1, int(timeout))
        ) as conn:
            cursor = await conn.execute("SELECT to_regclass('public.alembic_version')")
            row = await cursor.fetchone()
            if row is None or row[0] is None:
                raise DependencyCheckError(SCHEMA_MISSING)
            cursor = await conn.execute("SELECT version_num FROM alembic_version")
            current = await cursor.fetchone()
        if current is None:
            raise DependencyCheckError(SCHEMA_MISSING)
        if current[0] != expected:
            # A revision we do not know means the database is newer than this code.
            raise DependencyCheckError(SCHEMA_OUTDATED if _is_known(current[0]) else SCHEMA_AHEAD)

    return DependencyCheck("schema", run)


def _is_known(revision: str) -> bool:
    script = ScriptDirectory.from_config(alembic_config())
    return any(rev.revision == revision for rev in script.walk_revisions())
