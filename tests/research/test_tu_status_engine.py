"""Unit-тесты TUStatusEngine (ТЗ §11.1)."""
from __future__ import annotations

import pandas as pd
import pytest

from astra_bot.research.tu_status_engine import (
    MA_PERIODS,
    STATUS_UNRESOLVED,
    UNRESOLVED,
    build_status_panel,
)


class _Result:
    def __init__(self, value):
        self.value = value


def _frame(closes):
    n = len(closes)
    return pd.DataFrame({
        "open_time": pd.date_range("2026-01-01", periods=n, freq="30min", tz="UTC"),
        "open": closes,
        "high": [c * 1.001 for c in closes],
        "low": [c * 0.999 for c in closes],
        "close": closes,
        "volume": [1.0] * n,
    })


def _results(overrides: dict | None = None):
    base = {
        **{f"{p}{m}": _Result(100.0) for m in MA_PERIODS for p in ("SMA", "EMA")},
        "RSI": _Result(55.0), "UltimateOscillator": _Result(50.0),
        "MACD": _Result(2.5), "PPO": _Result(0.3), "Williams%R": _Result(-50.0),
        "CCI": _Result(42.0), "ADX": _Result(30.0),
        "StochRSI": _Result(70.0), "HMA5": _Result(99.0), "HMA9": _Result(99.0),
        "AwesomeOscillator": _Result(1.0), "Momentum": _Result(101.0),
        "BullPower": _Result(1.0), "BearPower": _Result(-1.0),
    }
    if overrides:
        base.update({k: _Result(v) for k, v in overrides.items()})
    return base


def test_confirmed_rules_classified():
    frame = _frame([100.0] * 300)
    panel = build_status_panel(_results(), frame=frame)
    assert panel.moving_averages["SMA5"]["status"] == "Neutral"  # цена == MA
    assert panel.technical_indicators["RSI"]["status"] == "Buy"  # 55 > 50
    assert panel.technical_indicators["MACD"]["status"] == "Buy"
    assert panel.technical_indicators["PPO"]["status"] == "Buy"
    assert panel.technical_indicators["UltimateOscillator"]["status"] == "Neutral"
    assert panel.technical_indicators["Williams%R"]["status"] == "Neutral"  # -50 середина


def test_rsi_midline_boundaries():
    frame = _frame([100.0] * 300)
    assert build_status_panel(_results({"RSI": 50.0}), frame=frame).technical_indicators["RSI"]["status"] == "Neutral"
    assert build_status_panel(_results({"RSI": 49.999}), frame=frame).technical_indicators["RSI"]["status"] == "Sell"
    # midline-50 — подтверждённое правило TU, не зоны 30/70
    assert build_status_panel(_results({"RSI": 70.0}), frame=frame).technical_indicators["RSI"]["status"] == "Buy"


def test_extremes_oscillators():
    frame = _frame([100.0] * 300)
    panel = build_status_panel(
        _results({"UltimateOscillator": 29.0, "Williams%R": -85.0, "CCI": -150.0}),
        frame=frame)
    assert panel.technical_indicators["UltimateOscillator"]["status"] == "Oversold"
    assert panel.technical_indicators["Williams%R"]["status"] == "Oversold"
    assert panel.technical_indicators["CCI"]["status"] == "Oversold"
    panel = build_status_panel(
        _results({"CCI": 150.0, "Williams%R": -15.0}), frame=frame)
    assert panel.technical_indicators["CCI"]["status"] == "Overbought"
    assert panel.technical_indicators["Williams%R"]["status"] == "Overbought"
    panel = build_status_panel(_results({"CCI": 42.0}), frame=frame)
    assert panel.technical_indicators["CCI"]["status"] == "Buy"


def test_unresolved_rows_never_invent():
    frame = _frame([100.0] * 300)
    panel = build_status_panel(_results(), frame=frame)
    for name in UNRESOLVED:
        assert panel.technical_indicators[name]["status"] == STATUS_UNRESOLVED
        assert panel.technical_indicators[name]["confidence"] == STATUS_UNRESOLVED


def test_votes_exclude_unresolved():
    frame = _frame([100.0] * 300)
    panel = build_status_panel(_results(), frame=frame)
    ta = panel.votes["technical_indicators"]
    # 6 подтверждённых TA-строк: RSI Buy, UO Neutral, MACD Buy, PPO Buy,
    # W%R Neutral, CCI Buy -> buy=4, neutral=2; 7 строк не голосуют
    assert ta["unresolved"] == 7
    assert ta["total"] == 13
    assert ta["buy"] == 4 and ta["neutral"] == 2 and ta["sell"] == 0
    ma = panel.votes["moving_averages"]
    assert ma["total"] == 12 and ma["unresolved"] == 0


def test_insufficient_history():
    # короткая история: MA-строки считаются, Ichimoku/DI-зависимые строки — Unresolved
    panel = build_status_panel(_results(), frame=_frame([100.0] * 20))
    assert panel.moving_averages["SMA5"]["status"] in ("Buy", "Sell", "Neutral")
    assert panel.technical_indicators["RSI"]["status"] == "Buy"  # значения поданы напрямую
    # пустой фрейм — отказ
    with pytest.raises(ValueError):
        build_status_panel(_results(), frame=_frame([]))


def test_ma_status_direction():
    frame = _frame([100.0] * 300)
    panel = build_status_panel(_results({"SMA5": 90.0, "EMA5": 110.0}),
                               frame=frame, price=100.0)
    assert panel.moving_averages["SMA5"]["status"] == "Buy"
    assert panel.moving_averages["EMA5"]["status"] == "Sell"


def test_aggregation_source_marking():
    frame = _frame([100.0] * 300)
    panel = build_status_panel(_results(), frame=frame)
    assert panel.aggregation_source == "ASTRA_TU_RECONSTRUCTION"
