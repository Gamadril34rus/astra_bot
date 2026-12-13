from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from astra_bot.research.tu_indicator_history import (
    calculate_indicator_history,
    history_metadata,
)
from astra_bot.research.tu_indicator_reconstruction import build_tu_panel, calculate_indicators


def make_candles(count: int = 1_100) -> list[dict[str, object]]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows: list[dict[str, object]] = []
    price = 100.0
    for index in range(count):
        price *= 1 + (0.001 if index % 7 < 4 else -0.0004)
        opened = price * 0.999
        rows.append({
            "timestamp": (start + timedelta(hours=index)).isoformat(),
            "close_time": (start + timedelta(hours=index + 1)).isoformat(),
            "open": opened,
            "high": price * 1.002,
            "low": opened * 0.998,
            "close": price,
            "volume": 10.0 + index,
        })
    return rows


def test_history_has_one_row_per_closed_candle_and_all_indicator_columns() -> None:
    candles = make_candles()
    history = calculate_indicator_history(candles)
    assert len(history) == len(candles)
    assert history["open_time_utc"].iloc[0].startswith("2026-01-01T00:00:00")
    assert history["close_time_utc"].iloc[-1].startswith("2026-02-15T20:00:00")
    assert sum(column.startswith("value__") for column in history.columns) == 27
    assert sum(column.startswith("status__") for column in history.columns) == 27
    assert history["tu_status_calibrated"].eq(False).all()
    assert history["entry_eligible"].eq(False).all()
    assert sum(column.startswith("tu_status__") for column in history.columns) == 25
    assert history.filter(like="tu_status__").notna().all().all()


def test_last_history_row_matches_snapshot_calculation_for_all_raw_indicators() -> None:
    candles = make_candles()
    history = calculate_indicator_history(candles)
    snapshot = {item.name: item for item in calculate_indicators(candles)}
    for name, result in snapshot.items():
        historical_value = history[f"value__{name}"].iloc[-1]
        if result.value is None:
            assert pd.isna(historical_value), name
        else:
            assert historical_value == pytest.approx(result.value, rel=1e-10, abs=1e-10), name
        assert history[f"status__{name}"].iloc[-1] == result.status, name



def test_every_history_row_matches_its_closed_prefix_snapshot() -> None:
    candles = make_candles(90)
    history = calculate_indicator_history(candles)

    for index, candle in enumerate(candles):
        snapshot = calculate_indicators(
            candles[: index + 1],
            decision_time=candle["close_time"],
        )
        panel = build_tu_panel(snapshot)
        for result in snapshot:
            historical_value = history[f"value__{result.name}"].iloc[index]
            if result.value is None:
                assert pd.isna(historical_value), (index, result.name)
            else:
                assert historical_value == pytest.approx(
                    result.value, rel=1e-10, abs=1e-10
                ), (index, result.name)
            assert history[f"status__{result.name}"].iloc[index] == result.status, (
                index, result.name
            )

        for row in panel["technical_indicators"]:
            assert history[f"tu_status__{row['name']}"].iloc[index] == row["status"], (
                index, row["name"]
            )

def test_history_excludes_unclosed_candles_at_decision_time() -> None:
    candles = make_candles()
    decision = candles[-2]["close_time"]
    history = calculate_indicator_history(candles, decision_time=decision)
    assert len(history) == len(candles) - 1
    assert history["close_time_utc"].iloc[-1] == pd.Timestamp(decision).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def test_history_is_causal_future_candles_do_not_change_prior_rows() -> None:
    candles = make_candles()
    baseline = calculate_indicator_history(candles)
    altered = [dict(row) for row in candles]
    for row in altered[-25:]:
        row["open"] = float(row["open"]) * 1.7
        row["high"] = float(row["high"]) * 1.7
        row["low"] = float(row["low"]) * 1.7
        row["close"] = float(row["close"]) * 1.7
    changed = calculate_indicator_history(altered)
    cutoff = len(candles) - 25
    pd.testing.assert_frame_equal(
        baseline.iloc[:cutoff].reset_index(drop=True),
        changed.iloc[:cutoff].reset_index(drop=True),
        check_exact=True,
    )


def test_history_metadata_never_claims_tu_calibration() -> None:
    metadata = history_metadata(calculate_indicator_history(make_candles()))
    assert metadata["bar_count"] == 1_100
    assert metadata["indicator_value_columns"] == 27
    assert metadata["indicator_status_columns"] == 27
    assert metadata["status_calibrated"] is False
    assert metadata["entry_eligible"] is False


def test_tu_panel_projection_matches_existing_snapshot_for_last_bar() -> None:
    candles = make_candles()
    history = calculate_indicator_history(candles)
    snapshot = calculate_indicators(candles)
    panel = build_tu_panel(snapshot)
    for row in panel["technical_indicators"]:
        assert history[f"tu_status__{row['name']}"].iloc[-1] == row["status"], row["name"]
    assert history["tu_status_calibrated"].eq(False).all()
    assert history["entry_eligible"].eq(False).all()


def test_history_has_twenty_five_tu_status_series() -> None:
    history = calculate_indicator_history(make_candles(120))
    tu_status_columns = [
        column for column in history.columns if column.startswith("tu_status__")
    ]
    assert len(tu_status_columns) == 25
    assert sum(column.startswith(("tu_status__SMA", "tu_status__EMA")) for column in tu_status_columns) == 12
    expected_technical = {
        "RSI", "PPO", "StochRSI", "MACD", "CCI", "Ichimoku", "HMA",
        "Williams%R", "ADX", "AwesomeOscillator", "Momentum", "BullBearPower",
        "UltimateOscillator",
    }
    assert {column.removeprefix("tu_status__") for column in tu_status_columns
            if not column.startswith(("tu_status__SMA", "tu_status__EMA"))} == expected_technical
    assert history[tu_status_columns].notna().all().all()
    assert history["tu_status_calibrated"].eq(False).all()
    assert history["entry_eligible"].eq(False).all()
