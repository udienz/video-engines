"""Fixtures for tests that need a real PostgreSQL and Redis.

Set VE_TEST_DATABASE_URL (a role that may CREATE DATABASE) and VE_TEST_REDIS_URL.
CI also sets VE_REQUIRE_INTEGRATION=1 so missing variables fail instead of skip.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from alembic import command
from sqlalchemy import Engine

from ve_persistence.db import make_engine
from ve_persistence.migrate import alembic_config


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if value:
        return value
    if os.environ.get("VE_REQUIRE_INTEGRATION") == "1":
        pytest.fail(f"{name} is not set but VE_REQUIRE_INTEGRATION=1")
    pytest.skip(f"{name} is not set")


@pytest.fixture
def database_url() -> str:
    return require_env("VE_TEST_DATABASE_URL")


@pytest.fixture
def redis_url() -> str:
    return require_env("VE_TEST_REDIS_URL")


@pytest.fixture
def fresh_database_url(database_url: str) -> Iterator[str]:
    """A new, empty database for one test, dropped afterwards."""
    name = f"ve_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(database_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    parts = urlsplit(database_url)
    try:
        yield urlunsplit(parts._replace(path=f"/{name}"))
    finally:
        with psycopg.connect(database_url, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def engine(fresh_database_url: str) -> Iterator[Engine]:
    """A migrated, empty database for one test."""
    command.upgrade(alembic_config(fresh_database_url), "head")
    eng = make_engine(fresh_database_url)
    yield eng
    eng.dispose()
