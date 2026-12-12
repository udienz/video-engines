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


def _drop(database_url: str, name: str) -> None:
    with psycopg.connect(database_url, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _url_for(database_url: str, name: str) -> str:
    return urlunsplit(urlsplit(database_url)._replace(path=f"/{name}"))


@pytest.fixture(scope="session")
def migrated_template() -> Iterator[str]:
    """The name of a database migrated to head once per session, used as a template.

    Running every migration for each test cost about 0.7 s a test; copying a template database is
    far cheaper and gives the same schema.
    """
    database_url = require_env("VE_TEST_DATABASE_URL")
    name = f"ve_tmpl_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(database_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        command.upgrade(alembic_config(_url_for(database_url, name)), "head")
        yield name
    finally:
        _drop(database_url, name)


@pytest.fixture
def fresh_database_url(database_url: str) -> Iterator[str]:
    """A new, empty database for one test, dropped afterwards."""
    name = f"ve_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(database_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield _url_for(database_url, name)
    finally:
        _drop(database_url, name)


@pytest.fixture
def engine(database_url: str, fresh_database_url: str, migrated_template: str) -> Iterator[Engine]:
    """A migrated, empty database for one test, copied from the session template.

    Tests also ask for ``fresh_database_url`` and expect the engine to use that same database, so
    the empty database it created is replaced under the same name by a copy of the template.
    """
    name = urlsplit(fresh_database_url).path.lstrip("/")
    _drop(database_url, name)
    with psycopg.connect(database_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}" TEMPLATE "{migrated_template}"')
    eng = make_engine(fresh_database_url)
    yield eng
    eng.dispose()
