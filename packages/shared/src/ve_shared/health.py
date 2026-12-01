"""Dependency checks for readiness.

Liveness (``/healthz``) only says the process is running. Readiness
(``/readyz``) says the service can accept work, which requires its
dependencies to answer within a bounded timeout.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

import psycopg
import redis.asyncio as redis_asyncio

CheckFn = Callable[[], Awaitable[None]]


class DependencyCheckError(Exception):
    """Raised by a check to report a specific, stable reason code."""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class DependencyCheck:
    name: str
    run: CheckFn


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    reason_code: str | None
    error_type: str | None
    duration_ms: int


async def _run_one(check: DependencyCheck, limit_seconds: float) -> CheckResult:
    started = time.monotonic()
    reason: str | None = None
    error_type: str | None = None
    try:
        async with asyncio.timeout(limit_seconds):
            await check.run()
    except TimeoutError:
        reason = "dependency.timeout"
    except DependencyCheckError as exc:
        reason = exc.reason_code
    except Exception as exc:  # any failure means "not ready"; details stay out of the response
        reason = "dependency.unavailable"
        error_type = type(exc).__name__
    duration_ms = int((time.monotonic() - started) * 1000)
    return CheckResult(check.name, reason is None, reason, error_type, duration_ms)


async def run_checks(checks: Sequence[DependencyCheck], limit_seconds: float) -> list[CheckResult]:
    """Run all checks concurrently, each bounded by ``limit_seconds``."""
    return list(await asyncio.gather(*(_run_one(c, limit_seconds) for c in checks)))


def postgres_check(url: str, timeout: float) -> DependencyCheck:
    async def run() -> None:
        connect_timeout = max(1, int(timeout))
        async with await psycopg.AsyncConnection.connect(
            url, connect_timeout=connect_timeout
        ) as conn:
            await conn.execute("SELECT 1")

    return DependencyCheck("postgres", run)


def redis_check(url: str, timeout: float) -> DependencyCheck:
    async def run() -> None:
        client = redis_asyncio.Redis.from_url(
            url, socket_connect_timeout=timeout, socket_timeout=timeout
        )
        try:
            await client.ping()
        finally:
            await client.aclose()

    return DependencyCheck("redis", run)
