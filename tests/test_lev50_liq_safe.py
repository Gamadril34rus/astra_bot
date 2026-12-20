"""astra_flow v7 (owner 20.12): «плечо 40-50x» — liq-safety invariants.

1. liq_safe_leverage: liquidation must sit BEYOND the stop (stop fires
   first). Wide-stop trades auto-downgrade: d=2% → 39x, d=4% → 21x.
2. ZEUS_LIVE_FORCE_LEVERAGE=50 respects the liq-safety clamp per trade.
3. open_with_protection downgrades leverage stepwise when the symbol cap
   rejects 50x instead of losing the entry; all attempts failing keeps
   the legacy exception (entry_failed).
Fail-safes: garbage env/args → legacy ≤10 behaviour.
"""
from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from astra_bot.decision.live_arm import (
    SignalCandidate,
    liq_safe_leverage,
    plan_from_candidate,
)
from astra_bot.decision.live_broker import (
    LiveBroker,
    LiveBrokerConfig,
    LiveEntryPlan,
)


# --------------------------------------------------------------------- math
@pytest.mark.parametrize(
    "stop,cap,expected",
    [
        (Decimal("99.0"), 50, 50),   # d=1.0%  → feasible 65, capped 50
        (Decimal("98.5"), 50, 49),   # d=1.5%  → 49
        (Decimal("98.25"), 50, 43),  # d=1.75% (live p50) → 43
        (Decimal("98.0"), 50, 39),   # d=2.0%  → 39
        (Decimal("96.0"), 50, 21),   # d=4.0% (live p75) → 21
        (Decimal("93.17"), 50, 12),  # d=6.83% (live p90) → 12
        (Decimal("99.0"), 10, 10),   # legacy A7 cap
        (Decimal("96.0"), 10, 10),
        (Decimal("99.0"), 40, 40),   # 40x band
    ],
)
def test_liq_safe_leverage_table(stop, cap, expected):
    assert liq_safe_leverage(Decimal("100"), stop, cap) == expected


def test_liq_safe_leverage_never_raises():
    assert liq_safe_leverage(None, None, 50) <= 10
    assert liq_safe_leverage("abc", "x", 50) <= 10
    assert liq_safe_leverage(Decimal("0"), Decimal("90"), 50) == 50
    # d=0 (stop == entry) → no distance to protect → cap
    assert liq_safe_leverage(Decimal("100"), Decimal("100"), 50) == 50
    assert liq_safe_leverage(Decimal("100"), Decimal("90"), "garbage") <= 10


def test_liq_safe_beats_forced():
    """Forced 50x on a wide-stop trade must not survive the clamp."""
    assert min(50, liq_safe_leverage(100.0, 96.0, 50)) == 21
    assert min(50, liq_safe_leverage(100.0, 99.0, 50)) == 50


# ----------------------------------------------------------------- arm path
class MockClient:
    def __init__(self, balance: Decimal = Decimal("500"), lev_cap: int = 10**9):
        self._balance = balance
        self.lev_cap = lev_cap
        self.lev_calls: list[int] = []
        self.placed: list[dict] = []
        self._orders: list[Any] = []
        self._positions: list[Any] = []

    async def get_balance_usdt(self) -> Decimal:
        return self._balance

    async def get_positions(self):
        return list(self._positions)

    async def get_open_orders(self, symbol: str | None = None):
        return list(self._orders)

    async def place_order(self, **kwargs):
        oid = f"ord-{len(self.placed)+1}"
        o = SimpleNamespace(
            id=oid, symbol=kwargs.get("symbol"), side=kwargs.get("side"),
            order_type=str(kwargs.get("order_type", "")).lower(),
            quantity=kwargs.get("quantity"),
            status="filled" if kwargs.get("order_type") == "MARKET" else "new",
            filled_quantity=(kwargs.get("quantity")
                             if kwargs.get("order_type") == "MARKET" else Decimal("0")),
            stop_price=kwargs.get("stop_price"),
        )
        self.placed.append(kwargs)
        self._orders.append(o)
        if kwargs.get("order_type") == "MARKET" and not kwargs.get("reduce_only"):
            side = "long" if kwargs.get("side") == "BUY" else "short"
            self._positions.append(SimpleNamespace(
                symbol=kwargs["symbol"], side=side,
                quantity=kwargs["quantity"], entry_price=Decimal("100")))
        return o

    async def cancel_order(self, symbol: str, order_id: str) -> bool:
        return True

    async def cancel_all_orders(self, symbol: str) -> int:
        return 0

    async def set_leverage(self, symbol: str, leverage: int, side: str = "LONG") -> None:
        self.lev_calls.append(int(leverage))
        if int(leverage) > self.lev_cap:
            raise RuntimeError(f"leverage over cap: {leverage}")

    async def set_margin_isolated(self, symbol: str) -> None:
        return None


def _cand(stop: Decimal) -> SignalCandidate:
    return SignalCandidate(
        symbol="BTC-USDT", side="long", entry=Decimal("100"), stop=stop,
        take_profit=Decimal("103"), confidence=0.9, step_size=Decimal("0.001"),
    )


def _broker(client: MockClient, max_lev: int) -> LiveBroker:
    return LiveBroker(client, config=LiveBrokerConfig(max_leverage=max_lev))


@pytest.fixture(autouse=True)
def _no_force_env(monkeypatch):
    monkeypatch.delenv("ZEUS_LIVE_FORCE_LEVERAGE", raising=False)


def test_force50_tight_stop_gets_50(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEUS_LIVE_FORCE_LEVERAGE", "50")

    async def _():
        monkeypatch.chdir(tmp_path)
        b = _broker(MockClient(), max_lev=50)
        plan = await plan_from_candidate(
            b, _cand(Decimal("99")), exchange_open_count=0, exchange_symbols=set())
        assert plan is not None
        # d=1% → liq-safe 50: forced target survives the clamp
        assert plan.leverage == 50
    asyncio.run(_())


def test_force50_wide_stop_downgrades(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEUS_LIVE_FORCE_LEVERAGE", "50")

    async def _():
        monkeypatch.chdir(tmp_path)
        b = _broker(MockClient(), max_lev=50)
        # d=4% → liq-safe cap 21 (< forced 50)
        plan = await plan_from_candidate(
            b, _cand(Decimal("96")), exchange_open_count=0, exchange_symbols=set())
        assert plan is not None
        assert plan.leverage == 21
    asyncio.run(_())


def test_no_force_legacy_cap10(tmp_path, monkeypatch):
    async def _():
        monkeypatch.chdir(tmp_path)
        b = _broker(MockClient(), max_lev=10)
        plan = await plan_from_candidate(
            b, _cand(Decimal("99")), exchange_open_count=0, exchange_symbols=set())
        assert plan is not None
        assert plan.leverage <= 10
    asyncio.run(_())


def test_force_garbage_env_failsafe(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEUS_LIVE_FORCE_LEVERAGE", "abc")

    async def _():
        monkeypatch.chdir(tmp_path)
        b = _broker(MockClient(), max_lev=10)
        plan = await plan_from_candidate(
            b, _cand(Decimal("99")), exchange_open_count=0, exchange_symbols=set())
        assert plan is not None
        assert plan.leverage <= 10
    asyncio.run(_())


# ------------------------------------------------------------ broker downgrade
def _plan(lev: int) -> LiveEntryPlan:
    return LiveEntryPlan(
        symbol="BTC-USDT", side="long", quantity=Decimal("1"),
        stop_price=Decimal("90"), take_profit_price=Decimal("115"),
        leverage=lev, entry_price=Decimal("100"),
    )


def test_open_downgrades_leverage_on_symbol_cap(tmp_path, monkeypatch):
    async def _():
        monkeypatch.chdir(tmp_path)
        # symbol supports max 40x; plan wants 50
        c = MockClient(lev_cap=40)
        b = _broker(c, max_lev=50)
        await b.open_with_protection(_plan(50))
        assert c.lev_calls == [50, 25]  # 50 rejected → 25 accepted
        market = [o for o in c.placed if o.get("order_type") == "MARKET"]
        assert market, "entry must still open"
    asyncio.run(_())


def test_open_lev10_unchanged_single_call(tmp_path, monkeypatch):
    async def _():
        monkeypatch.chdir(tmp_path)
        c = MockClient()
        b = _broker(c, max_lev=50)
        await b.open_with_protection(_plan(10))
        assert c.lev_calls == [10]  # ≤10 keeps legacy single-request path
    asyncio.run(_())


def test_open_all_leverage_fails_raises(tmp_path, monkeypatch):
    async def _():
        monkeypatch.chdir(tmp_path)
        c = MockClient(lev_cap=0)  # rejects everything
        b = _broker(c, max_lev=50)
        with pytest.raises(RuntimeError):
            await b.open_with_protection(_plan(50))
    asyncio.run(_())
