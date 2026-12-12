from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from astra_bot.research.tu_calibration_stand import (
    ALIGNMENT_ANCHORED,
    ALIGNMENT_UNCONFIRMED_NOW,
    ALIGNMENT_UNCONFIRMED_OBSERVED_TIME,
    build_observed_panel,
    load_manual_snapshot,
    load_manual_snapshot_csv,
    load_manual_snapshot_json,
    normalise_observed_status,
    resolve_alignment,
    run_calibration,
)
from astra_bot.research.tu_indicator_reconstruction import analyse

MA_NAMES = [f"{prefix}{period}" for period in (5, 10, 20, 50, 100, 200) for prefix in ("SMA", "EMA")]
TECH_NAMES = [
    "PPO", "UltimateOscillator", "StochRSI", "MACD", "CCI", "Ichimoku",
    "HMA", "RSI", "Williams%R", "ADX", "AwesomeOscillator", "Momentum",
    "BullBearPower",
]


def make_candles(count: int = 300, *, step_minutes: int = 30) -> list[dict[str, object]]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows: list[dict[str, object]] = []
    price = 100.0
    step = timedelta(minutes=step_minutes)
    for index in range(count):
        price *= 1 + (0.002 if index % 5 < 3 else -0.001)
        opened = price * 0.999
        rows.append({
            "timestamp": (start + index * step).isoformat(),
            "close_time": (start + (index + 1) * step).isoformat(),
            "open": opened,
            "high": price * 1.001,
            "low": opened * 0.999,
            "close": price,
            "volume": 10.0 + index,
        })
    return rows


def observed_panel(**meta_overrides) -> dict[str, object]:
    meta = {
        "symbol": "BTC-USDT",
        "timeframe": "30m",
        "observed_time_utc": "2026-01-01T03:00:00+00:00",
        "last_closed_candle_time_utc": None,
        "source": "tu_web_manual",
        "price": None,
        "manual_entry": True,
    }
    meta.update(meta_overrides)
    ma_rows = [{"name": name, "value": None, "status": "Buy"} for name in MA_NAMES]
    tech_rows = [{"name": name, "value": None, "status": "Neutral"} for name in TECH_NAMES]
    return build_observed_panel(meta, ma_rows, tech_rows)


def test_status_normalisation_is_strict_but_case_tolerant() -> None:
    assert normalise_observed_status("buy") == "Buy"
    assert normalise_observed_status(" SELL ") == "Sell"
    assert normalise_observed_status("Neutral") == "Neutral"
    with pytest.raises(ValueError, match="unknown_observed_status"):
        normalise_observed_status("StrongBuy")


def test_panel_builder_requires_complete_inventory() -> None:
    ma_rows = [{"name": name, "value": None, "status": "Buy"} for name in MA_NAMES]
    tech_rows = [{"name": name, "value": None, "status": "Buy"} for name in TECH_NAMES]
    tech_rows[0] = {"name": "UnknownIndicator", "value": None, "status": "Buy"}
    meta = {"symbol": "BTC-USDT", "timeframe": "30m"}
    with pytest.raises(ValueError, match="technical_indicators_unknown_row_name"):
        build_observed_panel(meta, ma_rows, tech_rows)


def test_naive_timestamps_are_discarded_not_assumed_utc() -> None:
    meta = {
        "symbol": "BTC-USDT",
        "timeframe": "30m",
        # No timezone: provenance is unknown, so it must not become an anchor.
        "observed_time_utc": "2026-01-01T03:00:00",
        "last_closed_candle_time_utc": "2026-01-01T03:00:00",
    }
    panel = observed_panel(**meta)
    assert panel["observed_time_utc"] is None
    assert panel["last_closed_candle_time_utc"] is None
    alignment = resolve_alignment(
        {"last_closed_candle_time_utc": "2026-01-01T03:00:00+00:00"}, panel
    )
    assert alignment["anchor_mode"] == ALIGNMENT_UNCONFIRMED_NOW


def test_unknown_tu_close_time_keeps_synchronization_unconfirmed() -> None:
    analysis = analyse(make_candles(), symbol="BTC-USDT", timeframe="30m")
    alignment = resolve_alignment(analysis["manifest"], observed_panel())
    assert alignment["anchor_mode"] == ALIGNMENT_UNCONFIRMED_OBSERVED_TIME
    assert alignment["verified"] is False
    assert "unconfirmed" in alignment["note"].lower() or "UNCONFIRMED" in alignment["note"]


def test_captured_tu_close_time_anchors_decision_when_it_matches() -> None:
    candles = make_candles()
    last_close = candles[-1]["close_time"]
    analysis = analyse(candles, symbol="BTC-USDT", timeframe="30m")
    panel = observed_panel(last_closed_candle_time_utc=last_close)
    alignment = resolve_alignment(analysis["manifest"], panel)
    assert alignment["anchor_mode"] == ALIGNMENT_ANCHORED
    assert alignment["verified"] is True
    assert alignment["checks"]["last_closed_candle_time_utc"]["matched"] is True


def test_captured_tu_close_time_mismatch_is_not_verified() -> None:
    analysis = analyse(make_candles(), symbol="BTC-USDT", timeframe="30m")
    panel = observed_panel(last_closed_candle_time_utc="2020-01-01T00:30:00+00:00")
    alignment = resolve_alignment(analysis["manifest"], panel)
    assert alignment["anchor_mode"] == ALIGNMENT_ANCHORED
    assert alignment["verified"] is False
    assert alignment["checks"]["last_closed_candle_time_utc"]["matched"] is False


def test_missing_both_times_falls_back_to_wall_clock_unconfirmed() -> None:
    analysis = analyse(make_candles(), symbol="BTC-USDT", timeframe="30m")
    panel = observed_panel(observed_time_utc=None)
    alignment = resolve_alignment(analysis["manifest"], panel)
    assert alignment["anchor_mode"] == ALIGNMENT_UNCONFIRMED_NOW
    assert alignment["verified"] is False


def test_calibration_report_never_claims_calibration_or_entry() -> None:
    candles = make_candles()
    analysis = analyse(candles, symbol="BTC-USDT", timeframe="30m")
    ma_rows = [{"name": name, "value": None, "status": "Buy"} for name in MA_NAMES]
    tech_rows = [{"name": name, "value": None, "status": "Neutral"} for name in TECH_NAMES]
    panel = build_observed_panel(
        {
            "symbol": "BTC-USDT",
            "timeframe": "30m",
            "observed_time_utc": candles[-1]["close_time"],
        },
        ma_rows,
        tech_rows,
    )
    report = run_calibration(analysis, panel)
    assert report["calibration_changed"] is False
    assert report["entry_eligible"] is False
    assert report["symbol_timeframe_match"] is True
    assert report["observed_manual_entry"] is True
    assert report["alignment"]["verified"] is False


def test_numeric_observation_produces_error_metrics() -> None:
    candles = make_candles()
    analysis = analyse(candles, symbol="BTC-USDT", timeframe="30m")
    by_name = {row["name"]: row for row in analysis["indicators"]}
    ma_rows = [
        {
            "name": name,
            "value": (by_name[name]["value"] or 100.0) * 1.01,
            "status": "Buy",
        }
        for name in MA_NAMES
    ]
    tech_rows = [{"name": name, "value": None, "status": "Neutral"} for name in TECH_NAMES]
    panel = build_observed_panel(
        {
            "symbol": "BTC-USDT",
            "timeframe": "30m",
            "observed_time_utc": candles[-1]["close_time"],
        },
        ma_rows,
        tech_rows,
    )
    report = run_calibration(analysis, panel)
    ma_group = report["groups"]["moving_averages"]
    assert ma_group["numeric_comparable"] == 12
    assert ma_group["mean_absolute_percent_error"] == pytest.approx(1.0, rel=0.01)


def test_csv_and_json_templates_load_and_validate(tmp_path) -> None:
    csv_path = tmp_path / "snapshot.csv"
    csv_path.write_text(
        "symbol,timeframe,observed_time_utc,last_closed_candle_time_utc,source,price,manual_entry,group,name,value,status\n"
        "BTC-USDT,30m,2026-12-11T12:05:00+00:00,,tu_web_manual,46543.8,true,moving_averages,SMA5,,Buy\n"
        "BTC-USDT,30m,2026-12-11T12:05:00+00:00,,tu_web_manual,46543.8,true,technical_indicators,RSI,,Buy\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="rows_missing"):
        load_manual_snapshot_csv(csv_path)

    json_path = tmp_path / "snapshot.json"
    json_path.write_text(
        json.dumps({
            "symbol": "BTC-USDT",
            "timeframe": "30m",
            "observed_time_utc": "2026-12-11T12:05:00+00:00",
            "moving_averages": [
                {"name": name, "value": None, "status": "Buy"} for name in MA_NAMES
            ],
            "technical_indicators": [
                {"name": name, "value": None, "status": "Buy"} for name in TECH_NAMES
            ],
        }),
        encoding="utf-8",
    )
    panel = load_manual_snapshot_json(json_path)
    assert panel["symbol"] == "BTC-USDT"
    assert panel["manual_entry"] is True
    assert len(panel["moving_averages"]) == 12
    assert len(panel["technical_indicators"]) == 13

    txt_path = tmp_path / "snapshot.txt"
    txt_path.write_text("not a snapshot", encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported_snapshot_format"):
        load_manual_snapshot(txt_path)


def test_csv_meta_inconsistency_fails_closed(tmp_path) -> None:
    rows = []
    for group, names in (("moving_averages", MA_NAMES), ("technical_indicators", TECH_NAMES)):
        for name in names:
            rows.append(
                f"BTC-USDT,30m,2026-12-11T12:05:00+00:00,,tu_web_manual,,true,{group},{name},,Buy"
            )
    lines = [
        "symbol,timeframe,observed_time_utc,last_closed_candle_time_utc,source,price,manual_entry,group,name,value,status",
        *rows,
    ]
    # corrupt one row's timeframe
    lines[1] = lines[1].replace("BTC-USDT,30m,", "BTC-USDT,1h,", 1)
    path = tmp_path / "bad.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="meta_mismatch"):
        load_manual_snapshot_csv(path)
