"""Workers never get a database or broker client (decision: dispatch agent, rule 1 and 3)."""

from __future__ import annotations

import contextlib
import re
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, requires

FORBIDDEN = {
    "psycopg",
    "psycopg-binary",
    "sqlalchemy",
    "alembic",
    "redis",
    "dramatiq",
    "ve-persistence",
    "ve-orchestrator",
    "ve-shared",
    "ve-worker-gateway",
    "ve-dispatch-agent",
}


def closure(package: str, seen: set[str] | None = None) -> set[str]:
    seen = seen if seen is not None else set()
    for requirement in requires(package) or []:
        if "extra ==" in requirement:
            continue
        name = re.split(r"[ ;<>=!\[(~]", requirement, maxsplit=1)[0].lower().replace("_", "-")
        if name not in seen:
            seen.add(name)
            with contextlib.suppress(PackageNotFoundError):  # no metadata, nothing to add
                closure(name, seen)
    return seen


def test_the_worker_packages_do_not_depend_on_a_database_or_broker_client() -> None:
    for package in ("ve-worker-sdk", "ve-worker-dev", "ve-worker-media", "ve-worker-render"):
        assert closure(package) & FORBIDDEN == set(), package


def test_importing_a_worker_loads_no_database_or_broker_code() -> None:
    code = (
        "import sys, ve_worker, ve_worker_dev.echo, ve_worker_media.adapter, "
        "ve_worker_render.adapter; "
        "bad = sorted(m for m in sys.modules if m.split('.')[0] in "
        "{'psycopg', 'sqlalchemy', 'redis', 'dramatiq', 've_persistence', 've_orchestrator', 've_shared'}); "
        "print(bad)"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "[]"
