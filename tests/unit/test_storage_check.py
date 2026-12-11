"""The storage readiness check: overlapping requests share a probe; a hung probe fails fast."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import pytest

from ve_orchestrator import artifacts
from ve_shared.health import DependencyCheckError


class SlowStore:
    def __init__(self, seconds: float, gate: threading.Event | None = None) -> None:
        self.seconds, self.gate, self.calls = seconds, gate, 0

    def check(self, **_: Any) -> None:
        self.calls += 1
        if self.gate is not None:
            self.gate.wait(10)
        else:
            time.sleep(self.seconds)


async def test_requests_that_overlap_share_one_probe_and_both_pass() -> None:
    store = SlowStore(0.3)
    check = artifacts.storage_check(store)  # type: ignore[arg-type]

    async def later() -> None:
        await asyncio.sleep(0.1)
        await check.run()  # arrives while the first probe runs

    await asyncio.gather(check.run(), later())
    assert store.calls == 1


async def test_a_probe_stuck_longer_than_the_share_window_fails_later_requests_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(artifacts, "SHARE_PROBE_SECONDS", 0.05)
    gate = threading.Event()
    store = SlowStore(0, gate)
    check = artifacts.storage_check(store)  # type: ignore[arg-type]
    first = asyncio.create_task(check.run())
    await asyncio.sleep(0.2)  # the probe is now older than the window
    started = time.monotonic()
    with pytest.raises(DependencyCheckError):
        await check.run()
    assert time.monotonic() - started < 0.1
    gate.set()
    await first
    await check.run()  # the next probe runs normally
    assert store.calls == 2
