"""Where a dispatch message meets its worker (no Redis needed)."""

from __future__ import annotations

import asyncio

from ve_dispatch_agent.rendezvous import Rendezvous

W1 = "11111111-1111-4111-8111-111111111111"
W2 = "22222222-2222-4222-8222-222222222222"


def msg(worker: str | None = None, n: int = 1) -> dict[str, object]:
    base: dict[str, object] = {"schema_version": 1, "task_id": f"t{n}", "attempt_id": f"a{n}"}
    return {**base, "worker_id": worker} if worker else base


async def test_a_waiting_worker_receives_the_message() -> None:
    r = Rendezvous()
    waiter = asyncio.create_task(r.wait_for_message(W1, 5))
    await asyncio.sleep(0)
    assert await r.offer(msg(W1), 1) is True
    assert await waiter == msg(W1)
    assert r.waiting == 0


async def test_a_message_names_its_worker_and_no_other_gets_it() -> None:
    r = Rendezvous()
    other = asyncio.create_task(r.wait_for_message(W2, 0.3))
    await asyncio.sleep(0)
    assert await r.offer(msg(W1), 0.1) is False  # W2 is waiting but the message is for W1
    assert await other is None


async def test_a_message_without_a_worker_goes_to_whoever_waits() -> None:
    r = Rendezvous()
    waiter = asyncio.create_task(r.wait_for_message(W2, 5))
    await asyncio.sleep(0)
    assert await r.offer(msg(), 1) is True
    assert await waiter == msg()


async def test_the_message_waits_for_a_worker_that_asks_late() -> None:
    r = Rendezvous()
    offer = asyncio.create_task(r.offer(msg(W1), 2))
    await asyncio.sleep(0.05)
    assert not offer.done()
    waiter = asyncio.create_task(r.wait_for_message(W1, 2))
    assert await offer is True
    assert await waiter == msg(W1)


async def test_no_worker_means_a_refusal_after_the_window() -> None:
    assert await Rendezvous().offer(msg(W1), 0.05) is False


async def test_a_worker_that_gave_up_does_not_swallow_a_message() -> None:
    r = Rendezvous()
    assert await r.wait_for_message(W1, 0.01) is None  # timed out and left
    assert r.waiting == 0
    assert await r.offer(msg(W1), 0.05) is False  # so the message is refused, not lost


async def test_each_message_goes_to_exactly_one_worker() -> None:
    r = Rendezvous()
    a = asyncio.create_task(r.wait_for_message(W1, 0.3))
    b = asyncio.create_task(r.wait_for_message(W1, 0.3))
    await asyncio.sleep(0)
    assert await r.offer(msg(W1), 1) is True
    results = await asyncio.gather(a, b)
    assert sorted(x is None for x in results) == [False, True]
