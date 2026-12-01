"""Where a dispatch message meets the worker it is for.

Workers long-poll the agent; the consumer offers each message. A message is delivered
to a waiting worker (the one named in the message, or any when it names none) and is
refused when no such worker asks within the hand-off window. Refusing is safe: PostgreSQL
reconciliation in the Orchestrator re-dispatches work nobody claimed.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Any

Message = dict[str, Any]


class Rendezvous:
    def __init__(self) -> None:
        self._waiters: deque[tuple[str, asyncio.Future[Message]]] = deque()
        self._changed = asyncio.Event()

    @property
    def waiting(self) -> int:
        return sum(1 for _, f in self._waiters if not f.done())

    async def wait_for_message(self, worker_id: str, wait_seconds: float) -> Message | None:
        """A worker asks for its next wake-up. None means nothing came in time."""
        future: asyncio.Future[Message] = asyncio.get_running_loop().create_future()
        entry = (worker_id, future)
        self._waiters.append(entry)
        self._changed.set()
        try:
            return await asyncio.wait_for(future, wait_seconds)
        except TimeoutError:
            return None
        finally:
            if not future.done():
                future.cancel()
            if entry in self._waiters:
                self._waiters.remove(entry)

    def _take(self, worker_id: str | None) -> asyncio.Future[Message] | None:
        for entry in list(self._waiters):
            waiter, future = entry
            if future.done():
                self._waiters.remove(entry)
            elif worker_id is None or waiter == worker_id:
                self._waiters.remove(entry)
                return future
        return None

    async def offer(self, message: Message, wait_seconds: float) -> bool:
        """Hand a message to a matching waiting worker, waiting up to ``wait_seconds`` for one."""
        worker_id = message.get("worker_id")
        deadline = time.monotonic() + wait_seconds
        while True:
            self._changed.clear()
            future = self._take(worker_id)
            if future is not None:
                future.set_result(message)
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                await asyncio.wait_for(self._changed.wait(), remaining)
            except TimeoutError:
                return False
