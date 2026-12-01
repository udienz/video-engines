"""The Dramatiq consumer loop.

The agent acknowledges a message once it was handed to a local worker or refused
(no free worker in time, or a contract it does not understand). It never reads or
writes task state: a lost or refused message is recovered by reconciliation.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from dramatiq.brokers.redis import RedisBroker
from pydantic import ValidationError

from ve_contracts.models import DispatchMessageV1
from ve_dispatch_agent.metrics import BROKER_ERRORS, MESSAGES
from ve_dispatch_agent.rendezvous import Rendezvous

log = logging.getLogger(__name__)
POLL_MS = 1000
RETRY_SECONDS = 2.0


def parse(kwargs: dict[str, Any]) -> dict[str, Any] | None:
    try:
        return DispatchMessageV1.model_validate(kwargs).model_dump(mode="json", exclude_none=True)
    except ValidationError:
        return None


async def consume(
    redis_url: str,
    queue: str,
    rendezvous: Rendezvous,
    handoff_wait_seconds: float,
    stop: asyncio.Event,
) -> None:
    while not stop.is_set():
        broker = RedisBroker(url=redis_url)  # type: ignore[no-untyped-call]
        try:
            broker.declare_queue(queue)
            consumer = broker.consume(queue, prefetch=1, timeout=POLL_MS)
            while not stop.is_set():
                message = await asyncio.to_thread(next, consumer, None)
                if message is None:
                    continue
                body = parse(message.kwargs)
                if body is None:
                    MESSAGES.labels("rejected_invalid").inc()
                    log.warning("dispatch message refused: unsupported or malformed")
                elif await rendezvous.offer(body, handoff_wait_seconds):
                    MESSAGES.labels("delivered").inc()
                else:
                    MESSAGES.labels("rejected_no_worker").inc()
                    log.info(
                        "dispatch message refused: no worker asked in time",
                        extra={"fields": {"attempt_id": body["attempt_id"]}},
                    )
                consumer.ack(message)
        except Exception as exc:  # Redis down or restarted: reconnect, reconciliation covers gaps
            BROKER_ERRORS.inc()
            log.warning("consumer error", extra={"fields": {"error": type(exc).__name__}})
            await _sleep_or_stop(stop, RETRY_SECONDS)
        finally:
            broker.close()


async def _sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), seconds)
