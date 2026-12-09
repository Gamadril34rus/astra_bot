from __future__ import annotations

import pytest

from astra_bot.research.tu_backtest_engine import BacktestConfig, simulate


def candles():
    return [
        {"open_time_ms": 0, "close_time_ms": 900_000, "open": 100, "high": 101, "low": 99, "close": 99},
        {"open_time_ms": 900_000, "close_time_ms": 1_800_000, "open": 100, "high": 101, "low": 99.5, "close": 101},
        {"open_time_ms": 1_800_000, "close_time_ms": 2_700_000, "open": 101, "high": 103, "low": 98, "close": 100},
    ]


def signal(**overrides):
    row = {
        "available_at_ms": 900_000,
        "side": "long",
        "status_calibrated": True,
        "entry_eligible": True,
    }
    row.update(overrides)
    return row


def test_unverified_or_ineligible_signal_is_rejected():
    report = simulate(
        candles(),
        [signal(status_calibrated=False), signal(entry_eligible=False)],
        [],
        BacktestConfig(stop_pct=0.01, take_profit_pct=0.02),
    )
    assert report["trade_count"] == 0
    assert report["signals_rejected_unverified"] == 2
    assert report["trading_enabled"] is False


def test_enters_next_15m_open_and_stop_wins_collision_with_fees_and_funding():
    report = simulate(
        candles(),
        [signal()],
        [{"funding_time_ms": 1_800_000, "funding_rate": 0.001}],
        BacktestConfig(stop_pct=0.01, take_profit_pct=0.02, fee_rate=0.0005),
    )
    assert report["trade_count"] == 1
    trade = report["trades"][0]
    assert trade["entry_time_ms"] == 900_000
    assert trade["entry_price"] == pytest.approx(100)
    assert trade["exit_reason"] == "stop"
    assert trade["exit_price"] == pytest.approx(99)
    assert trade["gross_pnl_per_unit"] == pytest.approx(-1)
    assert trade["fees_per_unit"] == pytest.approx(0.0995)
    assert trade["funding_cost_per_unit"] == pytest.approx(0.101)
    assert trade["net_pnl_per_unit"] == pytest.approx(-1.2005)
    assert report["profit_factor"] == pytest.approx(0.0)
    assert report["expectancy_per_trade_return"] == pytest.approx(-0.012005)
    assert report["max_drawdown_fraction"] == pytest.approx(0.012005)
    assert report["monthly"]["1970-01"]["trade_count"] == 1


def test_overlapping_signals_do_not_open_concurrent_positions():
    report = simulate(
        candles(),
        [signal(), signal(available_at_ms=1_800_000)],
        [],
        BacktestConfig(stop_pct=0.01, take_profit_pct=0.02),
    )
    assert report["trade_count"] == 1


def test_config_rejects_hold_longer_than_nine_hours():
    with pytest.raises(ValueError, match="max_hold"):
        BacktestConfig(stop_pct=0.01, take_profit_pct=0.02, max_hold_ms=9 * 60 * 60 * 1000 + 1)


def test_candle_gaps_are_rejected():
    rows = candles()
    rows[2]["open_time_ms"] += 900_000
    rows[2]["close_time_ms"] += 900_000
    with pytest.raises(ValueError, match="candle_gap_or_overlap"):
        simulate(rows, [], [], BacktestConfig(stop_pct=0.01, take_profit_pct=0.02))


def test_stop_gap_fills_at_worse_open_price():
    rows = candles()
    rows[2]["open"] = 98
    report = simulate(
        rows,
        [signal()],
        [],
        BacktestConfig(stop_pct=0.01, take_profit_pct=0.02),
    )
    trade = report["trades"][0]
    assert trade["exit_reason"] == "stop"
    assert trade["exit_price"] == pytest.approx(98)


def test_max_hold_must_align_to_15m_bars():
    with pytest.raises(ValueError, match="15m_multiple"):
        BacktestConfig(stop_pct=0.01, take_profit_pct=0.02, max_hold_ms=8 * 60 * 60 * 1000 + 1)
