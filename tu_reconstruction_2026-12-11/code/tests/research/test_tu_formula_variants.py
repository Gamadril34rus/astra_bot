"""Synthetic-data tests for the RSI/MACD variant implementations.

Neither variant may be declared the Traders Union formula: these tests pin
the mathematics of each variant and their measurable divergence, and they
assert the variants stay isolated from the production panel.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from astra_bot.research.tu_formula_variants import (
    TU_FORMULA_CLAIMED,
    compare_macd_status_variants,
    compare_rsi_variants,
    macd_status_signal_cross,
    macd_status_zero_line,
    macd_values,
    rsi_pandas_ewm,
    rsi_wilder_sma_seed,
)


def mixed_series(count: int = 40) -> pd.Series:
    """Deterministic gains/losses tape: RSI stays strictly between 0 and 100."""
    steps = [0.02 if index % 3 == 0 else -0.007 for index in range(count)]
    values = [100.0]
    for step in steps:
        values.append(values[-1] * (1 + step))
    return pd.Series(values)


def rising_series(count: int = 80, rate: float = 0.01) -> pd.Series:
    return pd.Series(100.0 * (1 + rate) ** index for index in range(count))


def reference_wilder_rsi(closes: list[float], period: int = 14) -> list[float | None]:
    """Independent textbook loop: SMA seed + Wilder recursion."""
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(delta, 0.0) for delta in deltas]
    losses = [max(-delta, 0.0) for delta in deltas]
    if len(deltas) < period:
        return [None] * len(closes)

    def rsi(avg_gain: float, avg_loss: float) -> float:
        if avg_loss == 0.0 and avg_gain > 0.0:
            return 100.0
        if avg_gain == 0.0 and avg_loss == 0.0:
            return float("nan")
        rs = avg_gain / avg_loss
        return 100.0 - 100.0 / (1.0 + rs)

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    out: list[float | None] = [None] * len(closes)
    out[period] = rsi(avg_gain, avg_loss)
    for position in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[position]) / period
        avg_loss = (avg_loss * (period - 1) + losses[position]) / period
        out[position + 1] = rsi(avg_gain, avg_loss)
    return out


# ── RSI: корректность классического Wilder с SMA-сидом ────────────────
def test_rsi_wilder_sma_seed_matches_textbook_loop() -> None:
    closes = mixed_series(count=45)
    expected = reference_wilder_rsi(closes.tolist(), period=14)
    actual = rsi_wilder_sma_seed(closes, period=14)

    assert actual.iloc[:14].isna().all()  # до первого полного окна — нет значения
    for position in range(14, len(closes)):
        assert expected[position] is not None
        assert actual.iloc[position] == pytest.approx(expected[position], abs=1e-10)


def test_rsi_variants_reach_same_extremes() -> None:
    rising = rising_series(count=60, rate=0.01)
    falling = rising_series(count=60, rate=-0.005)
    flat = pd.Series([100.0] * 60)

    assert rsi_wilder_sma_seed(rising).iloc[-1] == pytest.approx(100.0)
    assert rsi_pandas_ewm(rising).iloc[-1] == pytest.approx(100.0)
    assert rsi_wilder_sma_seed(falling).iloc[-1] == pytest.approx(0.0)
    assert rsi_pandas_ewm(falling).iloc[-1] == pytest.approx(0.0)
    # Боковик без движения: направление не определено у обеих версий.
    assert np.isnan(rsi_wilder_sma_seed(flat).iloc[-1])
    assert np.isnan(rsi_pandas_ewm(flat).iloc[-1])


def test_rsi_variants_converge_on_long_history() -> None:
    series = mixed_series(count=600)
    comparison = compare_rsi_variants(series, period=14)
    # Память EWM затухает как (13/14)^n: после 600 баров след сида исчезает.
    assert comparison["comparable_bars"] == len(series) - 14
    assert comparison["abs_diff_last"] < 1e-6
    assert comparison["max_abs_diff_overall"] > 0.1  # но где-то расходились


def test_rsi_variants_diverge_right_after_warmup() -> None:
    comparison = compare_rsi_variants(mixed_series(count=40), period=14)
    # На короткой истории расхождение материально: это и есть главный
    # кандидат на числовую разницу с TU при коротких выборках.
    assert comparison["max_abs_diff_early_bars"] > 0.1
    assert comparison["tu_formula_claimed"] is False


# ── MACD: zero-line против пересечения signal ──────────────────────────
def test_macd_rules_disagree_on_positive_decelerating_momentum() -> None:
    # Сильный рост, затем плато: MACD ещё положителен, но уже ниже signal.
    rally = rising_series(count=70, rate=0.012)
    plateau = pd.Series([rally.iloc[-1]] * 15)
    closes = pd.concat([rally, plateau], ignore_index=True)

    comparison = compare_macd_status_variants(closes)
    last = comparison["last_bar"]
    assert last["macd"] > 0.0
    assert last["status_signal_cross"] == "Sell"  # MACD ниже signal
    assert last["status_zero_line"] == "Buy"  # но выше нуля
    assert comparison["disagreement_bars"] > 0
    assert comparison["tu_formula_claimed"] is False


def test_macd_rules_agree_on_steady_uptrend() -> None:
    closes = rising_series(count=90, rate=0.005)
    comparison = compare_macd_status_variants(closes)
    last = comparison["last_bar"]
    assert last["macd"] > 0.0
    assert last["status_signal_cross"] == "Buy"
    assert last["status_zero_line"] == "Buy"


def test_macd_zero_line_rule_is_conservative_on_decline() -> None:
    closes = rising_series(count=50, rate=-0.004)  # устойчивое падение
    values = macd_values(closes)
    cross = macd_status_signal_cross(closes)
    zero = macd_status_zero_line(closes)
    assert values["macd"].iloc[-1] < 0.0
    assert cross.iloc[-1] == "Sell"
    assert zero.iloc[-1] == "Sell"


# ── Изоляция: варианты не становятся «формулой TU» и не лезут в панель ──
def test_variants_stay_research_only_and_isolated() -> None:
    module = Path("astra_bot/research/tu_formula_variants.py").read_text(encoding="utf-8")
    reconstruction = Path(
        "astra_bot/research/tu_indicator_reconstruction.py"
    ).read_text(encoding="utf-8")

    assert TU_FORMULA_CLAIMED is False
    # Продакшн-реконструкция не использует гипотезы из модуля вариантов:
    assert "tu_formula_variants" not in reconstruction
    # Никаких сетевых клиентов в research-модуле:
    for forbidden in ("aiohttp", "requests", "httpx", "urllib.request"):
        assert forbidden not in module
    # Обе сравнительные сводки честно отказываются от статуса формулы TU:
    assert compare_rsi_variants(mixed_series(40))["tu_formula_claimed"] is False
    assert compare_macd_status_variants(mixed_series(40))["tu_formula_claimed"] is False
