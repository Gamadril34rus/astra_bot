"""Arm feed (astra_flow v2): pulse scan contract, dedup, pending IO.

Replaces the retired tests/test_live_arm_feed_channel.py (now in
tests/retired_2026_12/) — same guarantees, new detector.
"""
from __future__ import annotations

import json
import math
from types import SimpleNamespace

import pytest
from astra_bot.decision import live_arm_feed as feed

_FOUR_HOURS_MS = 14_400_000
_ONE_HOUR_MS = 3_600_000


def _bar(open_time, o, h, l, c, v):
    return SimpleNamespace(open_time=open_time, open=o, high=h, low=l, close=c, quote_volume=v)


def _uptrend_4h(n=70, base=100.0, step=0.8, vol=1000.0):
    return [
        _bar(i * _FOUR_HOURS_MS, base + i * step, base + i * step + 2.0,
             base + i * step - 1.5, base + i * step + 1.0, vol + i * 50)
        for i in range(n)
    ]


def _range_1h(n=60, base=100.0, vol=1000.0):
    bars = []
    for i in range(n):
        wiggle = math.sin(i / 3.0) * 1.0
        bars.append(_bar(i * _ONE_HOUR_MS, base, base + wiggle + 1.0, base + wiggle - 1.0,
                         base + wiggle, vol))
    return bars


def _breakout_1h(base=100.0, vol=1000.0):
    bars = _range_1h(base=base, vol=vol)
    hi_ref = max(b.high for b in bars[-13:-1])
    bars.append(_bar(len(bars) * _ONE_HOUR_MS, base, hi_ref + 3.0, base - 1.0,
                     hi_ref + 2.5, vol * 2.0))
    return bars


class _PulseClient:
    """Serves 4h uptrend + 1h breakout for every symbol; records calls."""

    def __init__(self):
        self.calls = []

    async def get_candles(self, symbol, timeframe, *, limit):
        self.calls.append((symbol, timeframe, limit))
        if timeframe == "4h":
            # 4h series ends on a forming bar (feed must strip it)
            series = _uptrend_4h()
            series.append(_bar(len(series) * _FOUR_HOURS_MS, 156.0, 157.0, 155.0, 156.5, 1200.0))
            return series
        series = _breakout_1h()
        # forming 1h bar (feed must strip it too)
        last = series[-1]
        series.append(_bar(last.open_time + _ONE_HOUR_MS, last.close, last.close + 1.0,
                           last.close - 1.0, last.close + 0.5, 1500.0))
        return series


@pytest.mark.asyncio
async def test_scan_symbol_pulse_candidate(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ZONE_TRADE_FILTER", raising=False)
    monkeypatch.setattr(feed, "_ZONE_CACHE", {})
    client = _PulseClient()
    row = await feed.scan_symbol(client, "BTC-USDT")
    assert row is not None
    assert row["strategy"] == "momentum_pulse"
    assert row["symbol"] == "BTC-USDT"
    assert row["side"] == "long"
    assert row["signal_id"].startswith("momentum_pulse|BTC-USDT|long|")
    # closed 1h bar timestamp used for the id (forming bar stripped)
    closed_open_ms = (len(_breakout_1h()) - 1) * _ONE_HOUR_MS
    assert int(row["signal_id"].rsplit("|", 1)[1]) == closed_open_ms
    assert row["regime"] == "BULL"
    assert row["confidence"] >= 0.90
    # both timeframes fetched with the documented limits
    assert ("BTC-USDT", "4h", feed.CANDLE_LIMIT) in client.calls
    assert ("BTC-USDT", "1h", feed.CANDLE_LIMIT) in client.calls


@pytest.mark.asyncio
async def test_scan_symbol_no_signal_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(feed, "_ZONE_CACHE", {})

    class _FlatClient:
        async def get_candles(self, symbol, timeframe, *, limit):
            if timeframe == "4h":
                return [
                    _bar(i * _FOUR_HOURS_MS, 100.0, 101.0, 99.0,
                         100.0 + math.sin(i / 4.0), 1000.0)
                    for i in range(70)
                ]
            return _range_1h()

    row = await feed.scan_symbol(_FlatClient(), "ETH-USDT")
    assert row is None


@pytest.mark.asyncio
async def test_produce_pending_dedup_and_journal(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(feed, "_ZONE_CACHE", {})
    monkeypatch.delenv("ZONE_TRADE_FILTER", raising=False)

    # journal writes go through live_arm_wiring.append_journal — isolate
    monkeypatch.setattr(
        "astra_bot.decision.live_arm_wiring.append_journal",
        lambda row: None,
        raising=True,
    )

    client = _PulseClient()
    rows = await feed.produce_pending(
        client, ("BTC-USDT", "ETH-USDT"),
        path=tmp_path / "pending.jsonl",
        seen_ids=set(),
    )
    assert len(rows) == 2
    pending_path = tmp_path / "pending.jsonl"
    assert pending_path.exists()
    persisted = [json.loads(line) for line in pending_path.read_text().splitlines()]
    assert {r["symbol"] for r in persisted} == {"BTC-USDT", "ETH-USDT"}
    assert all(r["strategy"] == "momentum_pulse" for r in persisted)

    # same signal ids already seen -> duplicate outcome, nothing new written
    seen = {r["signal_id"] for r in rows}
    rows2 = await feed.produce_pending(
        client, ("BTC-USDT", "ETH-USDT"),
        path=pending_path,
        seen_ids=seen,
    )
    assert rows2 == []


@pytest.mark.asyncio
async def test_produce_pending_skips_open_positions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(feed, "_ZONE_CACHE", {})
    monkeypatch.setattr(
        "astra_bot.decision.live_arm_wiring.append_journal",
        lambda row: None,
        raising=True,
    )
    positions_path = tmp_path / "positions.json"
    positions_path.write_text(json.dumps({
        "positions": {"BTC-USDT|long": {"symbol": "BTC-USDT", "side": "long"}}
    }), encoding="utf-8")

    import astra_bot.decision.live_positions as live_positions

    monkeypatch.setattr(live_positions, "DEFAULT_PATH", positions_path, raising=True)

    client = _PulseClient()
    rows = await feed.produce_pending(
        client, ("BTC-USDT",),
        path=tmp_path / "pending.jsonl",
        seen_ids=set(),
    )
    assert rows == []


def test_feed_symbols_universe_v5():
    """astra_flow v4 (owner 18.12): top-20 liquid pairs replace the v4 majors.

    The retired 8-pair universe produced a 36h zero-signal drought on
    17-18.12 (majors stuck in NEUTRAL chop while pulse setups existed only
    outside the feed). Mirrors FEED_SYMBOLS in live_arm_feed.py; see
    test_heal_ratchet_pack.test_feed_has_expand_coins for the len()==20
    cross-check.
    """
    assert feed.FEED_SYMBOLS == (
        "BTC-USDT", "ETH-USDT", "SOL-USDT", "BNB-USDT",
        "XRP-USDT", "DOGE-USDT", "LINK-USDT", "AVAX-USDT",
        "ZEC-USDT", "HYPE-USDT", "1000PEPE-USDT", "LTC-USDT",
        "ENA-USDT", "WLD-USDT", "NEAR-USDT", "TAO-USDT",
        "AAVE-USDT", "STRK-USDT", "SUI-USDT", "ADA-USDT",
    )
    assert feed.STRATEGY_NAME == "momentum_pulse"
    assert feed.SIGNAL_TIMEFRAME == "1h"
