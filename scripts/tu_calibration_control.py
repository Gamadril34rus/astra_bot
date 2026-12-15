#!/usr/bin/env python3
"""Контрольный прогон калибровочного стенда на синтетических данных.

Research-only. Выполняет восемь предписанных контрольных сценариев и
проверку «не присваивать VERIFIED при недостаточных сравнениях» на
детерминированных синтетических свечах: без сети, без состояния торговли.
Каждый сценарий сверяется с ожидаемым поведением стенда; результат
записывается в JSON (по умолчанию research_output/tu_control/control_report.json).

Постоянная регрессионная защита тех же сценариев живёт в
tests/research/test_tu_calibration_control.py — этот скрипт только
производит артефакт для владельца.
"""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from astra_bot.research.tu_calibration_stand import (
    ALIGNMENT_ANCHORED,
    build_observed_panel,
    run_calibration,
)
from astra_bot.research.tu_indicator_reconstruction import (
    aggregate_tu_panel_snapshots,
    analyse,
    evaluate_tu_timeframe_agreement,
)

SCENARIOS = (
    "exact_match",
    "numeric_drift",
    "opposite_status",
    "neutral_status",
    "missing_value",
    "timeframe_mismatch",
    "unconfirmed_close_time",
    "repeated_snapshot",
    "no_verified_without_sufficient_comparisons",
)


def make_candles(
    count: int = 260,
    *,
    step_minutes: int = 30,
    drift: float = 0.0,
) -> list[dict[str, Any]]:
    """Детерминированный ряд: боковик (осцилляторы в середине) или тренд."""
    start = datetime(2026, 3, 1, tzinfo=UTC)
    step = timedelta(minutes=step_minutes)
    rows: list[dict[str, Any]] = []
    price = 100.0
    for index in range(count):
        wiggle = 0.002 if index % 8 < 4 else -0.002
        price *= 1 + drift + wiggle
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


def observed_from_analysis(
    analysis: dict[str, Any],
    *,
    timeframe: str | None = None,
    close_time: Any = "from_manifest",
    value_overrides: dict[str, Any] | None = None,
    status_overrides: dict[str, str] | None = None,
    drop_values: tuple[str, ...] = (),
) -> dict[str, Any]:
    panel = analysis["tu_panel"]
    manifest = analysis["manifest"]
    meta = {
        "symbol": analysis["symbol"],
        "timeframe": timeframe or analysis["timeframe"],
        "observed_time_utc": manifest["last_closed_candle_time_utc"],
        "last_closed_candle_time_utc": (
            manifest["last_closed_candle_time_utc"]
            if close_time == "from_manifest"
            else close_time
        ),
        "source": "synthetic_control",
        "price": None,
        "manual_entry": True,
    }
    value_overrides = value_overrides or {}
    status_overrides = status_overrides or {}
    rows: dict[str, list[dict[str, Any]]] = {}
    for group in ("moving_averages", "technical_indicators"):
        entries = []
        for row in panel[group]:
            name = row["name"]
            status = status_overrides.get(name, row["status"])
            if status in ("Oversold", "Overbought"):
                status = "Unverified"
            entries.append({
                "name": name,
                "value": None if name in drop_values else value_overrides.get(name, row["value"]),
                "status": status,
            })
        rows[group] = entries
    return build_observed_panel(meta, rows["moving_averages"], rows["technical_indicators"])


def _check(label: str, condition: bool, detail: dict[str, Any]) -> dict[str, Any]:
    return {"check": label, "passed": bool(condition), **detail}


def scenario_exact_match(analysis: dict[str, Any]) -> dict[str, Any]:
    observed = observed_from_analysis(analysis)
    report = run_calibration(analysis, observed)
    totals = report["totals"]
    return {
        "scenario": "exact_match",
        "passed": (
            totals["matched_rows"] == 25
            and totals["status_match_rate"] == 1.0
            and totals["mean_absolute_error"] == 0.0
            and report["alignment"]["anchor_mode"] == ALIGNMENT_ANCHORED
            and report["alignment_verified"] is True
            and report["calibration_changed"] is False
            and report["entry_eligible"] is False
        ),
        "checks": [
            _check("rows_25_of_25", totals["matched_rows"] == 25, {"matched_rows": totals["matched_rows"]}),
            _check("status_match_rate_1.0", totals["status_match_rate"] == 1.0, {"status_comparable": totals["status_comparable"]}),
            _check("mean_absolute_error_zero", totals["mean_absolute_error"] == 0.0, {"numeric_comparable": totals["numeric_comparable"]}),
            _check("anchored_alignment_verified", report["alignment_verified"] is True, {"anchor_mode": report["alignment"]["anchor_mode"]}),
            _check("no_calibration_state_change", report["calibration_changed"] is False and report["entry_eligible"] is False, {}),
        ],
    }


def scenario_numeric_drift(analysis: dict[str, Any]) -> dict[str, Any]:
    overrides = {
        row["name"]: row["value"] * 1.02
        for row in analysis["tu_panel"]["moving_averages"]
    }
    observed = observed_from_analysis(analysis, value_overrides=overrides)
    report = run_calibration(analysis, observed)
    totals = report["totals"]
    expected_pct = 100.0 * 0.02 / 1.02  # ошибка считается от наблюдаемого значения
    ma_pct = report["groups"]["moving_averages"]["mean_absolute_percent_error"]
    return {
        "scenario": "numeric_drift",
        "passed": (
            totals["status_match_rate"] == 1.0
            and totals["mean_absolute_error"] > 0.0
            and ma_pct is not None and abs(ma_pct - expected_pct) < 1e-9
        ),
        "checks": [
            _check("statuses_unaffected", totals["status_match_rate"] == 1.0, {"status_match_rate": totals["status_match_rate"]}),
            _check("error_measured", totals["mean_absolute_error"] > 0.0, {"mean_absolute_error": totals["mean_absolute_error"]}),
            _check("percent_error_matches_2pct_vs_observed", ma_pct is not None and abs(ma_pct - expected_pct) < 1e-9, {"mean_absolute_percent_error": ma_pct, "expected": expected_pct}),
        ],
    }


def scenario_opposite_status(analysis: dict[str, Any]) -> dict[str, Any]:
    flips = {
        row["name"]: ("Sell" if row["status"] == "Buy" else "Buy")
        for row in analysis["tu_panel"]["moving_averages"][:4]
    }
    observed = observed_from_analysis(analysis, status_overrides=flips)
    report = run_calibration(analysis, observed)
    totals = report["totals"]
    return {
        "scenario": "opposite_status",
        "passed": totals["status_matches"] == 10 and totals["status_comparable"] == 14,
        "checks": [
            _check("mismatches_counted", totals["status_matches"] == 10, {"status_matches": totals["status_matches"], "status_comparable": totals["status_comparable"]}),
            _check("match_rate_reduced", abs(totals["status_match_rate"] - 10 / 14) < 1e-12, {"status_match_rate": totals["status_match_rate"]}),
        ],
    }


def scenario_neutral_status(analysis: dict[str, Any]) -> dict[str, Any]:
    observed = observed_from_analysis(
        analysis, status_overrides={"RSI": "Neutral", "SMA5": "Neutral", "EMA5": "Neutral"}
    )
    report = run_calibration(analysis, observed)
    totals = report["totals"]
    return {
        "scenario": "neutral_status",
        "passed": totals["status_matches"] == 11 and totals["status_comparable"] == 14,
        "checks": [
            _check("neutral_counts_as_mismatch", totals["status_matches"] == 11, {"status_matches": totals["status_matches"], "status_comparable": totals["status_comparable"]}),
            _check("match_rate_reduced", abs(totals["status_match_rate"] - 11 / 14) < 1e-12, {"status_match_rate": totals["status_match_rate"]}),
        ],
    }


def scenario_missing_value(analysis: dict[str, Any]) -> dict[str, Any]:
    dropped = ("SMA5", "SMA10", "SMA20", "EMA5", "EMA10", "EMA20")
    observed = observed_from_analysis(analysis, drop_values=dropped)
    report = run_calibration(analysis, observed)
    totals = report["totals"]
    return {
        "scenario": "missing_value",
        "passed": (
            totals["matched_rows"] == 25
            and totals["numeric_comparable"] == 17
            and totals["mean_absolute_error"] == 0.0
        ),
        "checks": [
            _check("rows_still_matched", totals["matched_rows"] == 25, {"matched_rows": totals["matched_rows"]}),
            _check("numeric_comparable_dropped", totals["numeric_comparable"] == 17, {"numeric_comparable": totals["numeric_comparable"]}),
            _check("remaining_numbers_exact", totals["mean_absolute_error"] == 0.0, {"mean_absolute_error": totals["mean_absolute_error"]}),
        ],
    }


def scenario_timeframe_mismatch(analysis: dict[str, Any]) -> dict[str, Any]:
    observed = observed_from_analysis(analysis, timeframe="15m")
    observed["alignment_verified"] = True
    report = run_calibration(analysis, observed)
    aggregator_error = None
    try:
        aggregate_tu_panel_snapshots([{"analysis": analysis, "observed_panel": observed}])
    except ValueError as exc:
        aggregator_error = str(exc)
    return {
        "scenario": "timeframe_mismatch",
        "passed": (
            report["symbol_timeframe_match"] is False
            and aggregator_error == "alignment_metadata_mismatch:0:timeframe"
        ),
        "checks": [
            _check("mismatch_flagged", report["symbol_timeframe_match"] is False, {"observed_timeframe": "15m", "analysis_timeframe": "30m"}),
            _check("aggregator_refuses", aggregator_error == "alignment_metadata_mismatch:0:timeframe", {"aggregator_error": aggregator_error}),
        ],
    }


def scenario_unconfirmed_close_time(analysis: dict[str, Any]) -> dict[str, Any]:
    outcomes = []
    for label, close_time in (("absent", None), ("naive_no_timezone", "2026-01-01T03:00:00")):
        observed = observed_from_analysis(analysis, close_time=close_time)
        report = run_calibration(analysis, observed)
        aggregator_error = None
        try:
            observed["alignment_verified"] = True
            aggregate_tu_panel_snapshots([{"analysis": analysis, "observed_panel": observed}])
        except ValueError as exc:
            aggregator_error = str(exc)
        outcomes.append({
            "variant": label,
            "anchor_mode": report["alignment"]["anchor_mode"],
            "alignment_verified": report["alignment_verified"],
            "status_match_rate": report["totals"]["status_match_rate"],
            "aggregator_error": aggregator_error,
        })
    passed = all(
        outcome["alignment_verified"] is False
        and outcome["status_match_rate"] == 1.0
        and outcome["aggregator_error"] is not None
        for outcome in outcomes
    )
    return {"scenario": "unconfirmed_close_time", "passed": passed, "checks": outcomes}


def scenario_repeated_snapshot(analysis: dict[str, Any]) -> dict[str, Any]:
    observed = observed_from_analysis(analysis)
    observed["alignment_verified"] = True
    pair = {"analysis": analysis, "observed_panel": observed}
    single = aggregate_tu_panel_snapshots([pair])
    repeated = aggregate_tu_panel_snapshots([pair, pair])
    ma = repeated["indicators"]["moving_averages"]["SMA5"]
    return {
        "scenario": "repeated_snapshot",
        "passed": (
            repeated["included_pair_count"] == 2
            and ma["samples"] == 2
            and repeated["calibration_changed"] is False
            and repeated["entry_eligible"] is False
        ),
        "checks": [
            _check("single_submission_baseline", single["included_pair_count"] == 1, {"included_pair_count": single["included_pair_count"]}),
            _check("no_dedupe_counted_twice", ma["samples"] == 2, {"included_pair_count": repeated["included_pair_count"], "SMA5_samples": ma["samples"]}),
            _check("nothing_granted", repeated["calibration_changed"] is False and repeated["entry_eligible"] is False, {"warning": repeated["warning"]}),
        ],
        "note": "Идентичные повторы не дедуплицируются: протокол съёмки не должен повторно отправлять один и тот же файл снимка.",
    }


def scenario_no_verified(analysis_30m: dict[str, Any], analysis_1h: dict[str, Any]) -> dict[str, Any]:
    observed = observed_from_analysis(analysis_30m)
    observed["alignment_verified"] = True
    aggregate = aggregate_tu_panel_snapshots([{"analysis": analysis_30m, "observed_panel": observed}])
    fresh = analyse(make_candles(count=260, step_minutes=30), symbol="BTC-USDT", timeframe="30m")
    gate = evaluate_tu_timeframe_agreement(fresh, analysis_1h)
    unverified_rows = [
        row["name"]
        for row in fresh["tu_panel"]["technical_indicators"]
        if row["status"] == "Unverified"
    ]
    return {
        "scenario": "no_verified_without_sufficient_comparisons",
        "passed": (
            '"VERIFIED"' not in json.dumps(aggregate)
            and aggregate["calibration_changed"] is False
            and gate["eligible"] is False
            and gate["timeframes"]["30m"]["blocking_reason"] == "provider_panel_not_calibrated"
            and len(unverified_rows) > 0
        ),
        "checks": [
            _check("no_VERIFIED_string_in_aggregate", '"VERIFIED"' not in json.dumps(aggregate), {}),
            _check("calibration_unchanged", aggregate["calibration_changed"] is False, {"included_pair_count": aggregate["included_pair_count"]}),
            _check("gate_refuses_uncalibrated_panel", gate["eligible"] is False, {"blocking_reason": gate["timeframes"]["30m"]["blocking_reason"]}),
            _check("fresh_panel_still_unverified", len(unverified_rows) > 0, {"unverified_rows": unverified_rows}),
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="research_output/tu_control/control_report.json")
    args = parser.parse_args()

    analysis_30m = analyse(make_candles(count=260, step_minutes=30), symbol="BTC-USDT", timeframe="30m")
    analysis_1h = analyse(make_candles(count=260, step_minutes=60), symbol="BTC-USDT", timeframe="1h")

    results = [
        scenario_exact_match(analysis_30m),
        scenario_numeric_drift(analysis_30m),
        scenario_opposite_status(analysis_30m),
        scenario_neutral_status(analysis_30m),
        scenario_missing_value(analysis_30m),
        scenario_timeframe_mismatch(analysis_30m),
        scenario_unconfirmed_close_time(analysis_30m),
        scenario_repeated_snapshot(analysis_30m),
        scenario_no_verified(analysis_30m, analysis_1h),
    ]
    passed = sum(1 for item in results if item["passed"])
    report = {
        "label": "tu_calibration_stand_synthetic_control",
        "research_only": True,
        "network_access": False,
        "trading_state_changed": False,
        "scenario_count": len(results),
        "passed_count": passed,
        "all_passed": passed == len(results),
        "findings": [
            "C-1: TU-проекция Ultimate Oscillator в экстремумах даёт статусы Oversold/Overbought, "
            "которых нет в словаре ручного снимка (Buy/Sell/Neutral); такие строки приходится "
            "помечать Unverified — решение за владельцем.",
            "C-2: агрегатор не дедуплицирует идентичные повторы снимка — повторная отправка "
            "одного и того же файла завышает счётчик образцов; протокол должен отправлять каждый "
            "снимок один раз.",
        ],
        "results": results,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for item in results:
        print(f"{item['scenario']}: {'PASS' if item['passed'] else 'FAIL'}")
    print(f"total: {passed}/{len(results)} passed")
    print(f"report written: {out_path}")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
