"""Alternative implementations of the two priority divergence hypotheses.

Research-only. Neither variant here is declared to be the Traders Union
formula: both exist so the owner can compare them against manual TU
snapshots captured with ``scripts/tu_calibration_stand.py``.

Variant A — RSI seed of the Wilder smoothing:
  * production: ``_rsi`` seeds the recursion with the very first value
    (pandas ``ewm(adjust=False)`` semantics, no SMA seed);
  * here: classic Wilder — the first smoothed average is the simple mean of
    the first ``period`` gains/losses, and values before bar ``period`` are
    undefined. The gap between the two is largest right after warmup and
    vanishes on long histories.

Variant B — MACD status rule:
  * production: MACD vs its signal line (cross rule);
  * here: MACD vs the zero line (the rule TU public examples appear to
    follow). The two rules disagree whenever MACD and MACD-minus-signal
    have opposite signs.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from astra_bot.research.tu_indicator_reconstruction import (
    _ema,
    _finite,
)
from astra_bot.research.tu_indicator_reconstruction import (
    _rsi as _rsi_pandas_ewm,
)

#: No function in this module claims to reproduce the TU formula.
TU_FORMULA_CLAIMED = False


def rsi_pandas_ewm(close: pd.Series, period: int = 14) -> pd.Series:
    """Production RSI: pandas ewm(alpha=1/period) without an SMA seed."""
    return _rsi_pandas_ewm(close, period)


def rsi_wilder_sma_seed(close: pd.Series, period: int = 14) -> pd.Series:
    """Classic Wilder RSI: first smoothed average is an SMA of ``period``.

    Values before bar ``period`` are undefined (NaN): the textbook RSI needs
    a full first window before the recursion starts.
    """
    if period < 1:
        raise ValueError("period_must_be_positive")
    close = close.astype(float)
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)

    result = pd.Series(np.nan, index=close.index, dtype=float)
    if len(close) <= period:
        return result

    # Seed: simple mean of the first `period` gains/losses (bars 1..period).
    avg_gain = float(gain.iloc[1 : period + 1].mean())
    avg_loss = float(loss.iloc[1 : period + 1].mean())
    result.iloc[period] = _rsi_from_averages(avg_gain, avg_loss)

    # Wilder recursion: avg = (prev * (period - 1) + current) / period.
    for position in range(period + 1, len(close)):
        avg_gain = (avg_gain * (period - 1) + float(gain.iloc[position])) / period
        avg_loss = (avg_loss * (period - 1) + float(loss.iloc[position])) / period
        result.iloc[position] = _rsi_from_averages(avg_gain, avg_loss)
    return result


def _rsi_from_averages(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0.0 and avg_gain > 0.0:
        return 100.0
    if avg_gain == 0.0 and avg_loss == 0.0:
        return float("nan")  # flat market: direction undefined, as in production
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def macd_values(
    close: pd.Series, *, fast: int = 12, slow: int = 26, signal: int = 9
) -> dict[str, pd.Series]:
    """MACD line and signal line shared by both status variants."""
    macd = _ema(close, fast) - _ema(close, slow)
    return {"macd": macd, "signal": _ema(macd, signal)}


def macd_status_signal_cross(close: pd.Series) -> pd.Series:
    """Production rule: MACD above its signal line → Buy, otherwise Sell."""
    values = macd_values(close)
    macd, signal = values["macd"], values["signal"]
    status = pd.Series("InsufficientData", index=close.index, dtype="object")
    valid = macd.notna() & signal.notna()
    status.loc[valid & (macd > signal)] = "Buy"
    status.loc[valid & (macd <= signal)] = "Sell"
    return status


def macd_status_zero_line(close: pd.Series) -> pd.Series:
    """Hypothesis rule: MACD above zero → Buy, otherwise Sell."""
    macd = macd_values(close)["macd"]
    status = pd.Series("InsufficientData", index=close.index, dtype="object")
    valid = macd.notna()
    status.loc[valid & (macd > 0)] = "Buy"
    status.loc[valid & (macd <= 0)] = "Sell"
    return status


def compare_rsi_variants(close: pd.Series, *, period: int = 14) -> dict[str, Any]:
    """Side-by-side RSI comparison, explicitly not a verdict about TU."""
    ewm_variant = rsi_pandas_ewm(close, period)
    seed_variant = rsi_wilder_sma_seed(close, period)
    difference = (ewm_variant - seed_variant).abs()
    comparable = ewm_variant.notna() & seed_variant.notna()
    early = difference.iloc[period : period + 11]
    return {
        "period": period,
        "ewm_seed_rsi_last": _finite(ewm_variant.iloc[-1]) if len(ewm_variant) else None,
        "wilder_sma_seed_rsi_last": _finite(seed_variant.iloc[-1]) if len(seed_variant) else None,
        "abs_diff_last": _finite(difference.iloc[-1]) if len(difference) else None,
        "max_abs_diff_early_bars": _finite(early.max()) if len(early) else None,
        "max_abs_diff_overall": _finite(difference[comparable].max()) if comparable.any() else None,
        "comparable_bars": int(comparable.sum()),
        "tu_formula_claimed": TU_FORMULA_CLAIMED,
        "note": (
            "Числовое расхождение максимально сразу после прогрева и исчезает "
            "на длинной истории; какая версия у TU — решит только сравнение "
            "со снимками, обе остаются неподтверждёнными."
        ),
    }


def compare_macd_status_variants(close: pd.Series) -> dict[str, Any]:
    """Where the signal-cross and zero-line rules disagree, without a verdict."""
    values = macd_values(close)
    cross = macd_status_signal_cross(close)
    zero = macd_status_zero_line(close)
    valid = cross != "InsufficientData"
    disagreements = (cross != zero) & valid
    return {
        "bars_total": len(close),
        "bars_valid": int(valid.sum()),
        "disagreement_bars": int(disagreements.sum()),
        "disagreement_rate": (
            float(disagreements.sum() / valid.sum()) if valid.sum() else None
        ),
        "disagreement_index": [
            int(position) for position in close.index[disagreements]
        ],
        "last_bar": {
            "macd": _finite(values["macd"].iloc[-1]),
            "signal": _finite(values["signal"].iloc[-1]),
            "status_signal_cross": cross.iloc[-1],
            "status_zero_line": zero.iloc[-1],
        },
        "tu_formula_claimed": TU_FORMULA_CLAIMED,
        "note": (
            "Правила расходятся, когда MACD и MACD−signal имеют разные знаки "
            "(например, положительный, но затухающий импульс). Ни одно из "
            "правил не объявляется формулой TU до эталонного сравнения."
        ),
    }
