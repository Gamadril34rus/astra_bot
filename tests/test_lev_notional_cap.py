"""Owner 31.12: BingX leverage-tier notional-cap guard.

Incident 24-28.12: 11 momentum_pulse entries (ENA/TAO/ZEC/HYPE) were lost —
BingX rejected the entry MARKET order with «The maximum position value for
this leverage is N USDT» (the cap FALLS as leverage rises; tier example
20x→5000, 10x→25000, 5x→100000) and the error surfaced as
entry_pending_verify, never retried.

Guard under test (live_broker):
  parse_lev_notional_cap  — cap from rejection text;
  _lev_retry_ladder       — descending leverage candidates;
  _min_lev_margin_floor   — M2-bounded lowest leverage (full wallet);
  remember/preselect      — learned (symbol, leverage)→cap cache;
  open_with_protection    — adapt leverage down / clip qty instead of
                            losing the entry; all attempts failing keeps
                            the legacy exception.
"""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from astra_bot.decision.live_broker import (
    LiveBroker,
    LiveBrokerConfig,
    LiveEntryPlan,
    _best_known_lev_for_notional,
    _known_lev_caps,
    _lev_retry_ladder,
    _min_lev_margin_floor,
    parse_lev_notional_cap,
    preselect_lev_for_notional,
    remember_lev_cap,
)


# ----------------------------------------------------------------- parsing
def test_parse_cap_wild_format():
    msg = ("BingX API error: The maximum position value for this leverage "
           "is 5000 USDT.")
    assert parse_lev_notional_cap(RuntimeError(msg)) == 5000.0
    assert parse_lev_notional_cap(msg) == 5000.0


def test_parse_cap_other_values():
    assert parse_lev_notional_cap(
        "The maximum position value for this leverage is 100000 USDT."
    ) == 100000.0
    assert parse_lev_notional_cap(
        "The maximum position value for this leverage is 20,000 USDT."
    ) == 20000.0
    assert parse_lev_notional_cap("The maximum position value for this leverage is 5 USDT.") == 5.0


def test_parse_cap_no_match():
    assert parse_lev_notional_cap(RuntimeError("insufficient margin")) is None
    assert parse_lev_notional_cap(RuntimeError("")) is None
    assert parse_lev_notional_cap(Exception("some other ExchangeError")) is None
    assert parse_lev_notional_cap(None) is None


# ------------------------------------------------------------------ ladder
def test_ladder_50():
    assert _lev_retry_ladder(50) == [25, 12, 10, 6, 5, 3, 2, 1]


def test_ladder_21():
    assert _lev_retry_ladder(21) == [10, 5, 3, 2, 1]


def test_ladder_small():
    assert _lev_retry_ladder(2) == [1]
    assert _lev_retry_ladder(1) == []


# ------------------------------------------------------------ margin floor
def test_margin_floor_basic():
    # notional 30k on 63k wallet: 30000/(63000*0.25)=1.90 → 2
    assert _min_lev_margin_floor(30000, Decimal("63000")) == 2
    # tiny notional: floor 1
    assert _min_lev_margin_floor(1000, Decimal("63000")) == 1
    # notional 10k on 1k wallet: 10000/250=40 → leverage below 40 infeasible
    assert _min_lev_margin_floor(10000, Decimal("1000")) == 40


def test_margin_floor_unknown():
    assert _min_lev_margin_floor(0, Decimal("63000")) is None
    assert _min_lev_margin_floor(10000, Decimal("0")) is None
    assert _min_lev_margin_floor(10000, None) is None
    assert _min_lev_margin_floor(None, Decimal("63000")) is None


# ------------------------------------------------------------- caps cache
def test_remember_and_known_roundtrip(tmp_path):
    p = tmp_path / "zeus_lev_caps.json"
    remember_lev_cap("ENA-USDT", 21, 5000, path=p)
    remember_lev_cap("ENA-USDT", 10, 25000, path=p)
    caps = _known_lev_caps("ENA-USDT", path=p)
    assert caps == {21: 5000.0, 10: 25000.0}
    assert _known_lev_caps("TAO-USDT", path=p) == {}
    # raw file is a dict of dicts (other symbols preserved)
    raw = json.loads(p.read_text(encoding="utf-8"))
    assert set(raw["ENA-USDT"]) >= {"21", "10"}


def test_preselect(tmp_path):
    p = tmp_path / "zeus_lev_caps.json"
    remember_lev_cap("ENA-USDT", 50, 5000, path=p)
    remember_lev_cap("ENA-USDT", 10, 25000, path=p)
    remember_lev_cap("ENA-USDT", 5, 100000, path=p)
    # planned 50 known too small for 10k → best lower tier that fits = 10
    assert preselect_lev_for_notional("ENA-USDT", 50, 10000, path=p) == 10
    # 30k → only 5 fits
    assert preselect_lev_for_notional("ENA-USDT", 50, 30000, path=p) == 5
    # planned tier already fits → None (keep)
    assert preselect_lev_for_notional("ENA-USDT", 50, 5000, path=p) is None
    # nothing fits → None (let the exchange answer / adapt)
    assert preselect_lev_for_notional("ENA-USDT", 50, 200000, path=p) is None
    # unknown symbol → None
    assert preselect_lev_for_notional("ZEC-USDT", 50, 10000, path=p) is None


def test_best_known_lev(tmp_path):
    p = tmp_path / "zeus_lev_caps.json"
    remember_lev_cap("ENA-USDT", 21, 5000, path=p)
    remember_lev_cap("ENA-USDT", 10, 25000, path=p)
    remember_lev_cap("ENA-USDT", 5, 100000, path=p)
    assert _best_known_lev_for_notional(
        "ENA-USDT", 13000, upper=21, min_lev=1, path=p) == 10
    # min_lev filter: margin floor 6 excludes 5 → nothing fits
    assert _best_known_lev_for_notional(
        "ENA-USDT", 30000, upper=21, min_lev=6, path=p) is None
    assert _best_known_lev_for_notional(
        "ENA-USDT", 30000, upper=21, min_lev=2, path=p) == 5


# ------------------------------------------------------------ broker guard
class CapMockClient:
    """MockClient + BingX notional-cap rejections for entry MARKET orders.

    ``cap_sequence`` — caps returned per rejected entry attempt (popped in
    order); when empty the entry fills normally.
    """

    def __init__(self, balance: Decimal, cap_sequence: list[float] | None = None):
        self._balance = balance
        self.cap_sequence = list(cap_sequence or [])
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
        if (
            kwargs.get("order_type") == "MARKET"
            and not kwargs.get("reduce_only")
            and self.cap_sequence
        ):
            cap = self.cap_sequence.pop(0)
            raise RuntimeError(
                "BingX API error: The maximum position value for this "
                f"leverage is {cap} USDT."
            )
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

    async def set_margin_isolated(self, symbol: str) -> None:
        return None


def _plan(lev: int, qty: Decimal = Decimal("100")) -> LiveEntryPlan:
    # qty 100 @ entry 100 → notional 10 000 USDT
    return LiveEntryPlan(
        symbol="ENA-USDT", side="long", quantity=qty,
        stop_price=Decimal("96"), take_profit_price=Decimal("112"),
        leverage=lev, entry_price=Decimal("100"),
    )


def _broker(client: CapMockClient, max_lev: int = 50) -> LiveBroker:
    return LiveBroker(client, config=LiveBrokerConfig(max_leverage=max_lev))


def test_open_adapts_leverage_down(tmp_path, monkeypatch):
    """Cap 5000 @50x, notional 10k, big wallet → step 50 → 25, entry lives."""
    async def _():
        monkeypatch.chdir(tmp_path)
        c = CapMockClient(Decimal("100000"), cap_sequence=[5000])
        b = _broker(c)
        plan = _plan(50)
        await b.open_with_protection(plan)
        # initial ladder try 50, then the guard's 25
        assert 50 in c.lev_calls and 25 in c.lev_calls
        market = [o for o in c.placed if o.get("order_type") == "MARKET"]
        assert market, "entry must still open"
        assert plan.leverage == 25
        # learned cap persisted
        caps = _known_lev_caps("ENA-USDT")
        assert caps.get(50) == 5000.0
    asyncio.run(_())


def test_open_clips_qty_when_margin_blocks_lower_lev(tmp_path, monkeypatch):
    """Wallet 1k: leverage below 40 is margin-infeasible → clip qty to cap."""
    async def _():
        monkeypatch.chdir(tmp_path)
        # min_lev = ceil(10000/(1000*0.25)) = 40 → no ladder rung ≥ 40 below 50
        c = CapMockClient(Decimal("1000"), cap_sequence=[5000])
        b = _broker(c)
        plan = _plan(50)
        await b.open_with_protection(plan)
        market = [o for o in c.placed if o.get("order_type") == "MARKET"]
        assert market, "entry must open at reduced size"
        # 5000 * 0.98 / 100 = 49
        assert market[0]["quantity"] == Decimal("49")
        assert plan.quantity == Decimal("49")
    asyncio.run(_())


def test_open_jumps_to_learned_tier(tmp_path, monkeypatch):
    """Second entry for the symbol preselects the learned fitting tier."""
    async def _():
        monkeypatch.chdir(tmp_path)
        remember_lev_cap("ENA-USDT", 50, 5000)
        remember_lev_cap("ENA-USDT", 10, 25000)
        c = CapMockClient(Decimal("100000"))  # no rejections at all
        b = _broker(c)
        plan = _plan(50)
        await b.open_with_protection(plan)
        # preselect kicked in before the set_leverage ladder
        assert c.lev_calls[0] == 10
        assert plan.leverage == 10
        market = [o for o in c.placed if o.get("order_type") == "MARKET"]
        assert len(market) == 1, "no rejected order should be burned"
    asyncio.run(_())


def test_open_all_attempts_fail_raises(tmp_path, monkeypatch):
    """Persistent cap rejection keeps the legacy exception path."""
    async def _():
        monkeypatch.chdir(tmp_path)
        c = CapMockClient(
            Decimal("100000"), cap_sequence=[5000, 5000, 5000, 5000, 5000])
        b = _broker(c)
        with pytest.raises(RuntimeError):
            await b.open_with_protection(_plan(50))
        entries = [o for o in c.placed if o.get("order_type") == "MARKET"]
        assert not entries, "no entry may be opened"
        assert len(c.lev_calls) >= 3, "leverage must have been walked down"
    asyncio.run(_())


def test_open_non_cap_error_propagates_untouched(tmp_path, monkeypatch):
    """Non-cap rejections must behave exactly as before (no retry)."""
    async def _():
        monkeypatch.chdir(tmp_path)
        c = CapMockClient(Decimal("100000"), cap_sequence=[])
        c.place_order = None  # force a different failure below
        b = _broker(c)

        class BoomClient(CapMockClient):
            async def place_order(self, **kwargs):
                raise RuntimeError("insufficient margin")

        b2 = LiveBroker(BoomClient(Decimal("100000")),
                        config=LiveBrokerConfig(max_leverage=50))
        with pytest.raises(RuntimeError, match="insufficient margin"):
            await b2.open_with_protection(_plan(50))
    asyncio.run(_())
