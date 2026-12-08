from __future__ import annotations

import asyncio

import pytest

from astra_bot.adapters.bingx.client import BingXClient


@pytest.mark.asyncio
async def test_rate_limiter_does_not_credit_wait_time_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeLoop:
        def __init__(self) -> None:
            self.now = 100.0

        def time(self) -> float:
            return self.now

    loop = FakeLoop()
    waits: list[float] = []

    async def fake_sleep(delay: float) -> None:
        waits.append(delay)
        loop.now += delay

    monkeypatch.setattr(asyncio, "get_event_loop", lambda: loop)
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    client = object.__new__(BingXClient)
    client._rate_limit_qps = 0.6
    client._rate_bucket = 1.0
    client._rate_last = None
    client._rate_lock = asyncio.Lock()

    await client._acquire_rate_token()
    await client._acquire_rate_token()
    await client._acquire_rate_token()

    assert waits == pytest.approx([1 / 0.6, 1 / 0.6])
