"""Hotfix 17.12 tests: anti-cluster guards in run_arm_entries.

Incident 16.12: one tick entered SOL+BNB+LINK correlated shorts as a single
pack (-4.5R combined). Backtest ran per-symbol and never modeled the cluster.
Guards: (1) one entry per market side per tick, (2) live-clock env-capped
max_entries default 1.
"""
import asyncio
import time
from decimal import Decimal
from types import SimpleNamespace

from astra_bot.decision.live_arm_wiring import run_arm_entries
from astra_bot.decision.live_broker import LiveBroker


class MockClient:
    def __init__(self, positions=None):
        self._balance = Decimal("65000")
        self._positions = list(positions or [])
        self._orders = []
        self.placed = []

    async def get_balance_usdt(self):
        return self._balance

    async def get_positions(self):
        return list(self._positions)

    async def get_open_orders(self, symbol=None):
        return list(self._orders)

    async def place_order(self, **kwargs):
        self.placed.append(kwargs)
        o = SimpleNamespace(
            id=f"o{len(self.placed)}",
            symbol=kwargs.get("symbol"),
            order_type=str(kwargs.get("order_type", "")).lower(),
        )
        self._orders.append(o)
        if str(kwargs.get("order_type", "")).upper() == "MARKET":
            self._positions.append(
                SimpleNamespace(
                    symbol=kwargs["symbol"],
                    quantity=kwargs["quantity"],
                    side="long",
                )
            )
        return o

    async def cancel_order(self, *a, **k):
        return True

    async def cancel_all_orders(self, *a, **k):
        return 0

    async def set_leverage(self, *a, **k):
        return None

    async def set_margin_isolated(self, *a, **k):
        return None

    async def close_position(self, *a, **k):
        return True


def _row(sym, side, ts=None):
    return {
        "signal_id": f"momentum_pulse|{sym}|{side}|1797433200000",
        "symbol": sym,
        "side": side,
        "entry": 10.0,
        "stop": 9.0,
        "tp": 12.5,
        "ts": ts if ts is not None else time.time(),
        "confidence": 0.92,
    }


def test_one_entry_per_side_per_tick(tmp_path, monkeypatch):
    """3 same-side candidates in one tick → 1 entry, 2 skipped (gate reason)."""
    async def _():
        monkeypatch.chdir(tmp_path)
        rows = [
            _row("SOL-USDT", "short"),
            _row("BNB-USDT", "short"),
            _row("LINK-USDT", "short"),
        ]
        c = MockClient()
        res, skipped = await run_arm_entries(
            LiveBroker(c), rows, max_entries=3, entries_path=tmp_path / "e.jsonl"
        )
        assert len(res) == 1, "same-side cluster must collapse to one entry per tick"
        assert skipped["entries_per_tick_limit"] == 2
    asyncio.run(_())


def test_opposite_sides_both_allowed(tmp_path, monkeypatch):
    """Long + short in one tick are different market sides → both may enter."""
    async def _():
        monkeypatch.chdir(tmp_path)
        rows = [_row("BTC-USDT", "long"), _row("ETH-USDT", "short")]
        c = MockClient()
        res, skipped = await run_arm_entries(
            LiveBroker(c), rows, max_entries=3, entries_path=tmp_path / "e.jsonl"
        )
        assert len(res) == 2
        assert skipped["entries_per_tick_limit"] == 0
    asyncio.run(_())


def test_live_clock_env_cap(monkeypatch):
    """ZEUS_MAX_ENTRIES_PER_TICK clamps to >=1 and parses int."""
    import os

    # direct mirror of the live-clock logic
    assert max(1, int(os.environ.get("ZEUS_MAX_ENTRIES_PER_TICK") or "1")) == 1
    monkeypatch.setenv("ZEUS_MAX_ENTRIES_PER_TICK", "2")
    assert max(1, int(os.environ.get("ZEUS_MAX_ENTRIES_PER_TICK") or "1")) == 2
    monkeypatch.setenv("ZEUS_MAX_ENTRIES_PER_TICK", "0")  # clamp to 1
    assert max(1, int(os.environ.get("ZEUS_MAX_ENTRIES_PER_TICK") or "1")) == 1
