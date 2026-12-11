"""Control verification of the TU calibration stand on synthetic data.

Eight prescribed scenarios plus a refusal check: the stand must never grant
VERIFIED (or any calibration state) from a small number of correct
comparisons. Every scenario runs against deterministic synthetic candles,
no network, no trading state.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from astra_bot.research.tu_calibration_stand import (
    ALIGNMENT_ANCHORED,
    ALIGNMENT_UNCONFIRMED_OBSERVED_TIME,
    build_observed_panel,
    run_calibration,
)
from astra_bot.research.tu_indicator_reconstruction import (
    aggregate_tu_panel_snapshots,
    analyse,
    evaluate_tu_timeframe_agreement,
)


def make_candles(
    count: int = 260,
    *,
    step_minutes: int = 30,
    start: datetime | None = None,
    drift: float = 0.0,
) -> list[dict[str, Any]]:
    """Deterministic OHLCV series.

    ``drift=0`` (default) alternates four +0.2% bars with four −0.2% bars:
    a sideways tape that keeps oscillators mid-range, so every panel row
    has a recordable status. ``drift>0`` produces a steady uptrend that
    drives Ultimate Oscillator above 70.
    """
    start = start or datetime(2026, 3, 1, tzinfo=timezone.utc)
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
    observed_time: str | None = None,
    value_overrides: dict[str, Any] | None = None,
    status_overrides: dict[str, str] | None = None,
    drop_values: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build a manual snapshot payload that mirrors the ASTRA panel.

    Panel statuses outside the snapshot vocabulary (Oversold/Overbought of
    the UO projection) are recorded as ``Unverified``: the observer cannot
    confirm what TU would show there, so the row drops out of status
    comparison instead of being guessed.
    """
    panel = analysis["tu_panel"]
    manifest = analysis["manifest"]
    meta = {
        "symbol": analysis["symbol"],
        "timeframe": timeframe or analysis["timeframe"],
        "observed_time_utc": observed_time
        or manifest["last_closed_candle_time_utc"],
        "last_closed_candle_time_utc": (
            manifest["last_closed_candle_time_utc"]
            if close_time == "from_manifest"
            else close_time
        ),
        "source": "tu_web_manual",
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


@pytest.fixture(scope="module")
def analysis_30m() -> dict[str, Any]:
    return analyse(make_candles(count=260, step_minutes=30), symbol="BTC-USDT", timeframe="30m")


@pytest.fixture(scope="module")
def analysis_1h() -> dict[str, Any]:
    return analyse(make_candles(count=260, step_minutes=60), symbol="BTC-USDT", timeframe="1h")


# ── Сценарий 1: точное совпадение ──────────────────────────────────────
def test_control_exact_match_reports_zero_errors_and_anchored_alignment(
    analysis_30m: dict[str, Any],
) -> None:
    observed = observed_from_analysis(analysis_30m)
    report = run_calibration(analysis_30m, observed)

    totals = report["totals"]
    assert totals["matched_rows"] == totals["expected_rows"] == 25
    assert totals["status_comparable"] == 14
    assert totals["status_matches"] == 14
    assert totals["status_match_rate"] == 1.0
    assert totals["numeric_comparable"] == 23
    assert totals["mean_absolute_error"] == 0.0
    assert totals["mean_absolute_percent_error"] == 0.0
    assert report["alignment"]["anchor_mode"] == ALIGNMENT_ANCHORED
    assert report["alignment_verified"] is True
    assert report["symbol_timeframe_match"] is True
    # Совпадение остаётся только доказательством, никогда калибровкой:
    assert report["calibration_changed"] is False
    assert report["entry_eligible"] is False


# ── Сценарий 2: расхождение числового значения ─────────────────────────
def test_control_numeric_drift_is_measured_not_hidden(analysis_30m: dict[str, Any]) -> None:
    panel = analysis_30m["tu_panel"]
    overrides = {
        row["name"]: row["value"] * 1.02  # +2% на каждой строке MA со значением
        for row in panel["moving_averages"]
    }
    observed = observed_from_analysis(analysis_30m, value_overrides=overrides)
    report = run_calibration(analysis_30m, observed)

    totals = report["totals"]
    assert totals["status_match_rate"] == 1.0  # статусы не тронуты
    assert totals["numeric_comparable"] == 23
    assert totals["mean_absolute_error"] > 0.0
    ma_group = report["groups"]["moving_averages"]
    # Процентная ошибка считается относительно наблюдаемого (TU) значения:
    # abs(expected − observed)/abs(observed) = 0.02/1.02 = 1.9608…%.
    expected_pct = 100.0 * 0.02 / 1.02
    assert ma_group["mean_absolute_percent_error"] == pytest.approx(expected_pct, rel=1e-6)
    for row in ma_group["rows"]:
        if row["matched"] and row["absolute_error"] is not None:
            assert row["absolute_error"] > 0.0
            assert row["absolute_percent_error"] == pytest.approx(expected_pct, rel=1e-6)


# ── Сценарий 3: противоположный BUY/SELL ───────────────────────────────
def test_control_opposite_statuses_reduce_match_rate(analysis_30m: dict[str, Any]) -> None:
    panel = analysis_30m["tu_panel"]
    flips: dict[str, str] = {}
    for row in panel["moving_averages"][:4]:
        flips[row["name"]] = "Sell" if row["status"] == "Buy" else "Buy"
    observed = observed_from_analysis(analysis_30m, status_overrides=flips)
    report = run_calibration(analysis_30m, observed)

    assert len(flips) == 4
    totals = report["totals"]
    assert totals["status_comparable"] == 14
    assert totals["status_matches"] == 10
    assert totals["status_match_rate"] == pytest.approx(10 / 14)
    ma_rows = {r["name"]: r for r in report["groups"]["moving_averages"]["rows"]}
    for name, flipped in flips.items():
        assert ma_rows[name]["status_match"] is False
        assert ma_rows[name]["observed_status"] == flipped


# ── Сценарий 4: NEUTRAL вместо Buy/Sell ────────────────────────────────
def test_control_neutral_observations_count_as_mismatches(
    analysis_30m: dict[str, Any],
) -> None:
    observed = observed_from_analysis(
        analysis_30m,
        status_overrides={
            "RSI": "Neutral",
            "SMA5": "Neutral",
            "EMA5": "Neutral",
        },
    )
    report = run_calibration(analysis_30m, observed)

    totals = report["totals"]
    assert totals["status_comparable"] == 14
    assert totals["status_matches"] == 11
    assert totals["status_match_rate"] == pytest.approx(11 / 14)
    tech_rows = {r["name"]: r for r in report["groups"]["technical_indicators"]["rows"]}
    ma_rows = {r["name"]: r for r in report["groups"]["moving_averages"]["rows"]}
    assert tech_rows["RSI"]["observed_status"] == "Neutral"
    assert tech_rows["RSI"]["status_match"] is False
    assert ma_rows["SMA5"]["observed_status"] == "Neutral"
    assert ma_rows["SMA5"]["status_match"] is False


# ── Сценарий 5: отсутствующее значение ─────────────────────────────────
def test_control_missing_values_stay_out_of_numeric_comparison(
    analysis_30m: dict[str, Any],
) -> None:
    dropped = ("SMA5", "SMA10", "SMA20", "EMA5", "EMA10", "EMA20")
    observed = observed_from_analysis(analysis_30m, drop_values=dropped)
    report = run_calibration(analysis_30m, observed)

    totals = report["totals"]
    assert totals["matched_rows"] == 25  # строки на месте — просто без чисел
    assert totals["status_comparable"] == 14  # статусы сравнимы как раньше
    assert totals["numeric_comparable"] == 23 - len(dropped)  # 17
    assert totals["mean_absolute_error"] == 0.0  # остальные числа совпали
    ma_rows = {r["name"]: r for r in report["groups"]["moving_averages"]["rows"]}
    for name in dropped:
        assert ma_rows[name]["observed_value"] is None
        assert ma_rows[name]["absolute_error"] is None


# ── Сценарий 6: несовпадающий timeframe ────────────────────────────────
def test_control_timeframe_mismatch_is_flagged_and_never_aggregated(
    analysis_30m: dict[str, Any],
) -> None:
    observed = observed_from_analysis(analysis_30m, timeframe="15m")
    observed["alignment_verified"] = True
    report = run_calibration(analysis_30m, observed)

    assert report["symbol_timeframe_match"] is False
    # Агрегатор обязан отказать жёстко, а не проглотить чужой ТФ:
    with pytest.raises(ValueError, match="alignment_metadata_mismatch:0:timeframe"):
        aggregate_tu_panel_snapshots([{"analysis": analysis_30m, "observed_panel": observed}])


# ── Сценарий 7: неподтверждённое время закрытия свечи ──────────────────
def test_control_unknown_close_time_keeps_synchronization_unconfirmed(
    analysis_30m: dict[str, Any],
) -> None:
    for close_time in (None, "2026-01-01T03:00:00"):  # не указано / без таймзоны
        observed = observed_from_analysis(analysis_30m, close_time=close_time)
        report = run_calibration(analysis_30m, observed)

        assert report["alignment"]["anchor_mode"] in (
            ALIGNMENT_UNCONFIRMED_OBSERVED_TIME,
            "wall_clock_anchor_synchronization_unconfirmed",
        )
        # Идеальные числа не превращаются в подтверждённое выравнивание:
        assert report["totals"]["status_match_rate"] == 1.0
        assert report["alignment_verified"] is False
        observed["alignment_verified"] = True
        with pytest.raises(ValueError, match="alignment_metadata_missing"):
            aggregate_tu_panel_snapshots([{"analysis": analysis_30m, "observed_panel": observed}])


# ── Сценарий 8: повторный снимок ───────────────────────────────────────
def test_control_repeated_snapshot_inflates_sample_count_but_grants_nothing(
    analysis_30m: dict[str, Any],
) -> None:
    observed = observed_from_analysis(analysis_30m)
    observed["alignment_verified"] = True
    pair = {"analysis": analysis_30m, "observed_panel": observed}

    single = aggregate_tu_panel_snapshots([pair])
    repeated = aggregate_tu_panel_snapshots([pair, pair])

    assert single["included_pair_count"] == 1
    assert repeated["included_pair_count"] == 2  # дедупликации нет — учитывать в протоколе
    ma = repeated["indicators"]["moving_averages"]["SMA5"]
    assert ma["samples"] == 2  # одно и то же доказательство посчитано дважды
    assert ma["status_match_rate"] == 1.0
    # Но ничто не перешло в статус VERIFIED и калибровка не изменилась:
    assert repeated["calibration_changed"] is False
    assert repeated["entry_eligible"] is False
    assert single["entry_eligible"] is False


# ── Отказ в VERIFIED при недостаточных сравнениях ─────────────────────
def test_control_insufficient_comparisons_never_grant_verified(
    analysis_30m: dict[str, Any],
    analysis_1h: dict[str, Any],
) -> None:
    observed = observed_from_analysis(analysis_30m)
    observed["alignment_verified"] = True
    aggregate = aggregate_tu_panel_snapshots([{"analysis": analysis_30m, "observed_panel": observed}])

    payload = json.dumps(aggregate)
    assert '"VERIFIED"' not in payload
    assert aggregate["calibration_changed"] is False
    assert aggregate["entry_eligible"] is False

    # Свежая панель ASTRA остаётся нерекалиброванной...
    fresh = analyse(make_candles(count=260, step_minutes=30), symbol="BTC-USDT", timeframe="30m")
    for group in ("moving_averages", "technical_indicators"):
        for row in fresh["tu_panel"][group]:
            assert row["entry_eligible"] is False
    assert any(
        row["status"] == "Unverified"
        for row in fresh["tu_panel"]["technical_indicators"]
    )

    # ...и 30m/1h гейт отклоняет панель как некалиброванную:
    decision = evaluate_tu_timeframe_agreement(fresh, analysis_1h)
    assert decision["eligible"] is False
    assert decision["direction"] is None
    assert decision["timeframes"]["30m"]["blocking_reason"] == "provider_panel_not_calibrated"


# ── Находка контрольного прогона: словарный разрыв UO ──────────────────
def test_control_finding_uo_extreme_statuses_are_not_snapshot_recordable() -> None:
    """TU-проекция Ultimate Oscillator выдаёт Oversold/Overbought в экстремумах.

    Словарь ручного снимка (Buy/Sell/Neutral + Unverified/InsufficientData)
    этих статусов не содержит: записать наблюдение UO в экстремуме нельзя,
    приходится помечать строку Unverified. Зафиксировано как находка C-1:
    решение (расширить словарь снимков или словарь проекции) за владельцем.
    """
    uptrend = analyse(
        make_candles(count=260, step_minutes=30, drift=0.002),
        symbol="BTC-USDT",
        timeframe="30m",
    )
    uo_row = next(
        row
        for row in uptrend["tu_panel"]["technical_indicators"]
        if row["name"] == "UltimateOscillator"
    )
    assert uo_row["status"] == "Overbought"  # в растущем тренде UO ≥ 70

    with pytest.raises(ValueError, match="unknown_observed_status:Overbought"):
        build_observed_panel(
            {
                "symbol": "BTC-USDT",
                "timeframe": "30m",
                "observed_time_utc": "2026-03-01T12:00:00+00:00",
            },
            [{"name": name, "value": None, "status": "Buy"} for name in
             (f"{prefix}{p}" for p in (5, 10, 20, 50, 100, 200) for prefix in ("SMA", "EMA"))],
            [
                {"name": "PPO", "value": None, "status": "Buy"},
                {"name": "UltimateOscillator", "value": None, "status": "Overbought"},
            ],
        )
