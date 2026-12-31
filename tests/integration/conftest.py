"""Fixtures for tests that need a real PostgreSQL and Redis.

Set VE_TEST_DATABASE_URL (a role that may CREATE DATABASE) and VE_TEST_REDIS_URL.
CI also sets VE_REQUIRE_INTEGRATION=1 so missing variables fail instead of skip.

Parallel runs (pytest-xdist, ``-n``): every worker process builds its own template database, creates
its own test databases (unique names), and uses its own Redis logical database (``/N`` for worker
``gwN``), so workers share nothing but the PostgreSQL and Redis servers.
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from alembic import command
from sqlalchemy import Engine

from ve_persistence.db import make_engine
from ve_persistence.migrate import alembic_config

# Registering four models per API start is the subject of one test, not a cost of every other.
os.environ.setdefault("VE_VISUAL_SEED_HUMANOIDS", "0")
# Tests start from an empty Studio; test_auth_users proves the seeding itself.
os.environ.setdefault("VE_SEED_DEFAULTS", "0")
# The coordinator thread would race the tests that drive its passes themselves, and it searches
# public catalogs.
os.environ.setdefault("VE_VISUAL_JOBS_ENABLED", "0")
# Publication tests use unprotected outputs; test_media_protection turns this back on.
os.environ.setdefault("VE_MEDIA_PROTECTION", "0")

REDIS_DATABASES = 16  # a default Redis has databases 0 to 15


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if value:
        return value
    if os.environ.get("VE_REQUIRE_INTEGRATION") == "1":
        pytest.fail(f"{name} is not set but VE_REQUIRE_INTEGRATION=1")
    pytest.skip(f"{name} is not set")


def worker_number() -> int | None:
    """The xdist worker number (``gw3`` is 3), or None when the run is not parallel."""
    worker = os.environ.get("PYTEST_XDIST_WORKER", "")
    return int(worker.removeprefix("gw")) if worker.startswith("gw") else None


@pytest.fixture(autouse=True)
def no_shipped_library(monkeypatch: pytest.MonkeyPatch) -> None:
    """A coordinator pass in a test never downloads the scientific library that ships with it."""
    monkeypatch.setattr("ve_api.visual_assets.science.catalogue", tuple)


@pytest.fixture
def database_url() -> str:
    return require_env("VE_TEST_DATABASE_URL")


@pytest.fixture
def redis_url() -> str:
    """VE_TEST_REDIS_URL, with the logical database of this xdist worker when the run is parallel."""
    url = require_env("VE_TEST_REDIS_URL")
    number = worker_number()
    if number is None:
        return url
    return urlunsplit(urlsplit(url)._replace(path=f"/{number % REDIS_DATABASES}"))


def _url_for(database_url: str, name: str) -> str:
    return urlunsplit(urlsplit(database_url)._replace(path=f"/{name}"))


class Dropper:
    """Drops databases on a few background threads so that no test waits for ``DROP DATABASE``.

    ``DROP DATABASE ... WITH (FORCE)`` waits for a checkpoint and costs 85 ms or more; several
    threads let concurrent drops share checkpoints, so the queue does not outlive the tests. Each
    database name is unique and its test is over, so nothing can see it half dropped. A failed drop
    must not fail a test: it is retried once at the end of the session and then only reported.
    """

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.failed: list[str] = []
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="database-dropper")

    def drop(self, name: str) -> None:
        self.pool.submit(self._drop_or_remember, name)

    def _drop_now(self, name: str) -> bool:
        try:
            with psycopg.connect(self.database_url, autocommit=True) as admin:
                admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        except psycopg.Error:
            return False
        return True

    def _drop_or_remember(self, name: str) -> None:
        if not self._drop_now(name):
            self.failed.append(name)

    def finish(self) -> None:
        self.pool.shutdown(wait=True)
        for name in self.failed:
            if not self._drop_now(name):
                print(f"could not drop the test database {name}", file=sys.stderr)


@pytest.fixture(scope="session")
def dropper() -> Iterator[Dropper]:
    instance = Dropper(require_env("VE_TEST_DATABASE_URL"))
    yield instance
    instance.finish()


@pytest.fixture(scope="session")
def migrated_template(dropper: Dropper) -> Iterator[str]:
    """The name of a database migrated to head once per session (and per xdist worker).

    Running every migration for each test cost about 0.7 s a test; copying a template database is
    far cheaper and gives the same schema.
    """
    database_url = require_env("VE_TEST_DATABASE_URL")
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    name = f"ve_tmpl_{worker}_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(database_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        command.upgrade(alembic_config(_url_for(database_url, name)), "head")
        yield name
    finally:
        dropper.drop(name)


@pytest.fixture
def fresh_database_url(
    database_url: str, migrated_template: str, dropper: Dropper
) -> Iterator[str]:
    """A migrated database for one test, copied from the session template and dropped afterwards."""
    name = f"ve_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(database_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}" TEMPLATE "{migrated_template}"')
    try:
        yield _url_for(database_url, name)
    finally:
        dropper.drop(name)


@pytest.fixture
def empty_database_url(database_url: str, dropper: Dropper) -> Iterator[str]:
    """A new database with no tables, for tests of the migrations and of a missing schema."""
    name = f"ve_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(database_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield _url_for(database_url, name)
    finally:
        dropper.drop(name)


@pytest.fixture
def engine(fresh_database_url: str) -> Iterator[Engine]:
    """An engine on the migrated database of ``fresh_database_url`` (the same database)."""
    eng = make_engine(fresh_database_url)
    yield eng
    eng.dispose()
