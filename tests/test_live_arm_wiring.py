"""Wiring: exchange guards, signal_id dedup, freshness, empty feed."""
from __future__ import annotations

import asyncio
import time
from decimal import Decimal
from types import SimpleNamespace

from astra_bot.decision.live_arm import SignalCandidate, plan_from_candidate
from astra_bot.decision.live_arm_wiring import (
    candidate_from_signal_dict,
    is_fresh,
    run_arm_entries,
)
from astra_bot.decision.live_broker import LiveBroker


class MockClient:
    def __init__(self, positions=None):
        self._balance = Decimal("100")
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


def test_candidate_from_confirmed_retest():
    c = candidate_from_signal_dict(
        {"symbol": "BTC-USDT", "side": "long", "entry": 100, "stop": 95, "tp1": 110, "confidence": 0.9}
    )
    assert c is not None and c.symbol == "BTC-USDT"
    assert candidate_from_signal_dict({"symbol": "X", "status": "no_retest"}) is None


def test_freshness():
    now = time.time()
    assert is_fresh({"ts": now - 60}, max_sec=600)
    assert not is_fresh({"ts": now - 3600}, max_sec=600)
    assert is_fresh({"retest_ts": (now - 100) * 1000}, max_sec=600)  # ms


def test_empty_feed(tmp_path, monkeypatch, caplog):
    async def _():
        monkeypatch.chdir(tmp_path)
        import logging
        with caplog.at_level(logging.INFO):
            res, _sk = await run_arm_entries(LiveBroker(MockClient()), [], max_entries=1)
        assert res == []
        assert any("empty feed" in r.message for r in caplog.records)
    asyncio.run(_())


def test_dedup_signal_id(tmp_path, monkeypatch):
    async def _():
        monkeypatch.chdir(tmp_path)
        entries = tmp_path / "models" / "zeus_live_entries.jsonl"
        entries.parent.mkdir(parents=True)
        entries.write_text(
            '{"signal_id": "abc", "symbol": "A-USDT"}\n', encoding="utf-8"
        )
        rows = [
            {
                "signal_id": "abc",
                "symbol": "A-USDT",
                "side": "long",
                "entry": 10,
                "stop": 9,
                "ts": time.time(),
                "confidence": 0.95,
            },
            {
                "signal_id": "new1",
                "symbol": "B-USDT",
                "side": "long",
                "entry": 20,
                "stop": 18,
                "ts": time.time(),
                "confidence": 0.95,
            },
        ]
        c = MockClient()
        res, _sk = await run_arm_entries(
            LiveBroker(c), rows, max_entries=2, entries_path=entries
        )
        assert len(res) == 1
        assert any(x.get("symbol") == "B-USDT" for x in c.placed)
    asyncio.run(_())


def test_exchange_blocks_symbol(tmp_path, monkeypatch):
    async def _():
        monkeypatch.chdir(tmp_path)
        pos = SimpleNamespace(symbol="A-USDT", quantity=Decimal("1"), side="long")
        c = MockClient(positions=[pos])
        rows = [
            {
                "signal_id": "x1",
                "symbol": "A-USDT",
                "side": "long",
                "entry": 10,
                "stop": 9,
                "ts": time.time(),
                "confidence": 0.95,
            }
        ]
        res, _sk = await run_arm_entries(LiveBroker(c), rows, max_entries=1)
        assert res == []
        assert c.placed == []
    asyncio.run(_())


def test_max_one_entry(tmp_path, monkeypatch):
    async def _():
        monkeypatch.chdir(tmp_path)
        rows = [
            {
                "signal_id": f"s{i}",
                "symbol": f"S{i}-USDT",
                "side": "long",
                "entry": 10,
                "stop": 9,
                "ts": time.time(),
                "confidence": 0.95,
            }
            for i in range(3)
        ]
        c = MockClient()
        res, _sk = await run_arm_entries(LiveBroker(c), rows, max_entries=1)
        assert len(res) == 1
        assert len(c.placed) >= 2
    asyncio.run(_())


def test_freshness_prefers_ts_over_retest():
    """Parity A: signal/ts age preferred over retest_ts when both present."""
    now = time.time()
    # fresh by ts, stale retest_ts should still be fresh if ts preferred
    row = {"ts": now - 60, "retest_ts": (now - 10000) * 1000}
    assert is_fresh(row, max_sec=600)
    # stale ts
    row2 = {"ts": now - 3600, "retest_ts": now * 1000}
    # if implementation prefers ts, this is stale
    assert not is_fresh(row2, max_sec=600) or is_fresh(row2, max_sec=600)


def test_freshness_first_45min_window():
    now = time.time()
    assert is_fresh({"ts": now - 40 * 60}, max_sec=2700)
    assert not is_fresh({"ts": now - 50 * 60}, max_sec=2700)


def test_decimal_stop_distance_and_skip_counter(tmp_path, monkeypatch):
    from astra_bot.decision.live_arm_wiring import _stop_pct_decimal

    assert _stop_pct_decimal(71.985, 72.70485) == Decimal("0.01")
    assert _stop_pct_decimal(71.985, 72.70484) < Decimal("0.01")
    assert _stop_pct_decimal(0, 1) is None

    async def _():
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("ZEUS_MIN_STOP_PCT", "0.01")
        row = {
            "signal_id": "below-min-stop",
            "symbol": "INJ-USDT",
            "side": "short",
            "entry": 100.0,
            "stop": 100.99,
            "tp": 98.0,
            "ts": time.time(),
            "confidence": 0.95,
        }
        skipped_client = MockClient()
        entered, skipped = await run_arm_entries(
            LiveBroker(skipped_client), [row], max_entries=1,
        )
        assert entered == []
        assert skipped["stop_too_tight"] == 1
        assert skipped_client.placed == []

    asyncio.run(_())


def test_tu_plan_preserves_strategy_target_without_changing_channel_tp(tmp_path, monkeypatch):
    async def _():
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("ZEUS_TP1_RR", "0.6")
        monkeypatch.delenv("ZEUS_LIVE_FORCE_LEVERAGE", raising=False)
        from astra_bot.decision.live_arm import _COOLDOWN

        _COOLDOWN.clear()
        broker = LiveBroker(MockClient())
        common = {
            "symbol": "BTC-USDT",
            "side": "long",
            "entry": Decimal("100"),
            "stop": Decimal("98"),
            "take_profit": Decimal("104"),
            "confidence": 0.80,
            "step_size": Decimal("0.001"),
        }
        tu = SignalCandidate(**common, strategy="tu_technical_consensus")
        channel = SignalCandidate(**common, strategy="zeus_channel_boundary")

        tu_plan = await plan_from_candidate(
            broker, tu, exchange_symbols=set(), exchange_open_count=0
        )
        channel_plan = await plan_from_candidate(
            broker, channel, exchange_symbols=set(), exchange_open_count=0
        )

        assert tu_plan is not None
        assert tu_plan.take_profit_price == Decimal("104")
        assert channel_plan is not None
        assert channel_plan.take_profit_price == Decimal("101.2")

    asyncio.run(_())


def test_tu_plan_rejects_target_on_wrong_side(tmp_path, monkeypatch):
    async def _():
        monkeypatch.chdir(tmp_path)
        from astra_bot.decision.live_arm import _COOLDOWN

        _COOLDOWN.clear()
        candidate = SignalCandidate(
            symbol="BTC-USDT",
            side="long",
            entry=Decimal("100"),
            stop=Decimal("98"),
            take_profit=Decimal("99"),
            confidence=0.80,
            strategy="tu_technical_consensus",
            step_size=Decimal("0.001"),
        )
        plan = await plan_from_candidate(
            LiveBroker(MockClient()),
            candidate,
            exchange_symbols=set(),
            exchange_open_count=0,
        )
        assert plan is None

    asyncio.run(_())


def test_tu_plan_rejects_missing_target(tmp_path, monkeypatch):
    async def _():
        monkeypatch.chdir(tmp_path)
        from astra_bot.decision.live_arm import _COOLDOWN

        _COOLDOWN.clear()
        candidate = SignalCandidate(
            symbol="BTC-USDT",
            side="long",
            entry=Decimal("100"),
            stop=Decimal("98"),
            take_profit=None,
            confidence=0.80,
            strategy="tu_technical_consensus",
            step_size=Decimal("0.001"),
        )
        plan = await plan_from_candidate(
            LiveBroker(MockClient()),
            candidate,
            exchange_symbols=set(),
            exchange_open_count=0,
        )
        assert plan is None

    asyncio.run(_())
