from __future__ import annotations

from astra_bot.research.alternating_channel_backtest import (
    _bias_aligned,
    _countertrend_confirmation,
    _simulate,
)


def test_backtest_uses_stop_first_when_stop_and_target_touch_same_bar():
    candles = [
        {"time": 1_800_000_000_000, "open": 100.0, "high": 103.0, "low": 98.0, "close": 101.0}
    ]
    trade = _simulate(candles, 0, "long", 100.0, 99.0, 102.0, [])
    assert trade is not None
    assert trade["reason"] == "stop"
    assert trade["exit"] == 99.0
    assert trade["net_r"] == -1.1


def test_backtest_charges_funding_paid_by_long():
    candles = [
        {"time": 1_800_000_000_000, "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.2},
        {"time": 1_800_000_900_000, "open": 100.2, "high": 102.5, "low": 100.0, "close": 102.2},
    ]
    funding = [{"time": 1_800_000_450_000, "rate": 0.0001}]
    trade = _simulate(candles, 0, "long", 100.0, 99.0, 102.0, funding)
    assert trade is not None
    assert trade["reason"] == "target"
    assert trade["funding_r"] == 0.01
    assert abs(trade["net_r"] - 1.89) < 1e-9


def test_countertrend_confirmation_requires_closed_rejection_bar():
    candles = [
        {"time": 0, "open": 100, "high": 101, "low": 99, "close": 100},
        {"time": 900_000, "open": 100, "high": 102, "low": 99, "close": 102.5},
        {"time": 1_800_000, "open": 102.5, "high": 103, "low": 101, "close": 102},
    ]
    assert _countertrend_confirmation(candles, 2, "long") is True
    assert _countertrend_confirmation(candles, 2, "short") is False



def test_bias_alignment_maps_long_to_up_and_short_to_down():
    assert _bias_aligned("up", "long") is True
    assert _bias_aligned("down", "short") is True
    assert _bias_aligned("down", "long") is False
    assert _bias_aligned("up", "short") is False
