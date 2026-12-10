from __future__ import annotations

import csv
import json
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
from astra_bot.research.tu_indicator_reconstruction import (
    _adx,
    _buy_else_sell,
    _rsi,
    _zone_direction,
    aggregate_tu_panel_snapshots,
    analyse,
    build_tu_panel,
    calculate_indicators,
    compare_tu_panel_snapshot,
    evaluate_tu_timeframe_agreement,
    summarise,
)
from scripts.archive_bingx_usdm_candles import DEFAULT_TIMEFRAMES, TIMEFRAME_MS
from scripts.replay_tu_indicator_archive import (
    DEFAULT_TIMEFRAMES as REPLAY_DEFAULT_TIMEFRAMES,
)
from scripts.replay_tu_indicator_archive import (
    TIMEFRAME_MS as REPLAY_TIMEFRAME_MS,
)
from scripts.replay_tu_indicator_archive import (
    load_archive_csv,
    replay_archives,
)
from scripts.replay_tu_indicator_archive import (
    main as replay_main,
)


def make_candles(count: int = 1100) -> list[dict[str, object]]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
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


def test_complete_indicator_panel_and_explicit_groups() -> None:
    results = calculate_indicators(make_candles())
    assert len(results) == 27
    summary = summarise(results)
    assert summary["moving_averages"]["total"] == 12
    assert summary["technical_indicators"]["total"] == 15
    assert summary["is_official_tu_formula"] is False
    assert summary["aggregation"] == "not_calculated_correlated_indicators_are_not_independent_votes"
    by_name = {item.name: item for item in results}
    assert by_name["MACD"].params == {"fast": 12, "slow": 26, "signal": 9}
    assert by_name["PPO"].params == {"fast": 12, "slow": 26, "signal": 9}
    assert by_name["HMA5"].group == "oscillators"
    assert by_name["HMA9"].group == "oscillators"
    assert by_name["MACD"].formula
    assert by_name["PPO"].formula
    assert all(not item.formula.startswith("standard_") for item in results)
    assert sum(summary["provider_comparable_counts"]["moving_averages"].values()) == 12
    assert sum(summary["provider_comparable_counts"]["indicators"].values()) == 15
    assert all(item.value is not None for item in results)


def test_multiline_indicators_expose_component_values() -> None:
    by_name = {item.name: item for item in calculate_indicators(make_candles())}

    assert set(by_name["MACD"].components or {}) == {"macd", "signal", "histogram"}
    assert set(by_name["PPO"].components or {}) == {"ppo", "signal", "histogram"}
    assert set(by_name["StochRSI"].components or {}) == {"raw_k", "k", "d"}
    assert set(by_name["ADX"].components or {}) == {"plus_di", "minus_di"}
    assert set(by_name["Ichimoku"].components or {}) == {
        "tenkan", "kijun", "senkou_a_visible", "senkou_b_visible",
        "cloud_top", "cloud_bottom",
    }
    assert all(
        value is not None
        for name in ("MACD", "PPO", "StochRSI", "ADX", "Ichimoku")
        for value in (by_name[name].components or {}).values()
    )



def test_tu_panel_matches_published_12_ma_plus_13_indicator_inventory() -> None:
    raw = calculate_indicators(make_candles())
    panel = build_tu_panel(raw)
    assert len(panel["moving_averages"]) == 12
    assert len(panel["technical_indicators"]) == 13
    assert [row["name"] for row in panel["technical_indicators"]] == [
        "PPO", "UltimateOscillator", "StochRSI", "MACD", "CCI", "Ichimoku",
        "HMA", "RSI", "Williams%R", "ADX", "AwesomeOscillator", "Momentum",
        "BullBearPower",
    ]
    by_name = {row["name"]: row for row in panel["technical_indicators"]}
    assert by_name["HMA"]["value"] is None
    assert by_name["HMA"]["status"] == "Unverified"
    assert by_name["HMA"]["status_provenance"] == "hma_composite_status_not_resolved_from_public_panel"
    assert set(by_name["HMA"]["components"]) == {"hma5", "hma9"}
    assert by_name["BullBearPower"]["value"] is None
    assert set(by_name["BullBearPower"]["components"]) == {"bull_power", "bear_power"}
    assert panel["status_calibrated"] is False
    assert panel["entry_eligible"] is False
    assert any("ADX" in reason for reason in panel["blocking_reasons"])
    assert panel["candidate_buy_share_of_directional"] is None
    assert panel["candidate_counts"]["unverified"] == 11
    assert panel["combined_vote_counts"]["total"] == 25
    assert panel["combined_vote_counts"]["unverified"] >= 11



def test_provider_status_projection_uses_observed_extreme_and_midline_rules() -> None:
    raw = calculate_indicators(make_candles())
    values = {
        "RSI": 76.56,
        "UltimateOscillator": 67.40,
        "StochRSI": 81.49,
        "Williams%R": -53.32,
        "CCI": -7.07,
        "AwesomeOscillator": 1.59,
        "Momentum": 106.0,
    }
    adjusted = [replace(item, value=values[item.name]) if item.name in values else item for item in raw]
    panel = build_tu_panel(adjusted)
    rows = {item["name"]: item for item in panel["technical_indicators"]}

    assert rows["RSI"]["status"] == "Buy"
    assert rows["UltimateOscillator"]["status"] == "Neutral"
    assert rows["StochRSI"]["status"] == "Unverified"
    assert "conflict" in rows["StochRSI"]["status_provenance"]
    assert rows["Williams%R"]["status"] == "Unverified"
    assert rows["CCI"]["status"] == "Unverified"
    assert rows["AwesomeOscillator"]["status"] == "Unverified"
    assert rows["Momentum"]["status"] == "Unverified"
    assert rows["MACD"]["status"] == "Unverified"
    assert "zero_line_direction" in rows["MACD"]["status_provenance"]
    assert rows["ADX"]["status"] == "Unverified"
    assert rows["ADX"]["components"]
    assert "di_components" in rows["ADX"]["status_provenance"]
    assert panel["status_calibrated"] is False
    assert panel["entry_eligible"] is False


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("UltimateOscillator", 29.99, "Oversold"),
        ("UltimateOscillator", 30.0, "Oversold"),
        ("UltimateOscillator", 50.0, "Neutral"),
        ("UltimateOscillator", 70.0, "Overbought"),

    ],
)
def test_provider_oscillator_status_boundaries_with_midline_direction(
    name: str, value: float, expected: str
) -> None:
    raw = calculate_indicators(make_candles())
    adjusted = [replace(item, value=value) if item.name == name else item for item in raw]
    panel = build_tu_panel(adjusted)
    rows = {item["name"]: item for item in panel["technical_indicators"]}
    assert rows[name]["status"] == expected


@pytest.mark.parametrize("value", [0.0, 20.0, 31.34, 40.90, 48.13, 50.0, 64.41, 77.51, 81.49, 100.0])
def test_provider_stochrsi_status_remains_unverified_across_all_zones(
    value: float,
) -> None:
    raw = calculate_indicators(make_candles())
    adjusted = [
        replace(item, value=value) if item.name == "StochRSI" else item
        for item in raw
    ]
    panel = build_tu_panel(adjusted)
    row = next(
        item for item in panel["technical_indicators"]
        if item["name"] == "StochRSI"
    )
    assert row["status"] == "Unverified"
    assert row["entry_eligible"] is False



def test_williams_provider_status_remains_unverified_near_observed_sell_boundary() -> None:
    raw = calculate_indicators(make_candles())
    adjusted = [replace(item, value=-20.07) if item.name == "Williams%R" else item for item in raw]
    panel = build_tu_panel(adjusted)
    rows = {item["name"]: item for item in panel["technical_indicators"]}
    assert rows["Williams%R"]["status"] == "Unverified"
    assert "conflicts" in rows["Williams%R"]["status_provenance"]


def test_tu_30m_1h_gate_fails_closed_for_uncalibrated_panel() -> None:
    panel = build_tu_panel(calculate_indicators(make_candles()))
    result = evaluate_tu_timeframe_agreement(panel, panel)
    assert result["eligible"] is False
    assert result["direction"] is None
    assert result["timeframes"]["30m"]["blocking_reason"] == "provider_panel_not_calibrated"


def test_tu_30m_1h_gate_uses_all_votes_including_neutral_for_62_percent() -> None:
    def calibrated(buy: int, sell: int, neutral: int = 0) -> dict[str, object]:
        return {
            "status_calibrated": True,
            "entry_eligible": True,
            "combined_vote_counts": {
                "buy": buy, "sell": sell, "neutral": neutral, "unverified": 0,
                "insufficient_data": 0, "total": buy + sell + neutral,
            },
        }

    # 16/25 passes the strict 62% gate across 12 MAs + 13 indicators.
    passed = evaluate_tu_timeframe_agreement(
        calibrated(16, 5, 4), calibrated(17, 4, 4)
    )
    assert passed["eligible"] is True
    assert passed["timeframes"]["30m"]["strict_share"] == pytest.approx(16 / 25)
    assert passed["timeframes"]["30m"]["directional_share"] == pytest.approx(16 / 21)

    # 15/25 is below 62%, although the directional-only share is 15/21.
    blocked = evaluate_tu_timeframe_agreement(
        calibrated(15, 6, 4), calibrated(16, 5, 4)
    )
    assert blocked["eligible"] is False
    assert blocked["timeframes"]["30m"]["strict_share"] == pytest.approx(15 / 25)
    assert blocked["timeframes"]["30m"]["directional_share"] == pytest.approx(15 / 21)
    assert blocked["timeframes"]["30m"]["blocking_reason"] == "strict_vote_share_below_threshold"

    conflict = evaluate_tu_timeframe_agreement(
        calibrated(16, 5, 4), calibrated(5, 16, 4)
    )
    assert conflict["eligible"] is False
    assert conflict["blocking_reason"] == "timeframe_directions_do_not_agree"

    incomplete = calibrated(9, 2, 2)
    incomplete["combined_vote_counts"]["total"] = 13
    rejected = evaluate_tu_timeframe_agreement(incomplete, calibrated(16, 5, 4))
    assert rejected["eligible"] is False
    assert rejected["timeframes"]["30m"]["blocking_reason"] == "incomplete_25_vote_inventory"


def test_analysis_exposes_provider_comparable_panel_separately_from_raw_rows() -> None:
    report = analyse(make_candles(), symbol="BTC-USDT", timeframe="1h")
    assert len(report["indicators"]) == 27
    assert len(report["tu_panel"]["technical_indicators"]) == 13
    assert report["tu_panel"]["entry_eligible"] is False


def test_volume_is_optional_in_candle_input() -> None:
    rows = make_candles()
    for row in rows:
        row.pop("volume")
    results = calculate_indicators(rows)
    assert len(results) == 27


@pytest.mark.parametrize(
    ("indicator", "first_valid_candles"),
    [
        ("SMA5", 5), ("EMA5", 5),
        ("SMA10", 10), ("EMA10", 10),
        ("SMA20", 20), ("EMA20", 20),
        ("SMA50", 50), ("EMA50", 50),
        ("SMA100", 100), ("EMA100", 100),
        ("SMA200", 200), ("EMA200", 200),
        ("RSI", 15),
        ("MACD", 34),
        ("StochRSI", 30),
        ("CCI", 20),
        ("Williams%R", 14),
        ("Momentum", 21),
        ("UltimateOscillator", 28),
        ("AwesomeOscillator", 34),
        ("PPO", 34),
        ("HMA5", 6),
        ("HMA9", 11),
        ("ADX", 27),
        ("BullPower", 13),
        ("BearPower", 13),
        ("Ichimoku", 78),
    ],
)
def test_indicator_warmup_boundaries_are_exact(
    indicator: str, first_valid_candles: int
) -> None:
    before = {
        item.name: item
        for item in calculate_indicators(make_candles(first_valid_candles - 1))
    }[indicator]
    at_boundary = {
        item.name: item
        for item in calculate_indicators(make_candles(first_valid_candles))
    }[indicator]

    assert before.status == "InsufficientData"
    assert at_boundary.status != "InsufficientData"
    assert at_boundary.value is not None


def test_multiline_status_waits_for_all_required_components() -> None:
    at_26 = {item.name: item for item in calculate_indicators(make_candles(26))}
    for name in ("MACD", "PPO"):
        assert at_26[name].value is not None
        assert at_26[name].status == "InsufficientData"
        assert at_26[name].components["signal"] is None

    assert at_26["Ichimoku"].value is not None
    assert at_26["Ichimoku"].status == "InsufficientData"
    assert at_26["Ichimoku"].components["kijun"] is not None
    assert at_26["Ichimoku"].components["senkou_a_visible"] is None

    at__14 = {item.name: item for item in calculate_indicators(make_candles(14))}
    assert at_14["ADX"].value is None
    assert at_14["ADX"].status == "InsufficientData"
    assert at_14["ADX"].components["plus_di"] is not None
    assert at_14["ADX"].components["minus_di"] is not None


def test_short_history_marks_only_unavailable_indicators() -> None:
    results = calculate_indicators(make_candles(199))
    by_name = {item.name: item for item in results}
    assert len(results) == 27
    assert by_name["SMA200"].status == "InsufficientData"
    assert by_name["EMA200"].status == "InsufficientData"
    assert by_name["RSI"].value is not None

    report = analyse(make_candles(250), symbol="BTC-USDT", timeframe="1w")
    assert report["manifest"]["ema200_full_warmup_complete"] is False
    assert report["manifest"]["ema200_full_warmup_bars"] == 1000
    assert next(item for item in report["indicators"] if item["name"] == "EMA200")["value"] is not None


def test_forming_candle_cannot_change_snapshot() -> None:
    rows = make_candles()
    decision = rows[-2]["close_time"]
    baseline = calculate_indicators(rows, decision_time=decision)
    changed = [dict(row) for row in rows]
    changed[-1]["close"] *= 5
    changed[-1]["high"] *= 5
    assert calculate_indicators(changed, decision_time=decision) == baseline

def test_future_suffix_cannot_change_historical_snapshot() -> None:
    rows = make_candles()
    decision_index = len(rows) - 25
    decision = rows[decision_index]["close_time"]
    historical_prefix = rows[: decision_index + 1]

    expected = calculate_indicators(historical_prefix, decision_time=decision)
    changed_future = [dict(row) for row in rows]
    for row in changed_future[decision_index + 1 :]:
        for field in ("open", "high", "low", "close"):
            row[field] *= 3.0

    actual = calculate_indicators(changed_future, decision_time=decision)
    assert actual == expected



@pytest.mark.parametrize("offset_hours", [0, -1])
def test_normaliser_rejects_close_time_not_after_open_time(offset_hours: int) -> None:
    rows = make_candles()
    opened = datetime.fromisoformat(str(rows[-1]["timestamp"]))
    rows[-1]["close_time"] = (opened + timedelta(hours=offset_hours)).isoformat()
    with pytest.raises(ValueError, match="invalid_candle_close_time"):
        calculate_indicators(rows)


def test_decision_time_requires_close_time_metadata() -> None:
    rows = make_candles()
    for row in rows:
        row.pop("close_time")
    with pytest.raises(ValueError, match="close_time_required_for_closed_candle_guard"):
        calculate_indicators(rows, decision_time="2026-01-20T00:00:00Z")



def test_manifest_hash_includes_candle_timestamps() -> None:
    rows = make_candles()
    baseline = analyse(rows, symbol="BTC-USDT", timeframe="1h")["manifest"]["sha256"]
    shifted = [dict(row) for row in rows]
    for row in shifted:
        row["timestamp"] = (
            datetime.fromisoformat(str(row["timestamp"])) + timedelta(hours=1)
        ).isoformat()
        row["close_time"] = (
            datetime.fromisoformat(str(row["close_time"])) + timedelta(hours=1)
        ).isoformat()
    shifted_hash = analyse(
        shifted, symbol="BTC-USDT", timeframe="1h"
    )["manifest"]["sha256"]
    assert shifted_hash != baseline


def test_normaliser_rejects_duplicate_timestamps_instead_of_silently_dropping() -> None:
    rows = make_candles()
    rows[1]["timestamp"] = rows[0]["timestamp"]
    with pytest.raises(ValueError, match="duplicate_candle_timestamp"):
        calculate_indicators(rows)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("high", float("inf"), "non_finite_ohlc"),
        ("close", float("nan"), "missing_ohlcv_field:close"),
        ("volume", -1.0, "invalid_volume"),
        ("volume", "not-a-number", "invalid_volume"),
    ],
)
def test_normaliser_rejects_invalid_numeric_market_data(
    field: str, value: object, error: str
) -> None:
    rows = make_candles()
    rows[-1][field] = value
    with pytest.raises(ValueError, match=error):
        calculate_indicators(rows)

def test_analysis_manifest_matches_closed_snapshot() -> None:
    rows = make_candles()
    result = analyse(
        rows,
        symbol="BTC-USDT",
        timeframe="1h",
        decision_time=rows[-2]["close_time"],
    )
    assert result["manifest"]["closed_candle_count"] == len(rows) - 1
    assert len(result["indicators"]) == 27
    assert len(result["manifest"]["sha256"]) == 64
    assert result["manifest"]["last_closed_candle_time_utc"] == rows[-2]["close_time"]


@pytest.mark.parametrize("multiplier", [1, 1000])
def test_unix_seconds_and_milliseconds_are_normalized(multiplier: int) -> None:
    rows = make_candles()
    for row in rows:
        opened = datetime.fromisoformat(str(row["timestamp"])).timestamp()
        closed = datetime.fromisoformat(str(row["close_time"])).timestamp()
        row["timestamp"] = int(opened * multiplier)
        row["close_time"] = int(closed * multiplier)
    decision = rows[-2]["close_time"]
    result = calculate_indicators(rows, decision_time=decision)
    assert len(result) == 27


def test_candle_close_time_is_rebuilt_from_timeframe_when_model_units_are_mixed() -> None:
    rows = make_candles()
    start_ms = 1_767_225_600_000
    rows = [{
        **row,
        "timestamp": start_ms + index * 3_600_000,
        "open_time": start_ms + index * 3_600_000,
        "close_time": start_ms + index * 3_600_000 + 3600,
        "timeframe": "1h",
    } for index, row in enumerate(rows)]
    # The Candle model's buggy close_time would be only +3,600 ms.
    before_close = start_ms + (len(rows) - 1) * 3_600_000 + 3_599_999
    before = analyse(rows, symbol="BTC-USDT", timeframe="1h", decision_time=before_close)
    assert before["manifest"]["closed_candle_count"] == len(rows) - 1
    after_close = start_ms + (len(rows) - 1) * 3_600_000 + 3_600_000
    after = analyse(rows, symbol="BTC-USDT", timeframe="1h", decision_time=after_close)
    assert after["manifest"]["closed_candle_count"] == len(rows)


def test_flat_market_has_deterministic_directional_statuses() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [{
        "timestamp": (start + timedelta(hours=index)).isoformat(),
        "close_time": (start + timedelta(hours=index + 1)).isoformat(),
        "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 1.0,
    } for index in range(1100)]
    by_name = {item.name: item for item in calculate_indicators(rows)}
    assert by_name["RSI"].value is None
    assert by_name["RSI"].status == "Neutral"
    assert by_name["StochRSI"].value is None
    assert by_name["StochRSI"].status == "Neutral"
    assert by_name["CCI"].value is None
    assert by_name["CCI"].status == "Neutral"
    assert by_name["Williams%R"].value is None
    assert by_name["Williams%R"].status == "Neutral"
    assert by_name["UltimateOscillator"].value is None
    assert by_name["UltimateOscillator"].status == "Neutral"
    assert by_name["ADX"].value is None
    assert by_name["ADX"].status == "Neutral"
    assert all(item.formula for item in by_name.values())


def test_analysis_derives_close_time_for_bingx_archive_rows() -> None:
    rows = make_candles()
    start_ms = 1_767_225_600_000
    archive_rows = [{
        "open_time": start_ms + index * 3_600_000,
        "open": row["open"], "high": row["high"], "low": row["low"],
        "close": row["close"], "volume": row["volume"],
    } for index, row in enumerate(rows)]
    decision = start_ms + len(rows) * 3_600_000
    result = analyse(
        archive_rows, symbol="BTC-USDT", timeframe="1h", decision_time=decision
    )
    assert result["manifest"]["closed_candle_count"] == len(rows)
    assert result["manifest"]["last_closed_candle_time_utc"] == "2026-02-15T20:00:00+00:00"


def test_stochrsi_reports_smoothed_k_and_keeps_d_as_auxiliary_formula() -> None:
    rows = make_candles()
    close = pd.Series([float(row["close"]) for row in rows])
    rsi = _rsi(close)
    rolling_min = rsi.rolling(14).min()
    rolling_max = rsi.rolling(14).max()
    span = rolling_max - rolling_min
    raw_k = ((rsi - rolling_min) / span.replace(0, float("nan")) * 100).mask(span == 0, 50.0)
    expected_k = raw_k.rolling(3).mean()
    expected_d = expected_k.rolling(3).mean()

    result = next(item for item in calculate_indicators(rows) if item.name == "StochRSI")
    assert result.value == pytest.approx(float(expected_k.iloc[-1]))
    assert result.params == {"period": 14, "k": 3, "d": 3}
    assert "displayed %K=SMA(raw %K,3)" in result.formula
    assert abs(float(expected_d.iloc[-1]) - float(expected_k.iloc[-1])) > 1e-6


def test_tu_directional_boundaries_match_grok_transfer() -> None:
    assert _buy_else_sell(0.0) == "Sell"
    assert _buy_else_sell(0.0001) == "Buy"

    # Provider rules use strict greater-than for MA/MACD/PPO/AO/Momentum.
    assert _buy_else_sell(-0.0) == "Sell"
    assert _zone_direction(50.0, 20, 80, midpoint=50, midpoint_inclusive=True) == "Buy"
    assert _zone_direction(
        50.0, 20, 80, midpoint=50, midpoint_inclusive=False, midpoint_neutral=True
    ) == "Neutral"


@pytest.mark.parametrize(
    ("value", "low", "high", "midpoint", "inclusive", "expected"),
    [
        (30, 30, 70, 50, True, "Oversold"),
        (70, 30, 70, 50, True, "Overbought"),
        (55, 30, 70, 50, True, "Buy"),
        (45, 30, 70, 50, True, "Sell"),
        (1, -100, 100, 0, False, "Buy"),
        (0, -100, 100, 0, False, "Sell"),
        (-49, -80, -20, -50, False, "Buy"),
        (-51, -80, -20, -50, False, "Sell"),
    ],
)
def test_tu_oscillator_statuses_use_extreme_zones_and_middle_direction(
    value: float, low: float, high: float, midpoint: float, inclusive: bool, expected: str
) -> None:
    assert _zone_direction(
        value, low, high, midpoint=midpoint, midpoint_inclusive=inclusive
    ) == expected


def test_rsi_matches_grok_ewm_smoothing_without_sma_seed() -> None:
    close = pd.Series([100.0 + ((index % 7) - 3) * 0.7 + index * 0.03 for index in range(80)])
    delta = close.diff()
    avg_gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    avg_loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    expected = 100 - 100 / (1 + avg_gain / avg_loss.replace(0, float("nan")))
    assert _rsi(close).iloc[-1] == pytest.approx(expected.iloc[-1])


def test_adx_matches_grok_ewm_and_keeps_zero_direction_undefined() -> None:
    high = pd.Series([101.0] * 60)
    low = pd.Series([99.0] * 60)
    close = pd.Series([100.0] * 60)
    adx, plus_di, minus_di = _adx(high, low, close)
    # The transfer uses EWM(alpha=1/14, adjust=False), with the first
    # directional-movement observation represented as zero.
    assert adx.isna().all()
    assert pd.isna(plus_di.iloc[:13]).all()
    assert pd.isna(minus_di.iloc[:13]).all()
    assert plus_di.iloc[13] == pytest.approx(0.0)
    assert minus_di.iloc[13] == pytest.approx(0.0)



def _write_archive(path: Path, *, count: int = 1100, gap_at: int | None = None) -> None:
    start_ms = 1_767_225_600_000
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=("open_time", "open", "high", "low", "close", "volume")
        )
        writer.writeheader()
        price = 100.0
        for index in range(count):
            if index == gap_at:
                continue
            price *= 1.0002
            opened = start_ms + index * 3_600_000
            writer.writerow({
                "open_time": opened,
                "open": price * 0.999,
                "high": price * 1.002,
                "low": price * 0.998,
                "close": price,
                "volume": 100 + index,
            })


def test_archive_loader_reconstructs_close_time_and_reports_gaps(tmp_path: Path) -> None:
    path = tmp_path / "BTCUSDT_1h.csv"
    _write_archive(path, count=1100, gap_at=500)
    rows, coverage = load_archive_csv(path, "1h")
    assert len(rows) == 1099
    assert rows[0]["close_time"] - rows[0]["timestamp"] == 3_600_000
    assert coverage["gap_count"] == 1
    assert coverage["gap_samples"][0]["missing_bars"] == 1


def test_archive_replay_fails_closed_on_gaps_and_emits_all_27_rows(tmp_path: Path) -> None:
    path = tmp_path / "BTCUSDT_1h.csv"
    _write_archive(path, count=1100, gap_at=500)
    with pytest.raises(ValueError, match="archive_has_gaps"):
        replay_archives(tmp_path, symbols=("BTC-USDT",), timeframes=("1h",))

    path.unlink()
    _write_archive(path, count=1100)
    report = replay_archives(tmp_path, symbols=("BTC-USDT",), timeframes=("1h",))
    result = report["results"]["BTC-USDT:1h"]
    assert report["result_count"] == 1
    assert len(result["indicators"]) == 27
    assert result["manifest"]["closed_candle_count"] == 1100
    assert len(result["manifest"]["sha256"]) == 64


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("high", "1", "invalid_high"),
        ("low", "999999", "invalid_low"),
        ("close", "nan", "invalid_price"),
        ("volume", "-1", "invalid_volume"),
        ("open_time", "1767225600001", "misaligned_open_time"),
    ],
)
def test_archive_loader_rejects_invalid_market_data(
    tmp_path: Path, field: str, value: str, error: str
) -> None:
    path = tmp_path / "BTCUSDT_1h.csv"
    _write_archive(path, count=1000)
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
        fieldnames = list(rows[0])
    rows[0][field] = value
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match=error):
        load_archive_csv(path, "1h")


def test_archive_loader_rejects_duplicate_open_times(tmp_path: Path) -> None:
    path = tmp_path / "BTCUSDT_1h.csv"
    _write_archive(path, count=1000)
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
        fieldnames = list(rows[0])
    rows[1]["open_time"] = rows[0]["open_time"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match="duplicate_open_time"):
        load_archive_csv(path, "1h")


def test_default_archive_covers_tu_timeframes_and_weekly_context() -> None:
    assert DEFAULT_TIMEFRAMES == ("5m", "15m", "30m", "1h", "4h", "1d", "1w")
    assert all(timeframe in TIMEFRAME_MS for timeframe in DEFAULT_TIMEFRAMES)

def test_weekly_archive_uses_monday_utc_alignment(tmp_path: Path) -> None:
    path = tmp_path / "BTCUSDT_1w.csv"
    start = datetime(2026, 11, 16, tzinfo=timezone.utc)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=("open_time", "open", "high", "low", "close", "volume")
        )
        writer.writeheader()
        for index in range(3):
            opened = int((start + timedelta(weeks=index)).timestamp() * 1000)
            writer.writerow({
                "open_time": opened,
                "open": 100 + index,
                "high": 103 + index,
                "low": 99 + index,
                "close": 102 + index,
                "volume": 10,
            })
    rows, coverage = load_archive_csv(path, "1w")
    assert len(rows) == 3
    assert coverage["gap_count"] == 0
    assert rows[0]["close_time"] - rows[0]["timestamp"] == REPLAY_TIMEFRAME_MS["1w"]


def test_replay_defaults_match_available_archive_pipeline() -> None:
    assert REPLAY_DEFAULT_TIMEFRAMES == ("5m", "15m", "30m", "1h", "4h", "1d")
    assert "1w" not in REPLAY_DEFAULT_TIMEFRAMES
    assert all(timeframe in REPLAY_TIMEFRAME_MS for timeframe in REPLAY_DEFAULT_TIMEFRAMES)

def test_replay_cli_writes_parseable_json_with_newline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = tmp_path / "archive"
    archive.mkdir()
    _write_archive(archive / "BTCUSDT_1h.csv", count=1100)
    output = tmp_path / "replay.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "replay_tu_indicator_archive.py",
            "--archive-dir",
            str(archive),
            "--output",
            str(output),
            "--symbols",
            "BTC-USDT",
            "--timeframes",
            "1h",
        ],
    )

    assert replay_main() == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["result_count"] == 1
    assert output.read_text(encoding="utf-8").endswith("\n")

def test_all_indicator_values_match_grok_transfer_reference_fixture() -> None:
    # Golden values generated by the user-supplied indicators_tu.py handoff.
    # This verifies implementation parity with that transfer, not official TU internals.
    expected = {
        "SMA5": (155.25963716016133, "Buy"),
        "EMA5": (155.21548967069802, "Buy"),
        "SMA10": (155.08920679145606, "Buy"),
        "EMA10": (155.09084841380053, "Buy"),
        "SMA20": (154.81387577211154, "Buy"),
        "EMA20": (154.798628094399, "Buy"),
        "SMA50": (153.8888365651657, "Buy"),
        "EMA50": (153.88946573562535, "Buy"),
        "SMA100": (152.36556361274364, "Buy"),
        "EMA100": (152.38505695169704, "Buy"),
        "SMA200": (149.38207740869362, "Buy"),
        "EMA200": (149.45840741750348, "Buy"),
        "RSI": (74.76360187266944, "Overbought"),
        "MACD": (0.4167281444372293, "Sell"),
        "StochRSI": (21.011415975858856, "Sell"),
        "CCI": (110.04129548923468, "Overbought"),
        "Williams%R": (-22.527745382100857, "Buy"),
        "Momentum": (100.74211849808519, "Buy"),
        "UltimateOscillator": (59.983993597439344, "Buy"),
        "AwesomeOscillator": (0.87707322060416, "Buy"),
        "PPO": (0.2695215258502146, "Sell"),
        "HMA5": (155.2209438941628, "Buy"),
        "HMA9": (155.29467102316838, "Buy"),
        "ADX": (53.20567214700781, "Buy"),
        "BullPower": (0.6141508347284343, "Buy"),
        "BearPower": (-0.16208473073555751, "Sell"),
        "Ichimoku": (154.52355682094918, "Buy"),
    }
    results = {item.name: item for item in calculate_indicators(make_candles())}

    assert set(results) == set(expected)
    for name, (value, status) in expected.items():
        assert results[name].value == pytest.approx(value, rel=1e-10, abs=1e-10), name
        assert results[name].status == status, name

def _numeric_millisecond_candles() -> list[dict[str, object]]:
    rows = make_candles()
    for row in rows:
        opened = datetime.fromisoformat(str(row["timestamp"]))
        closed = datetime.fromisoformat(str(row["close_time"]))
        row["timestamp"] = int(opened.timestamp() * 1000)
        row["close_time"] = int(closed.timestamp() * 1000)
    return rows


def test_timeframe_normalisation_does_not_hide_invalid_supplied_close_time() -> None:
    rows = _numeric_millisecond_candles()
    rows[-1]["close_time"] = rows[-1]["timestamp"]
    with pytest.raises(ValueError, match="invalid_candle_close_time"):
        analyse(rows, symbol="BTC-USDT", timeframe="1h")


def test_timeframe_normalisation_preserves_non_legacy_supplied_close_time() -> None:
    rows = _numeric_millisecond_candles()
    supplied_close = int(rows[-1]["timestamp"]) + 2 * 3_600_000
    rows[-1]["close_time"] = supplied_close
    result = analyse(
        rows,
        symbol="BTC-USDT",
        timeframe="1h",
        decision_time=supplied_close,
    )
    assert result["manifest"]["last_closed_candle_time_utc"] == (
        datetime.fromtimestamp(supplied_close / 1000, tz=timezone.utc).isoformat()
    )



def test_zero_denominator_indicators_remain_undefined_in_flat_market() -> None:
    rows = make_candles()
    for row in rows:
        row["open"] = 100.0
        row["high"] = 100.0
        row["low"] = 100.0
        row["close"] = 100.0

    results = {item.name: item for item in calculate_indicators(rows)}
    # These indicators have no mathematically defined value when their
    # denominator is zero. Keep the numeric result unavailable rather than
    # fabricating 0/50/100 and accidentally creating a directional signal.
    for name in ("RSI", "StochRSI", "CCI", "Williams%R", "UltimateOscillator", "ADX"):
        assert results[name].value is None, name
        assert results[name].status == "Neutral", name

    assert results["ADX"].components == {"plus_di": None, "minus_di": None}



def test_tu_snapshot_comparison_separates_numeric_and_status_parity() -> None:
    analysis = analyse(make_candles(), symbol="BTC-USDT", timeframe="5m")
    panel = analysis["tu_panel"]
    expected_ma = panel["moving_averages"][0]
    expected_indicator = next(
        row
        for row in panel["technical_indicators"]
        if row["status"] not in ("Unverified", "InsufficientData")
    )
    report = compare_tu_panel_snapshot(
        analysis,
        {
            "source": "Traders Union public panel",
            "observed_time_utc": "2026-12-05T08:13:00Z",
            "moving_averages": [
                {
                    "name": expected_ma["name"],
                    "value": expected_ma["value"] + 1.25,
                    "status": expected_ma["status"],
                }
            ],
            "technical_indicators": [
                {
                    "name": expected_indicator["name"],
                    "value": expected_indicator["value"],
                    "status": (
                        "Sell" if expected_indicator["status"] == "Buy" else "Buy"
                    ),
                },
                {"name": "UnknownIndicator", "value": 1.0, "status": "Buy"},
            ],
        },
    )

    totals = report["totals"]
    assert totals["matched_rows"] == 2
    assert totals["expected_rows"] == 25
    assert totals["observed_rows"] == 3
    assert totals["missing_rows"] == 23
    assert totals["unknown_rows"] == 1
    assert totals["row_coverage_rate"] == pytest.approx(2 / 25)
    assert totals["numeric_comparable"] == 2
    assert totals["status_comparable"] == 2
    assert totals["status_matches"] == 1
    assert totals["status_match_rate"] == pytest.approx(0.5)
    assert report["groups"]["moving_averages"]["mean_absolute_error"] == pytest.approx(1.25)
    assert report["groups"]["technical_indicators"]["rows"][1]["reason"] == "unknown_row"
    assert report["groups"]["technical_indicators"]["missing_rows"] == 12
    assert report["calibration_changed"] is False
    assert report["entry_eligible"] is False


def test_tu_snapshot_comparison_ignores_unverified_status_and_rejects_duplicates() -> None:
    analysis = analyse(make_candles(), symbol="BTC-USDT", timeframe="5m")
    observed = {
        "moving_averages": [],
        "technical_indicators": [
            {
                "name": "BullBearPower",
                "value": -41.09,
                "status": "Oversold",
            }
        ],
    }
    report = compare_tu_panel_snapshot(analysis, observed)
    assert report["totals"]["status_comparable"] == 0
    assert report["totals"]["status_match_rate"] is None

    observed["technical_indicators"].append(dict(observed["technical_indicators"][0]))
    with pytest.raises(ValueError, match="duplicate_observed_row_name"):
        compare_tu_panel_snapshot(analysis, observed)



def test_tu_snapshot_batch_aggregates_by_indicator_without_calibrating() -> None:
    pairs = []
    for symbol, timeframe in (("BTC-USDT", "30m"), ("ETH-USDT", "1h")):
        analysis = analyse(make_candles(), symbol=symbol, timeframe=timeframe)
        observed = {
            "source": "Traders Union public panel",
            "observed_time_utc": "2026-12-05T17:49:00Z",
            "moving_averages": [
                {key: row[key] for key in ("name", "value", "status")}
                for row in analysis["tu_panel"]["moving_averages"]
            ],
            "technical_indicators": [
                {key: row[key] for key in ("name", "value", "status")}
                for row in analysis["tu_panel"]["technical_indicators"]
            ],
        }
        observed.update({
            "symbol": symbol.replace("-USDT", "/USD"),
            "timeframe": timeframe,
            "last_closed_candle_time_utc": analysis["manifest"]["last_closed_candle_time_utc"],
            "alignment_verified": True,
        })
        pairs.append({"analysis": analysis, "observed_panel": observed})

    report = aggregate_tu_panel_snapshots(pairs)
    ma5 = report["indicators"]["moving_averages"]["SMA5"]
    assert report["pair_count"] == 2
    assert report["included_pair_count"] == 2
    assert report["excluded_unaligned_pair_count"] == 0
    assert report["symbols"] == {"BTC-USDT": 1, "ETH-USDT": 1}
    assert report["timeframes"] == {"30m": 1, "1h": 1}
    assert ma5["samples"] == 2
    assert ma5["numeric_samples"] == 2
    assert ma5["mean_absolute_error"] == pytest.approx(0.0)
    assert ma5["status_samples"] == 2
    assert ma5["status_match_rate"] == pytest.approx(1.0)
    assert ma5["symbols"] == {"BTC-USDT": 1, "ETH-USDT": 1}
    assert set(ma5["by_symbol_timeframe"]) == {"BTC-USDT|30m", "ETH-USDT|1h"}
    assert ma5["by_symbol_timeframe"]["BTC-USDT|30m"]["mean_absolute_error"] == pytest.approx(0.0)
    assert ma5["by_symbol_timeframe"]["ETH-USDT|1h"]["status_match_rate"] == pytest.approx(1.0)
    assert report["calibration_changed"] is False
    assert report["entry_eligible"] is False


def test_tu_snapshot_batch_rejects_empty_or_incomplete_pairs() -> None:
    with pytest.raises(ValueError, match="empty_snapshot_batch"):
        aggregate_tu_panel_snapshots([])
    with pytest.raises(ValueError, match="invalid_snapshot_pair:0"):
        aggregate_tu_panel_snapshots([{"analysis": {}}])



def test_tu_snapshot_batch_excludes_unaligned_pairs_from_metrics() -> None:
    analysis = analyse(make_candles(), symbol="BTC-USDT", timeframe="1h")
    observed = {
        "source": "Traders Union public panel",
        "observed_time_utc": "2026-12-05T17:49:00Z",
        "moving_averages": [
            {key: row[key] for key in ("name", "value", "status")}
            for row in analysis["tu_panel"]["moving_averages"]
        ],
        "technical_indicators": [
            {key: row[key] for key in ("name", "value", "status")}
            for row in analysis["tu_panel"]["technical_indicators"]
        ],
        "alignment_verified": False,
    }
    report = aggregate_tu_panel_snapshots([
        {"analysis": analysis, "observed_panel": observed}
    ])
    assert report["pair_count"] == 1
    assert report["included_pair_count"] == 0
    assert report["excluded_unaligned_pair_count"] == 1
    assert report["indicators"]["moving_averages"] == {}
    assert report["comparisons"][0]["alignment_verified"] is False


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("symbol", None, "alignment_metadata_missing"),
        ("timeframe", "30m", "alignment_metadata_mismatch"),
        ("last_closed_candle_time_utc", "2026-12-05T00:00:00Z", "alignment_metadata_mismatch"),
    ],
)
def test_tu_snapshot_batch_refuses_unproven_or_mismatched_alignment(
    field: str, value: str | None, error: str
) -> None:
    analysis = analyse(make_candles(), symbol="BTC-USDT", timeframe="1h")
    observed = {
        "source": "Traders Union public panel",
        "symbol": "BTC/USD",
        "timeframe": "1h",
        "last_closed_candle_time_utc": analysis["manifest"]["last_closed_candle_time_utc"],
        "moving_averages": [],
        "technical_indicators": [],
        "alignment_verified": True,
    }
    if value is None:
        observed.pop(field)
    else:
        observed[field] = value
    with pytest.raises(ValueError, match=error):
        aggregate_tu_panel_snapshots([
            {"analysis": analysis, "observed_panel": observed}
        ])


def test_tu_snapshot_batch_rejects_timezone_naive_last_closed_candle_time() -> None:
    analysis = analyse(make_candles(), symbol="BTC-USDT", timeframe="1h")
    observed = {
        "source": "Traders Union public panel",
        "symbol": "BTC/USD",
        "timeframe": "1h",
        "last_closed_candle_time_utc": analysis["manifest"]["last_closed_candle_time_utc"].replace("+00:00", ""),
        "moving_averages": [],
        "technical_indicators": [],
        "alignment_verified": True,
    }
    with pytest.raises(ValueError, match="alignment_metadata_missing:0:last_closed_candle_time_utc"):
        aggregate_tu_panel_snapshots([
            {"analysis": analysis, "observed_panel": observed}
        ])


def test_tu_snapshot_batch_accepts_equivalent_asset_quote_formats_only_with_exact_bar_time() -> None:
    analysis = analyse(make_candles(), symbol="BTC-USDT", timeframe="1h")
    observed = {
        "source": "Traders Union public panel",
        "symbol": "BTC/USD",
        "timeframe": "1h",
        "last_closed_candle_time_utc": analysis["manifest"]["last_closed_candle_time_utc"].replace("+00:00", "Z"),
        "moving_averages": [],
        "technical_indicators": [],
        "alignment_verified": True,
    }
    report = aggregate_tu_panel_snapshots([
        {"analysis": analysis, "observed_panel": observed}
    ])
    assert report["included_pair_count"] == 1
    assert report["comparisons"][0]["alignment_validation"]["verified"] is True


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (list(range(1, 41)), 100.0),
        (list(range(40, 0, -1)), 0.0),
    ],
)
def test_rsi_handles_one_sided_price_moves(values: list[int], expected: float) -> None:
    result = _rsi(pd.Series(values, dtype=float), period=14)
    assert result.iloc[-1] == pytest.approx(expected)


def test_rsi_keeps_flat_market_undefined() -> None:
    result = _rsi(pd.Series([100.0] * 40), period=14)
    assert pd.isna(result.iloc[-1])


@pytest.mark.parametrize(
    ("direction", "expected_status"),
    [(1, "Buy"), (-1, "Sell"), (0, "Neutral")],
)
def test_rsi_provider_projection_handles_monotonic_and_flat_prices(
    direction: int, expected_status: str
) -> None:
    rows = make_candles(count=80)
    price = 100.0
    for row in rows:
        if direction:
            price *= 1 + direction * 0.001
        row["open"] = price
        row["high"] = price * 1.001
        row["low"] = price * 0.999
        row["close"] = price

    panel = build_tu_panel(calculate_indicators(rows))
    rsi_row = next(
        item for item in panel["technical_indicators"] if item["name"] == "RSI"
    )
    assert rsi_row["status"] == expected_status
    if direction == 0:
        uo_row = next(
            item
            for item in panel["technical_indicators"]
            if item["name"] == "UltimateOscillator"
        )
        # The fixture has a flat close series but retains intrabar range,
        # so UO is mathematically defined at 50 and must remain Neutral.
        assert uo_row["value"] == pytest.approx(50.0)
        assert uo_row["status"] == "Neutral"
    assert rsi_row["entry_eligible"] is False
    assert panel["status_calibrated"] is False
    assert panel["entry_eligible"] is False


def test_replay_default_timeframes_match_available_archive_pipeline() -> None:
    assert REPLAY_DEFAULT_TIMEFRAMES == ("5m", "15m", "30m", "1h", "4h", "1d")
    assert "1w" not in REPLAY_DEFAULT_TIMEFRAMES
