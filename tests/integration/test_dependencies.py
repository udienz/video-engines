"""Readiness against a real PostgreSQL and Redis.

Set VE_TEST_DATABASE_URL and VE_TEST_REDIS_URL to run. CI also sets
VE_REQUIRE_INTEGRATION=1 so a missing database fails the run instead of
silently skipping it.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from ve_orchestrator.app import create_app
from ve_orchestrator.config import OrchestratorSettings
from ve_shared.config import load_settings
from ve_shared.health import postgres_check, redis_check, run_checks

pytestmark = pytest.mark.integration


def _require(name: str) -> str:
    value = os.environ.get(name)
    if value:
        return value
    if os.environ.get("VE_REQUIRE_INTEGRATION") == "1":
        pytest.fail(f"{name} is not set but VE_REQUIRE_INTEGRATION=1")
    pytest.skip(f"{name} is not set")


@pytest.fixture
def database_url() -> str:
    return _require("VE_TEST_DATABASE_URL")


@pytest.fixture
def redis_url() -> str:
    return _require("VE_TEST_REDIS_URL")


async def test_real_dependencies_answer(database_url: str, redis_url: str) -> None:
    results = await run_checks(
        [postgres_check(database_url, 2.0), redis_check(redis_url, 2.0)], 3.0
    )
    assert [(r.name, r.ok) for r in results] == [("postgres", True), ("redis", True)]


async def test_unreachable_postgres_is_not_ready() -> None:
    (result,) = await run_checks(
        [postgres_check("postgresql://nobody:x@127.0.0.1:1/none", 1.0)], 2.0
    )
    assert not result.ok
    assert result.reason_code in {"dependency.unavailable", "dependency.timeout"}


def test_orchestrator_readyz_with_real_dependencies(
    database_url: str, redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VE_DATABASE_URL", database_url)
    monkeypatch.setenv("VE_REDIS_URL", redis_url)
    client = TestClient(create_app(load_settings(OrchestratorSettings)))
    response = client.get("/readyz")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ready"
