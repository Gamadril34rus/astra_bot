"""Z AI 31.12 re-entry gates.

A) ZEUS_REENTRY_COOLDOWN_H: every full close arms a symbol|side cooldown
   (stop-outs keep their 4h rule; the longer window wins).
B) ZEUS_SAME_SIDE_GAP_MIN: a same-side entry on another symbol inside the
   gap window is skipped by run_arm_entries (cross-tick anti-cluster).
Code defaults are OFF (repo convention: the workflow sets the env).
"""
from __future__ import annotations

import asyncio
import json
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from astra_bot.decision import reentry_guard as rg
from astra_bot.decision.live_arm_wiring import run_arm_entries
from astra_bot.decision.live_broker import LiveBroker, _reentry_cooldown_hours
from astra_bot.decision.live_positions import save_positions


# ---------------------------------------------------------------- env parsing
def test_reentry_hours_env(monkeypatch) -> None:
    monkeypatch.delenv("ZEUS_REENTRY_COOLDOWN_H", raising=False)
    assert _reentry_cooldown_hours() == 0.0, "default must be OFF"
    monkeypatch.setenv("ZEUS_REENTRY_COOLDOWN_H", "12")
    assert _reentry_cooldown_hours() == 12.0
    monkeypatch.setenv("ZEUS_REENTRY_COOLDOWN_H", "abc")
    assert _reentry_cooldown_hours() == 0.0
    monkeypatch.setenv("ZEUS_REENTRY_COOLDOWN_H", "-3")
    assert _reentry_cooldown_hours() == 0.0
    monkeypatch.setenv("ZEUS_REENTRY_COOLDOWN_H", "9999")
    assert _reentry_cooldown_hours() == 168.0


def test_side_gap_minutes_env(monkeypatch) -> None:
    monkeypatch.delenv("ZEUS_SAME_SIDE_GAP_MIN", raising=False)
    assert rg.side_gap_minutes() == 0.0, "default must be OFF"
    monkeypatch.setenv("ZEUS_SAME_SIDE_GAP_MIN", "60")
    assert rg.side_gap_minutes() == 60.0
    monkeypatch.setenv("ZEUS_SAME_SIDE_GAP_MIN", "0")
    assert rg.side_gap_minutes() == 0.0
    monkeypatch.setenv("ZEUS_SAME_SIDE_GAP_MIN", "x")
    assert rg.side_gap_minutes() == 0.0
    monkeypatch.setenv("ZEUS_SAME_SIDE_GAP_MIN", "1e9")
    assert rg.side_gap_minutes() == 1440.0


# ------------------------------------------- set_cooldown longer-window rule
def test_set_cooldown_keeps_longer_window_for_same_trade(tmp_path: Path) -> None:
    path = tmp_path / "cd.json"
    t0 = 1_700_000_000.0
    u4 = rg.set_cooldown(
        "NEAR-USDT", "short", trade_id="tid", exit_reason="STOP_OUT_COOLDOWN",
        closed_ts=t0, path=path, cooldown_sec=4 * 3600, now=t0,
    )
    assert u4 == t0 + 4 * 3600
    u12 = rg.set_cooldown(
        "NEAR-USDT", "short", trade_id="tid", exit_reason="EXIT_COOLDOWN",
        closed_ts=t0, path=path, cooldown_sec=12 * 3600, now=t0,
    )
    assert u12 == t0 + 12 * 3600, "longer window must replace the shorter one"
    # re-processing the same exit every tick must NOT extend (idempotent)
    again = rg.set_cooldown(
        "NEAR-USDT", "short", trade_id="tid", exit_reason="EXIT_COOLDOWN",
        closed_ts=t0, path=path, cooldown_sec=12 * 3600, now=t0 + 600,
    )
    assert again == t0 + 12 * 3600
    # a shorter rule on the same close must never shrink the active block
    shorter = rg.set_cooldown(
        "NEAR-USDT", "short", trade_id="tid", exit_reason="STOP_OUT_COOLDOWN",
        closed_ts=t0, path=path, cooldown_sec=4 * 3600, now=t0 + 600,
    )
    assert shorter == t0 + 12 * 3600
    # production shape: closed_ts IS the processing wall-clock, so a re-seen
    # exit on a later tick asks for until = (now+10min)+12h — same DURATION,
    # must be ignored (no eternal extension).
    reseen = rg.set_cooldown(
        "NEAR-USDT", "short", trade_id="tid", exit_reason="EXIT_COOLDOWN",
        closed_ts=t0 + 600, path=path, cooldown_sec=12 * 3600, now=t0 + 600,
    )
    assert reseen == t0 + 12 * 3600, "same-duration re-process must not extend"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["NEAR-USDT|short"]["until"] == t0 + 12 * 3600
    assert data["NEAR-USDT|short"]["exit_reason"] == "EXIT_COOLDOWN"


# ------------------------------------------------- broker arms EXIT_COOLDOWN
def _close_client(symbol: str, side: str, *, qty: str, stop_px: str, rpnl: float):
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


def _run_shallow_loss_close(tmp_path: Path, monkeypatch) -> float:
    monkeypatch.chdir(tmp_path)
    plan_path = tmp_path / "positions.json"
    save_positions(
        {"WLD-USDT|long": _plan("WLD-USDT", "long", entry="0.2545", stop="0.2306", qty="1000")},
        plan_path,
    )
    # -0.2R regime-flip loss: never hits the stop-out rule (r<=-0.9)
    client = _close_client("WLD-USDT", "long", qty="1000", stop_px="0.2497", rpnl=-4.8)
    broker = LiveBroker(client)
    result = asyncio.run(broker.sync_closed_plans(positions_path=plan_path))
    assert result["closed"] == ["WLD-USDT"], result
    return time.time()


def test_any_close_arms_exit_cooldown_when_enabled(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ZEUS_REENTRY_COOLDOWN_H", "12")
    t_close = _run_shallow_loss_close(tmp_path, monkeypatch)
    blocked, until = rg.check("WLD-USDT", "long")
    assert blocked, "every full close must arm the re-entry cooldown when env is on"
    assert until is not None
    assert until >= t_close + 12 * 3600 - 5, "window must be ~12h from the close"
    # other side / other symbol untouched
    assert rg.check("WLD-USDT", "short")[0] is False
    assert rg.check("STRK-USDT", "long")[0] is False


def test_exit_cooldown_off_by_default(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ZEUS_REENTRY_COOLDOWN_H", raising=False)
    _run_shallow_loss_close(tmp_path, monkeypatch)
    blocked, _until = rg.check("WLD-USDT", "long")
    assert not blocked, "unset env must preserve the previous (stop-out only) behaviour"


def test_stop_out_keeps_max_of_both_windows(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ZEUS_REENTRY_COOLDOWN_H", "12")
    monkeypatch.chdir(tmp_path)
    plan_path = tmp_path / "positions.json"
    save_positions(
        {"NEAR-USDT|short": _plan("NEAR-USDT", "short", entry="2.092", stop="2.1491", qty="23889")},
        plan_path,
    )
    client = _close_client(
        "NEAR-USDT", "short", qty="23889", stop_px="2.1491", rpnl=-1360.0
    )
    result = asyncio.run(LiveBroker(client).sync_closed_plans(positions_path=plan_path))
    assert result["closed"] == ["NEAR-USDT"]
    blocked, until = rg.check("NEAR-USDT", "short")
    assert blocked
    assert until is not None and until >= time.time() + 11 * 3600, "12h must win over the 4h stop-out rule"


# ------------------------------------------------------------- side-gap state
def test_side_gap_blocks_and_expires(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ZEUS_SAME_SIDE_GAP_MIN", raising=False)
    path = tmp_path / "gap.json"
    t0 = 1_700_000_000.0
    assert rg.side_gap_blocks("long", gap_min=60, now=t0, path=path) == (False, None)
    rg.mark_side_entry("long", now=t0, path=path)
    assert rg.side_gap_blocks("long", gap_min=60, now=t0 + 10 * 60, path=path) == (True, 50.0)
    assert rg.side_gap_blocks("short", gap_min=60, now=t0 + 10 * 60, path=path)[0] is False
    assert rg.side_gap_blocks("long", gap_min=60, now=t0 + 61 * 60, path=path)[0] is False
    assert rg.side_gap_blocks("long", gap_min=0, now=t0 + 1, path=path)[0] is False, "gap 0 = off"
    assert rg.side_gap_blocks("long", gap_min=60, now=t0 + 1, path=tmp_path / "missing.json")[0] is False
    rg.mark_side_entry("flat", now=t0, path=path)  # ignored side
    assert json.loads(path.read_text(encoding="utf-8")) == {"long": t0}
    # env drives the default gap
    monkeypatch.setenv("ZEUS_SAME_SIDE_GAP_MIN", "30")
    assert rg.side_gap_blocks("long", now=t0 + 20 * 60, path=path)[0] is True
    assert rg.side_gap_blocks("long", now=t0 + 31 * 60, path=path)[0] is False


# ------------------------------------------------------- wiring: cross-tick
class _MockClient:
    def __init__(self):
        self._balance = Decimal("100000")
        self._positions: list = []
        self._orders: list = []
        self.placed: list = []

    async def get_balance_usdt(self):
        return self._balance

    async def get_positions(self):
        return list(self._positions)

    async def get_available_margin(self):
        return self._balance

    async def get_open_orders(self, symbol=None):
        return list(self._orders)

    async def place_order(self, **kwargs):
        self.placed.append(kwargs)
        o = SimpleNamespace(id=f"o{len(self.placed)}", symbol=kwargs.get("symbol"),
                            order_type=str(kwargs.get("order_type", "")).lower())
        self._orders.append(o)
        if str(kwargs.get("order_type", "")).upper() == "MARKET":
            self._positions.append(SimpleNamespace(symbol=kwargs["symbol"],
                                                   quantity=kwargs["quantity"], side="long"))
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


def _row(symbol: str, side: str, sid: str) -> dict:
    return {"signal_id": sid, "symbol": symbol, "side": side, "entry": 10.0, "stop": 9.0,
            "ts": time.time(), "confidence": 0.95}


def test_arm_skips_same_side_follower_across_ticks(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ZEUS_SAME_SIDE_GAP_MIN", "60")
    monkeypatch.setenv("ZEUS_REENTRY_COOLDOWN_H", "0")

    async def _():
        monkeypatch.chdir(tmp_path)
        import astra_bot.decision.live_arm as _la

        _la._COOLDOWN.clear()
        entries = tmp_path / "models" / "zeus_live_entries.jsonl"
        entries.parent.mkdir(parents=True, exist_ok=True)
        entries.write_text("", encoding="utf-8")
        c = _MockClient()
        # tick 1: leader enters long
        res1, sk1 = await run_arm_entries(LiveBroker(c), [_row("AAA-USDT", "long", "s1")],
                                          max_entries=1, entries_path=entries)
        assert len(res1) == 1 and sk1["same_side_gap"] == 0
        assert (tmp_path / "models" / "zeus_side_gap.json").exists()
        # tick 2 (next tick, leader already closed on the exchange): a long on
        # ANOTHER symbol must be skipped; a short is a different bet -> allowed
        c._positions.clear()
        res2, sk2 = await run_arm_entries(LiveBroker(c), [_row("BBB-USDT", "long", "s2")],
                                          max_entries=1, entries_path=entries)
        assert res2 == [] and sk2["same_side_gap"] == 1
        c._positions.clear()
        res3, sk3 = await run_arm_entries(LiveBroker(c), [_row("CCC-USDT", "short", "s3")],
                                          max_entries=1, entries_path=entries)
        assert len(res3) == 1 and sk3["same_side_gap"] == 0
        journal = (tmp_path / "models" / "zeus_live_journal.jsonl").read_text(encoding="utf-8")
        assert '"reason": "same_side_gap"' in journal and "BBB-USDT" in journal

    asyncio.run(_())


def test_arm_same_side_gap_off_by_default(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ZEUS_SAME_SIDE_GAP_MIN", raising=False)

    async def _():
        monkeypatch.chdir(tmp_path)
        # live_arm keeps a module-level strategy|symbol|side cooldown cache;
        # clear it so the 20-min mark from the previous test cannot leak here.
        import astra_bot.decision.live_arm as _la

        _la._COOLDOWN.clear()
        entries = tmp_path / "models" / "zeus_live_entries.jsonl"
        entries.parent.mkdir(parents=True, exist_ok=True)
        entries.write_text("", encoding="utf-8")
        c = _MockClient()
        res1, sk1 = await run_arm_entries(LiveBroker(c), [_row("DDD-USDT", "long", "s1")],
                                          max_entries=1, entries_path=entries)
        c._positions.clear()
        res2, sk2 = await run_arm_entries(LiveBroker(c), [_row("EEE-USDT", "long", "s2")],
                                          max_entries=1, entries_path=entries)
        assert len(res1) == 1 and len(res2) == 1 and sk2["same_side_gap"] == 0

    asyncio.run(_())
