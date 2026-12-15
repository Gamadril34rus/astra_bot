"""Unit-тесты TUMultiTimeframeEngine (§6) + integration полного пути (§11.4)."""
from __future__ import annotations

import os
from decimal import Decimal

import pandas as pd
import pytest

from astra_bot.research.tu_risk_engine import RiskState, TURiskEngine
from astra_bot.research.tu_strategy_engine import (
    TUMultiTimeframeEngine,
    TUSignal,
    TUStrategyConfig,
)
from astra_bot.research.tu_time_sync import signal_freshness


def _panels(buy_ma=12, sell_ma=0, buy_ta=6, sell_ta=0):
    def panel(ma_buy, ma_sell, ta_buy, ta_sell):
        return {"votes": {
            "moving_averages": {"buy": ma_buy, "sell": ma_sell,
                                "neutral": 12 - ma_buy - ma_sell},
            "technical_indicators": {"buy": ta_buy, "sell": ta_sell,
                                     "neutral": 6 - ta_buy - ta_sell},
        }}
    return {"30m": panel(buy_ma, sell_ma, buy_ta, sell_ta),
            "1h": panel(buy_ma, sell_ma, buy_ta, sell_ta)}


def _bar_closes():
    now = pd.Timestamp.now(tz="UTC").floor("h")
    return {"30m": now.isoformat(), "1h": now.isoformat()}


def _decision_time():
    return pd.Timestamp.now(tz="UTC").isoformat()


def test_confirmed_consensus_long():
    engine = TUMultiTimeframeEngine(TUStrategyConfig(scenario="A"))
    signal, reason = engine.evaluate(
        symbol="BTC-USDT", panels=_panels(), bar_closes=_bar_closes(),
        decision_time=_decision_time())
    assert signal is not None and signal.direction == "long"
    assert reason == "confirmed"
    assert signal.aggregation_source == "ASTRA_TU_RECONSTRUCTION"


def test_threshold_blocks_weak_majority():
    engine = TUMultiTimeframeEngine(TUStrategyConfig(scenario="A"))
    # всего 11 buy из 18 голосующих = 0.611 < 0.62
    signal, reason = engine.evaluate(
        symbol="X", panels=_panels(buy_ma=11, buy_ta=0, sell_ma=0, sell_ta=0),
        bar_closes=_bar_closes(), decision_time=_decision_time())
    assert signal is None and reason == "below_strict_vote_threshold"


def test_timeframe_conflict_rejected():
    engine = TUMultiTimeframeEngine(TUStrategyConfig(scenario="A"))
    panels = _panels()
    panels["1h"] = _panels(sell_ma=12, buy_ma=0, sell_ta=6, buy_ta=0)["1h"]
    signal, reason = engine.evaluate(
        symbol="X", panels=panels, bar_closes=_bar_closes(),
        decision_time=_decision_time())
    assert signal is None and reason == "timeframe_direction_conflict"


def test_stale_signal_rejected():
    engine = TUMultiTimeframeEngine(TUStrategyConfig(scenario="A", max_bar_age_seconds=0.1))
    bars = {"30m": "2026-01-01T00:00:00+00:00", "1h": "2026-01-01T00:00:00+00:00"}
    signal, reason = engine.evaluate(
        symbol="X", panels=_panels(), bar_closes=bars,
        decision_time="2026-12-12T00:00:00+00:00")
    assert signal is None and reason.startswith("stale_signal")


def test_duplicate_signal_detected():
    assert TUMultiTimeframeEngine.is_duplicate("abc", {"abc"}) is True
    assert TUMultiTimeframeEngine.is_duplicate("abc", set()) is False


def test_scenario_b_requires_4h():
    engine = TUMultiTimeframeEngine(TUStrategyConfig(scenario="B"))
    panels = _panels()
    htf = {"votes": {
        "moving_averages": {"buy": 12, "sell": 0, "neutral": 0},
        "technical_indicators": {"buy": 6, "sell": 0, "neutral": 0}}}
    panels["4h"] = htf
    bars = _bar_closes()
    bars["4h"] = pd.Timestamp.now(tz="UTC").floor("h").isoformat()
    signal, _ = engine.evaluate(symbol="X", panels=panels, bar_closes=bars,
                                decision_time=_decision_time())
    assert signal is not None and signal.scenario == "B"
    # 4h против -> отказ
    panels["4h"] = {"votes": {
        "moving_averages": {"buy": 0, "sell": 12, "neutral": 0},
        "technical_indicators": {"buy": 0, "sell": 6, "neutral": 0}}}
    signal, reason = engine.evaluate(symbol="X", panels=panels, bar_closes=bars,
                                      decision_time=_decision_time())
    assert signal is None and reason == "htf_direction_conflict"


def test_scenario_d_btc_filter():
    engine = TUMultiTimeframeEngine(TUStrategyConfig(scenario="D"))
    btc = _panels(sell_ma=12, buy_ma=0, sell_ta=6, buy_ta=0)
    # BTC против -> отказ
    signal, reason = engine.evaluate(
        symbol="ETH-USDT", panels=_panels(), bar_closes=_bar_closes(),
        decision_time=_decision_time(), btc_panels=btc)
    assert signal is None and reason == "btc_market_direction_conflict"
    # BTC согласен -> сигнал
    signal, _ = engine.evaluate(
        symbol="ETH-USDT", panels=_panels(), bar_closes=_bar_closes(),
        decision_time=_decision_time(), btc_panels=_panels())
    assert signal is not None


# ------------------------------------------------------------ integration
def test_full_path_candles_to_journal(tmp_path, monkeypatch):
    """BingX candles -> history -> statuses -> consensus -> strategy -> risk
    -> DEMO plan (prepared, not sent) -> journal (TZ §11.4)."""
    from astra_bot.research.tu_backtest import TUBacktester, BacktestConfig
    from astra_bot.research.tu_demo_execution import (
        TUTradeJournal, assert_demo_mode, build_demo_plan, run_preflight,
    )

    monkeypatch.delenv("ZEUS_MAINNET", raising=False)
    monkeypatch.setenv("ZEUS_VST", "1")
    assert_demo_mode()

    import numpy as np
    n = 600
    rng = np.random.default_rng(3)
    closes = 100 + np.cumsum(rng.normal(0, 0.4, n))
    frame = pd.DataFrame({
        "open_time": pd.date_range("2026-01-01", periods=n, freq="30min", tz="UTC"),
        "open": closes, "high": closes * 1.002, "low": closes * 0.998,
        "close": closes, "volume": [5.0] * n,
    })

    bt = TUBacktester(BacktestConfig(scenario="A"))
    prepared = {"30m": {
        "frame": frame,
        "votes": pd.DataFrame({
            "ma_buy": [12] * n, "ma_sell": [0] * n, "ma_neutral": [0] * n,
            "ta_buy": [6] * n, "ta_sell": [0] * n, "ta_neutral": [0] * n}),
        "atr": np.full(n, 1.0),
        "open_time": (frame["open_time"].astype("int64") // 10**6).to_numpy(),
        "open": frame["open"].to_numpy(), "high": frame["high"].to_numpy(),
        "low": frame["low"].to_numpy(), "close": frame["close"].to_numpy(),
    }, "1h": {
        "frame": frame,
        "votes": pd.DataFrame({
            "ma_buy": [12] * n, "ma_sell": [0] * n, "ma_neutral": [0] * n,
            "ta_buy": [6] * n, "ta_sell": [0] * n, "ta_neutral": [0] * n}),
        "atr": np.full(n, 1.0),
        "open_time": (frame["open_time"].astype("int64") // 10**6).to_numpy(),
        "open": frame["open"].to_numpy(), "high": frame["high"].to_numpy(),
        "low": frame["low"].to_numpy(), "close": frame["close"].to_numpy(),
    }}
    last_ms = int(prepared["30m"]["open_time"][-1])
    panels, bar_closes, ok = bt._panels_at(prepared, last_ms)
    assert ok
    signal, reason = bt.strategy.evaluate(
        symbol="BTC-USDT", panels=panels, bar_closes=bar_closes,
        decision_time=pd.Timestamp(last_ms, unit="ms", tz="UTC").isoformat())
    assert signal is not None and signal.direction == "long"

    risk = TURiskEngine()
    risk.state = RiskState(Decimal("10000"), Decimal("10000"))
    plan = risk.size_position(
        symbol="BTC-USDT", direction="long",
        entry=Decimal("100"), stop=Decimal("98.5"), take=Decimal("102.25"),
        open_positions=[], step_size=Decimal("0"))
    assert plan is not None

    preflight = run_preflight(
        signal=signal, plan=plan, risk=risk, open_positions={},
        exchange_symbols={"BTC-USDT"}, now_ms=last_ms + 60_000)
    assert preflight.ok
    demo_plan = build_demo_plan(signal, plan, preflight)
    assert demo_plan.status == "prepared"
    assert demo_plan.mark == "TU DEMO by Gamadril"

    journal = TUTradeJournal(tmp_path / "journal.jsonl")
    journal.record("entry", demo_plan.to_dict())
    decisions = journal.decisions()
    assert len(decisions) == 1
    assert decisions[0]["notify_telegram"] is True
