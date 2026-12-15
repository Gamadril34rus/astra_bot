"""Unit-тесты TU time sync (§4) и TURiskEngine (§8.1)."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from astra_bot.research.tu_risk_engine import (
    DD_HALT_PCT, RiskHalted, RiskPosition, RiskState, TURiskEngine,
)
from astra_bot.research.tu_time_sync import (
    AlignmentVerdict,
    DesyncJournal,
    resolve_alignment,
    signal_freshness,
)


# ---------------------------------------------------------------- time sync
def _frame(n: int = 60, step_min: int = 30, start="2026-01-01"):
    return pd.DataFrame({
        "open_time": pd.date_range(start, periods=n, freq=f"{step_min}min", tz="UTC"),
        "open": [100.0] * n, "high": [101.0] * n, "low": [99.0] * n,
        "close": [100.0] * n, "volume": [1.0] * n,
    })


def test_alignment_unverified_without_evidence():
    frame = _frame()
    snap = pd.Timestamp("2026-01-01T12:00", tz="UTC")
    verdict = resolve_alignment(snapshot_time=snap, frame=frame, timeframe="30m",
                                step_ms=30 * 60_000)
    assert verdict.mode == "alignment_unverified"
    assert verdict.verified is False


def test_alignment_last_closed_with_evidence():
    frame = _frame()
    snap = pd.Timestamp("2026-01-01T12:00", tz="UTC")
    # значения соответствуют предпоследней закрытой свече -> previous_closed
    def getter(idx):
        return {"SMA5": 100.0 if idx == 22 else 200.0}
    verdict = resolve_alignment(
        snapshot_time=snap, frame=frame, timeframe="30m", step_ms=30 * 60_000,
        observed_values={"SMA5": 100.0}, value_getter=getter)
    assert verdict.mode == "previous_closed"
    assert verdict.verified is True


def test_freshness_gate():
    close = pd.Timestamp("2026-01-01T12:00", tz="UTC")
    fresh = signal_freshness(decision_time=pd.Timestamp("2026-01-01T12:30", tz="UTC"),
                             bar_close=close, timeframe="1h", step_ms=3_600_000)
    assert fresh["fresh"] is True
    stale = signal_freshness(decision_time=pd.Timestamp("2026-01-01T13:30", tz="UTC"),
                             bar_close=close, timeframe="1h", step_ms=3_600_000)
    assert stale["fresh"] is False and stale["stale_reason"]
    aged = signal_freshness(decision_time=pd.Timestamp("2026-01-01T14:00", tz="UTC"),
                            bar_close=close, timeframe="1h", step_ms=3_600_000,
                            max_snapshot_age_s=3600)
    assert aged["fresh"] is False


def test_desync_journal(tmp_path: Path):
    journal = DesyncJournal(tmp_path / "desync.jsonl")
    verdict = AlignmentVerdict("alignment_unverified", None, None, False, "no evidence")
    journal.record(symbol="BTC-USDT", timeframe="5m",
                   snapshot_time="2026-12-12T09:00:00Z", alignment=verdict)
    summary = journal.summary()
    assert summary["entries"] == 1
    assert summary["by_timeframe"]["5m"]["alignment_unverified"] == 1


# ---------------------------------------------------------------- risk engine
def _engine(equity=10_000, halted=False, dd=Decimal("0")):
    engine = TURiskEngine()
    engine.state = RiskState(Decimal(str(equity)), Decimal(str(equity)))
    if halted:
        engine.state.halted = True
        engine.state.halt_reason = "drawdown"
    engine.state.equity = Decimal(str(equity)) * (1 - dd)
    return engine


def test_size_from_stop_distance():
    engine = _engine(10_000)
    plan = engine.size_position(
        symbol="BTC-USDT", direction="long",
        entry=Decimal("100"), stop=Decimal("95"), take=Decimal("110"),
        open_positions=[], step_size=Decimal("0"))
    assert plan is not None
    # риск 1% = 100; дистанция 5 -> qty = 20
    assert plan.qty == Decimal("20")
    assert plan.levels_source == "ASTRA_RISK_MODULE"


def test_risk_halt_blocks_new_entries():
    engine = _engine(10_000, halted=True)
    with pytest.raises(RiskHalted):
        engine.size_position(
            symbol="BTC-USDT", direction="long",
            entry=Decimal("100"), stop=Decimal("95"), take=Decimal("110"),
            open_positions=[], step_size=Decimal("0"))


def test_drawdown_triggers_halt():
    engine = _engine(10_000)
    engine.state.update_equity(Decimal("8990"))  # -10.1%
    assert engine.state.halted is True
    assert engine.state.drawdown_pct >= DD_HALT_PCT


def test_one_position_per_symbol_and_caps():
    engine = _engine(10_000)
    open_pos = [RiskPosition("BTC-USDT", "long", Decimal("100"), Decimal("100"), Decimal("95"))]
    plan = engine.size_position(
        symbol="BTC-USDT", direction="long",
        entry=Decimal("100"), stop=Decimal("95"), take=Decimal("110"),
        open_positions=open_pos, step_size=Decimal("0"))
    assert plan is None  # дубликат инструмента

    others = [RiskPosition(f"S{i}-USDT", "long", Decimal("50"), Decimal("100"), Decimal("95"))
              for i in range(3)]
    plan = engine.size_position(
        symbol="BTC-USDT", direction="long",
        entry=Decimal("100"), stop=Decimal("95"), take=Decimal("110"),
        open_positions=others, step_size=Decimal("0"))
    assert plan is None  # максимум одинаковых направлений

    plan = engine.size_position(
        symbol="BTC-USDT", direction="short",
        entry=Decimal("100"), stop=Decimal("105"), take=Decimal("90"),
        open_positions=others, step_size=Decimal("0"))
    assert plan is not None  # противоположное направление — можно


def test_stop_must_bracket_entry():
    engine = _engine(10_000)
    assert engine.size_position(
        symbol="X", direction="long", entry=Decimal("100"),
        stop=Decimal("110"), take=Decimal("90"),
        open_positions=[], step_size=Decimal("0")) is None
    assert engine.size_position(
        symbol="X", direction="short", entry=Decimal("100"),
        stop=Decimal("90"), take=Decimal("110"),
        open_positions=[], step_size=Decimal("0")) is None


def test_leverage_cap_rejects():
    engine = _engine(100)  # маленький баланс
    plan = engine.size_position(
        symbol="X", direction="long",
        entry=Decimal("100"), stop=Decimal("99.99"), take=Decimal("101"),
        open_positions=[], step_size=Decimal("0"), max_leverage=5)
    # риск 1$ / дистанция 0.01 -> qty 100 -> notional 10000 -> lev 100 > 5
    assert plan is None
