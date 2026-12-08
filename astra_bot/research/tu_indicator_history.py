"""Vectorized per-candle history for the research-only TU indicator reconstruction.

All rolling/EWM calculations are performed once over the full closed-candle
series. No future bars are referenced and no trading eligibility is granted.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import numpy as np
import pandas as pd

from astra_bot.research.tu_indicator_reconstruction import (
    EMA200_FULL_WARMUP_CANDLES,
    MA_PERIODS,
    _adx,
    _closed,
    _ema,
    _hma,
    _normalise,
    _rsi,
    _sma,
    _tr,
)


def _direction(values: pd.Series, baseline: float = 0.0) -> pd.Series:
    result = pd.Series("InsufficientData", index=values.index, dtype="object")
    valid = values.notna()
    result.loc[valid & (values > baseline)] = "Buy"
    result.loc[valid & (values <= baseline)] = "Sell"
    return result


def _zone(
    values: pd.Series,
    low: float,
    high: float,
    midpoint: float,
    *,
    midpoint_inclusive: bool = True,
    midpoint_neutral: bool = False,
) -> pd.Series:
    result = pd.Series("InsufficientData", index=values.index, dtype="object")
    valid = values.notna()
    result.loc[valid & (values <= low)] = "Oversold"
    result.loc[valid & (values >= high)] = "Overbought"
    middle = valid & (values > low) & (values < high)
    if midpoint_neutral:
        result.loc[middle & (values == midpoint)] = "Neutral"
    if midpoint_inclusive:
        result.loc[middle & (values >= midpoint)] = "Buy"
        result.loc[middle & (values < midpoint)] = "Sell"
    else:
        result.loc[middle & (values > midpoint)] = "Buy"
        result.loc[middle & (values < midpoint)] = "Sell"
        if not midpoint_neutral:
            result.loc[middle & (values == midpoint)] = "Sell"
    return result


def _neutralize_unavailable(
    status: pd.Series, values: pd.Series, minimum_bars: int
) -> pd.Series:
    result = status.copy()
    enough = pd.Series(np.arange(1, len(values) + 1) >= minimum_bars, index=values.index)
    result.loc[values.isna() & enough] = "Neutral"
    return result


def calculate_indicator_history(
    candles: Iterable[Any], *, decision_time: Any | None = None
) -> pd.DataFrame:
    """Calculate all 27 raw indicators and TU panel projections for every closed bar.

    The output has one row per closed candle. Each indicator value/status column
    is computed from a causal vectorized series; no prefix loop or repeated
    full-history recalculation is used.
    """
    frame, _ = _closed(_normalise(candles), decision_time)
    close, high, low = frame["close"], frame["high"], frame["low"]
    out = pd.DataFrame({
        "open_time_utc": frame["timestamp"].dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "close_time_utc": frame["close_time"].dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "close": close.astype(float),
    }, index=frame.index)

    values: dict[str, pd.Series] = {}
    statuses: dict[str, pd.Series] = {}

    def add(name: str, series: pd.Series, status: pd.Series) -> None:
        values[name] = series.astype(float)
        statuses[name] = status.astype("object")

    for period in MA_PERIODS:
        for prefix, series in (("SMA", _sma(close, period)), ("EMA", _ema(close, period))):
            add(f"{prefix}{period}", series, _direction(close - series))

    rsi = _rsi(close)
    add("RSI", rsi, _neutralize_unavailable(_zone(rsi, 30, 70, 50), rsi, 15))

    macd = _ema(close, 12) - _ema(close, 26)
    macd_signal = _ema(macd, 9)
    add("MACD", macd, pd.Series(
        np.where(macd_signal.isna(), "InsufficientData",
                 np.where(macd > macd_signal, "Buy", "Sell")),
        index=frame.index,
    ))

    rsi_series = _rsi(close)
    stoch_min, stoch_max = rsi_series.rolling(14).min(), rsi_series.rolling(14).max()
    stoch_raw = 100 * (rsi_series - stoch_min) / (stoch_max - stoch_min).replace(0, np.nan)
    stoch_k = stoch_raw.rolling(3).mean()
    add("StochRSI", stoch_k, _neutralize_unavailable(_zone(stoch_k, 20, 80, 50), stoch_k, 30))

    typical = (high + low + close) / 3
    tp_sma = _sma(typical, 20)
    mad = typical.rolling(20).apply(
        lambda window: float(np.abs(window - window.mean()).mean()), raw=True
    )
    cci = (typical - tp_sma) / (0.015 * mad.replace(0, np.nan))
    add("CCI", cci, _neutralize_unavailable(_zone(
        cci, -100, 100, 0, midpoint_inclusive=False, midpoint_neutral=False
    ), cci, 20))

    hh14, ll14 = high.rolling(14).max(), low.rolling(14).min()
    williams = -100 * (hh14 - close) / (hh14 - ll14).replace(0, np.nan)
    add("Williams%R", williams, _neutralize_unavailable(_zone(
        williams, -80, -20, -50, midpoint_inclusive=False, midpoint_neutral=False
    ), williams, 14))

    momentum = close / close.shift(20) * 100
    add("Momentum", momentum, _direction(momentum, 100))

    previous = close.shift(1)
    bp = close - pd.concat([low, previous], axis=1).min(axis=1)
    true_range = _tr(high, low, close)
    averages = [
        bp.rolling(period).sum() / true_range.rolling(period).sum().replace(0, np.nan)
        for period in (7, 14, 28)
    ]
    ultimate = 100 * (4 * averages[0] + 2 * averages[1] + averages[2]) / 7
    add("UltimateOscillator", ultimate, _neutralize_unavailable(
        _zone(ultimate, 30, 70, 50), ultimate, 28
    ))

    midpoint = (high + low) / 2
    awesome = _sma(midpoint, 5) - _sma(midpoint, 34)
    add("AwesomeOscillator", awesome, _direction(awesome))

    ema12, ema26 = _ema(close, 12), _ema(close, 26)
    ppo = 100 * (ema12 - ema26) / ema26.replace(0, np.nan)
    ppo_signal = _ema(ppo, 9)
    add("PPO", ppo, pd.Series(
        np.where(ppo_signal.isna(), "InsufficientData",
                 np.where(ppo > ppo_signal, "Buy", "Sell")),
        index=frame.index,
    ))

    for period in (5, 9):
        hma = _hma(close, period)
        add(f"HMA{period}", hma, _direction(close - hma))

    adx, plus_di, minus_di = _adx(high, low, close)
    adx_status = pd.Series("InsufficientData", index=frame.index, dtype="object")
    adx_status.loc[adx.notna() & (adx < 20)] = "Neutral"
    adx_status.loc[adx.notna() & (adx >= 20) & (plus_di > minus_di)] = "Buy"
    adx_status.loc[adx.notna() & (adx >= 20) & (plus_di <= minus_di)] = "Sell"
    adx_status = _neutralize_unavailable(adx_status, adx, 27)
    add("ADX", adx, adx_status)

    ema13 = _ema(close, 13)
    bull = high - ema13
    bear = low - ema13
    add("BullPower", bull, _direction(bull))
    bear_status = pd.Series("InsufficientData", index=frame.index, dtype="object")
    bear_status.loc[bear.notna() & (bear < 0)] = "Sell"
    bear_status.loc[bear.notna() & (bear >= 0)] = "Buy"
    add("BearPower", bear, bear_status)

    tenkan = (high.rolling(9).max() + low.rolling(9).min()) / 2
    kijun = (high.rolling(26).max() + low.rolling(26).min()) / 2
    span_a = ((tenkan + kijun) / 2).shift(26)
    span_b = ((high.rolling(52).max() + low.rolling(52).min()) / 2).shift(26)
    cloud_top = pd.concat([span_a, span_b], axis=1).max(axis=1, skipna=False)
    cloud_bottom = pd.concat([span_a, span_b], axis=1).min(axis=1, skipna=False)
    ichi_status = pd.Series("InsufficientData", index=frame.index, dtype="object")
    ichi_status.loc[span_a.notna() & span_b.notna() & (close > cloud_top)] = "Buy"
    ichi_status.loc[span_a.notna() & span_b.notna() & (close < cloud_bottom)] = "Sell"
    ichi_status.loc[
        span_a.notna() & span_b.notna() & (close >= cloud_bottom) & (close <= cloud_top)
    ] = "Neutral"
    add("Ichimoku", kijun, ichi_status)

    for name in (
        "SMA5", "EMA5", "SMA10", "EMA10", "SMA20", "EMA20",
        "SMA50", "EMA50", "SMA100", "EMA100", "SMA200", "EMA200",
        "RSI", "MACD", "StochRSI", "CCI", "Williams%R", "Momentum",
        "UltimateOscillator", "AwesomeOscillator", "PPO", "HMA5", "HMA9",
        "ADX", "BullPower", "BearPower", "Ichimoku",
    ):
        out[f"value__{name}"] = values[name]
        out[f"status__{name}"] = statuses[name]

    # Provider-facing moving-average rows reuse the price-vs-average
    # directional labels exposed by build_tu_panel.
    for period in MA_PERIODS:
        for prefix in ("SMA", "EMA"):
            name = f"{prefix}{period}"
            out[f"tu_status__{name}"] = statuses[name]

    # Provider-facing projection follows build_tu_panel. Unverified rows remain
    # explicitly unverified on every historical bar; this is not TU calibration.
    for name in ("PPO", "StochRSI", "MACD", "CCI", "Ichimoku", "HMA",
                 "Williams%R", "ADX", "AwesomeOscillator", "Momentum", "BullBearPower"):
        out[f"tu_status__{name}"] = "Unverified"

    ultimate_status = pd.Series("Neutral", index=frame.index, dtype="object")
    ultimate_status.loc[ultimate.notna() & (ultimate <= 30)] = "Oversold"
    ultimate_status.loc[ultimate.notna() & (ultimate >= 70)] = "Overbought"
    ultimate_status.loc[ultimate.isna() & statuses["UltimateOscillator"].eq("InsufficientData")] = "InsufficientData"
    out["tu_status__UltimateOscillator"] = ultimate_status

    rsi_tu = pd.Series("InsufficientData", index=frame.index, dtype="object")
    rsi_tu.loc[rsi.notna() & (rsi > 50)] = "Buy"
    rsi_tu.loc[rsi.notna() & (rsi < 50)] = "Sell"
    rsi_tu.loc[rsi.notna() & (rsi == 50)] = "Neutral"
    rsi_tu.loc[rsi.isna() & statuses["RSI"].eq("Neutral")] = "Neutral"
    out["tu_status__RSI"] = rsi_tu

    out["ema200_full_warmup_complete"] = (
        np.arange(1, len(out) + 1) >= EMA200_FULL_WARMUP_CANDLES
    )
    out["tu_status_calibrated"] = False
    out["entry_eligible"] = False
    return out


def history_metadata(history: pd.DataFrame) -> dict[str, Any]:
    """Summarize generated history without claiming provider parity."""
    return {
        "bar_count": int(len(history)),
        "first_open_time_utc": history["open_time_utc"].iloc[0] if len(history) else None,
        "last_open_time_utc": history["open_time_utc"].iloc[-1] if len(history) else None,
        "indicator_value_columns": sum(column.startswith("value__") for column in history),
        "indicator_status_columns": sum(column.startswith("status__") for column in history),
        "tu_status_columns": sum(column.startswith("tu_status__") for column in history),
        "ema200_available_bars": int(history["value__EMA200"].notna().sum()),
        "ema200_full_warmup_complete": bool(
            history["ema200_full_warmup_complete"].iloc[-1]
        ) if len(history) else False,
        "ema200_recommended_warmup_bars": EMA200_FULL_WARMUP_CANDLES,
        "status_calibrated": False,
        "entry_eligible": False,
    }
