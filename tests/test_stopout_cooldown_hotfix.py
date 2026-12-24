"""Hotfix 24.12 tests: stop-out cooldown (r<=-0.9) arms symbol|side re-entry block.

Incident 22.12: NEAR short stopped out -1.05R (09:41) re-entered same side at
17:02 -> -1.19R. Regime-flip exits never hit the VOL_EXPANSION cooldown path.
The cooldown reuses the vol_cooldown file/gate, so the arm skip reason is the
existing vol_cooldown one.
"""
from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path

from astra_bot.decision.live_broker import LiveBroker
from astra_bot.decision.live_positions import save_positions
from astra_bot.decision.reentry_guard import check


def _stopout_client(symbol: str, side: str, *, qty: str, entry: str, stop_px: str, rpnl: float):
    """Client reporting one closed stop fill: the whole position size at stop."""
    close_side = "SELL" if side == "long" else "BUY"
    fill = {
        "symbol": symbol,
        "order_id": "stop-1",
        "trade_id": "t-stop",
        "side": close_side,
        "position_side": "SHORT" if side == "short" else "LONG",
        "qty": Decimal(qty),
        "price": Decimal(stop_px),
        "rpnl": rpnl,
        "fee": Decimal("10"),
        "timestamp": 1_700_000_001_000,
    }

    class _C:
        income_endpoint_cooldown_active = True

        async def get_positions(self):
            return []

        async def get_open_orders(self, symbol=None):
            return []

        async def get_all_fills(self, symbol, *, start_ms=None, end_ms=None):
            return [fill]

        async def get_realized_income(self, symbol, *, start_ms=None, end_ms=None):
            return []

    return _C()


def _plan(symbol: str, side: str, *, entry: str, stop: str, qty: str):
    return {
        "symbol": symbol,
        "side": side,
        "entry": entry,
        "stop": stop,
        "tp": "0.1",
        "qty": qty,
        "ts": 1_700_000_000.0,
        "opened_at_ms": 1_700_000_000_000,
        "pending_verify": False,
        "signal_id": f"momentum_pulse|{symbol}|{side}|1700000000000",
    }


def test_stop_out_arms_cooldown(tmp_path: Path, monkeypatch) -> None:
    """Short stopped at the stop price (r=-1) must arm a 4h cooldown on symbol|side."""
    monkeypatch.chdir(tmp_path)
    plan_path = tmp_path / "positions.json"
    save_positions(
        {"NEAR-USDT|short": _plan("NEAR-USDT", "short", entry="2.092", stop="2.1491", qty="23889")},
        plan_path,
    )
    # stop-out: full size filled at stop, realized pnl matches -1R of plan risk
    client = _stopout_client(
        "NEAR-USDT", "short", qty="23889", entry="2.092", stop_px="2.1491", rpnl=-1431.0
    )
    broker = LiveBroker(client)

    result = asyncio.run(broker.sync_closed_plans(positions_path=plan_path))
    assert result["closed"] == ["NEAR-USDT"], f"plan must close via stop fill, got {result}"

    blocked, until = check("NEAR-USDT", "short")
    assert blocked, "stop-out must arm the re-entry cooldown"
    assert until is not None and until > 0


def test_small_loss_no_cooldown(tmp_path: Path, monkeypatch) -> None:
    """A shallow regime-flip loss (-0.2R) must NOT arm the cooldown."""
    monkeypatch.chdir(tmp_path)
    plan_path = tmp_path / "positions.json"
    save_positions(
        {"WLD-USDT|long": _plan("WLD-USDT", "long", entry="0.2545", stop="0.2306", qty="1000")},
        plan_path,
    )
    client = _stopout_client(
        "WLD-USDT", "long", qty="1000", entry="0.2545", stop_px="0.2510", rpnl=-3.5
    )
    broker = LiveBroker(client)

    result = asyncio.run(broker.sync_closed_plans(positions_path=plan_path))
    assert result["closed"] == ["WLD-USDT"]

    blocked, _until = check("WLD-USDT", "long")
    assert not blocked, "shallow losses must not arm the stop-out cooldown"
