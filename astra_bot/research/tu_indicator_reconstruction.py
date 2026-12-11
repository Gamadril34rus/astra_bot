"""Research-only TU-style indicator reconstruction on caller-supplied BingX candles.

No network calls, API keys, order execution, or claim to reproduce TU's unpublished
aggregation formula. Only closed candles are eligible for a decision snapshot.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd

EMA200_FULL_WARMUP_CANDLES = 1000
MA_PERIODS = (5, 10, 20, 50, 100, 200)


@dataclass(frozen=True)
class IndicatorResult:
    name: str
    group: str
    params: dict[str, int]
    formula: str
    value: float | None
    status: str
    components: dict[str, float | None] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _finite(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if np.isfinite(result) else None


def _sma(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(period, min_periods=period).mean()


def _ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False, min_periods=period).mean()


def _tr(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    previous = close.shift(1)
    return pd.concat([high - low, (high - previous).abs(), (low - previous).abs()], axis=1).max(axis=1)


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain, loss = delta.clip(lower=0), -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - 100 / (1 + rs)
    # With gains but no losses, RSI is 100; with losses but no gains,
    # the ratio already yields 0. Keep the 0/0 flat-market case undefined.
    return rsi.mask((avg_loss == 0) & (avg_gain > 0), 100.0)


def _wma(series: pd.Series, period: int) -> pd.Series:
    weights = np.arange(1, period + 1, dtype=float)
    return series.rolling(period, min_periods=period).apply(
        lambda values: float(np.dot(values, weights) / weights.sum()), raw=True
    )


def _hma(close: pd.Series, period: int) -> pd.Series:
    raw = 2 * _wma(close, max(1, period // 2)) - _wma(close, period)
    return _wma(raw, max(1, int(np.sqrt(period))))


def _adx(high: pd.Series, low: pd.Series, close: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    up, down = high.diff(), -low.diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=high.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=high.index)
    alpha = 1 / 14
    atr = _tr(high, low, close).ewm(alpha=alpha, adjust=False, min_periods=14).mean()
    plus_di = 100 * plus_dm.ewm(alpha=alpha, adjust=False, min_periods=14).mean() / atr
    minus_di = 100 * minus_dm.ewm(alpha=alpha, adjust=False, min_periods=14).mean() / atr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(alpha=alpha, adjust=False, min_periods=14).mean()
    return adx, plus_di, minus_di


def _direction(value: Any) -> str:
    number = _finite(value)
    return "InsufficientData" if number is None else "Buy" if number > 0 else "Sell" if number < 0 else "Neutral"


def _buy_else_sell(value: Any) -> str:
    number = _finite(value)
    return "InsufficientData" if number is None else "Buy" if number > 0 else "Sell"


def _zone_direction(
    value: Any,
    low: float,
    high: float,
    midpoint: float = 50.0,
    *,
    midpoint_inclusive: bool = True,
    midpoint_neutral: bool = False,
) -> str:
    """Classify extreme zones and a directional middle without hiding equality."""
    number = _finite(value)
    if number is None:
        return "InsufficientData"
    if number <= low:
        return "Oversold"
    if number >= high:
        return "Overbought"
    if midpoint_neutral and number == midpoint:
        return "Neutral"
    is_buy = number >= midpoint if midpoint_inclusive else number > midpoint
    return "Buy" if is_buy else "Sell"


def _extreme_only_status(value: Any, low: float, high: float) -> str:
    """Classify only conventional overbought/oversold extremes; middle is Neutral."""
    number = _finite(value)
    if number is None:
        return "InsufficientData"
    if number <= low:
        return "Oversold"
    if number >= high:
        return "Overbought"
    return "Neutral"


def _midline_direction(value: Any, midpoint: float = 50.0) -> str:
    """Directional oscillator status around its centerline, with equality Neutral."""
    number = _finite(value)
    if number is None:
        return "InsufficientData"
    if number > midpoint:
        return "Buy"
    if number < midpoint:
        return "Sell"
    return "Neutral"

def _utc_datetime(values: pd.Series) -> pd.Series:
    """Parse ISO timestamps or infer epoch seconds vs milliseconds safely."""
    if pd.api.types.is_datetime64_any_dtype(values.dtype):
        return pd.to_datetime(values, utc=True)
    if any(isinstance(value, (pd.Timestamp,)) for value in values.dropna().head(3)):
        return pd.to_datetime(values, utc=True)
    numeric = pd.to_numeric(values, errors="coerce")
    if numeric.notna().all():
        magnitude = float(numeric.abs().median())
        unit = "ms" if magnitude >= 1e11 else "s" if magnitude >= 1e9 else "ns"
        return pd.to_datetime(numeric, unit=unit, utc=True)
    return pd.to_datetime(values, utc=True)


def _normalise(candles: Iterable[Any], *, default_timeframe: str | None = None) -> pd.DataFrame:
    rows = []
    for candle in candles:
        if isinstance(candle, dict):
            row = {
                key: candle.get(key)
                for key in ("timestamp", "open_time", "close_time", "timeframe", "open", "high", "low", "close", "volume")
            }
        else:
            row = {
                key: getattr(candle, key, None)
                for key in ("timestamp", "open_time", "close_time", "timeframe", "open", "high", "low", "close", "volume")
            }
        row["timestamp"] = row["timestamp"] if row["timestamp"] is not None else row["open_time"]
        timeframe = str(row.get("timeframe") or default_timeframe or "").strip()
        durations = {
            "1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
            "1h": 3600, "2h": 7200, "4h": 14400, "6h": 21600,
            "12h": 43200, "1d": 86400, "1w": 604800,
        }
        open_time = row["timestamp"]
        if timeframe in durations and isinstance(open_time, (int, float, np.integer, np.floating)):
            unit_multiplier = 1000 if abs(float(open_time)) >= 1e11 else 1
            expected_delta = durations[timeframe] * unit_multiplier
            supplied_close = row.get("close_time")
            if supplied_close is None:
                row["close_time"] = float(open_time) + expected_delta
            elif isinstance(supplied_close, (int, float, np.integer, np.floating)):
                supplied_delta = float(supplied_close) - float(open_time)
                # Repair only the known Candle-model unit bug: millisecond
                # open_time paired with a close_time incremented in seconds.
                # Preserve all other supplied values so validation can reject
                # malformed metadata instead of silently masking it.
                if unit_multiplier == 1000 and supplied_delta == durations[timeframe]:
                    row["close_time"] = float(open_time) + expected_delta
        rows.append(row)
    if not rows:
        raise ValueError("empty_candles")
    frame = pd.DataFrame(rows)
    if "timestamp" not in frame or frame["timestamp"].isna().any():
        raise ValueError("missing_candle_timestamp")
    for key in ("open", "high", "low", "close"):
        if key not in frame or frame[key].isna().any():
            raise ValueError(f"missing_ohlcv_field:{key}")
        frame[key] = pd.to_numeric(frame[key], errors="raise")
    ohlc = frame[["open", "high", "low", "close"]].to_numpy(dtype=float)
    if not np.isfinite(ohlc).all():
        raise ValueError("non_finite_ohlc")
    if (frame[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("non_positive_ohlc")
    if (frame["high"] < frame[["open", "close", "low"]].max(axis=1)).any():
        raise ValueError("invalid_candle_high")
    if (frame["low"] > frame[["open", "close", "high"]].min(axis=1)).any():
        raise ValueError("invalid_candle_low")
    frame["timestamp"] = _utc_datetime(frame["timestamp"])
    if frame["timestamp"].isna().any():
        raise ValueError("invalid_candle_timestamp")
    if frame["timestamp"].duplicated().any():
        raise ValueError("duplicate_candle_timestamp")
    frame = frame.sort_values("timestamp")
    if "volume" not in frame:
        frame["volume"] = 0.0
    else:
        raw_volume = frame["volume"]
        numeric_volume = pd.to_numeric(raw_volume, errors="coerce")
        if (raw_volume.notna() & numeric_volume.isna()).any():
            raise ValueError("invalid_volume")
        frame["volume"] = numeric_volume.fillna(0.0)
        volume_values = frame["volume"].to_numpy(dtype=float)
        if not np.isfinite(volume_values).all() or (volume_values < 0).any():
            raise ValueError("invalid_volume")
    if "close_time" in frame and frame["close_time"].notna().all():
        frame["close_time"] = _utc_datetime(frame["close_time"])
        if (frame["close_time"] <= frame["timestamp"]).any():
            raise ValueError("invalid_candle_close_time")
    return frame.reset_index(drop=True)


def _closed(frame: pd.DataFrame, decision_time: Any | None) -> tuple[pd.DataFrame, str | None]:
    if "close_time" not in frame or frame["close_time"].isna().any():
        raise ValueError("close_time_required_for_closed_candle_guard")
    if decision_time is None:
        decision = pd.Timestamp.now(tz="UTC")
    elif isinstance(decision_time, (int, float, np.integer, np.floating)):
        decision = _utc_datetime(pd.Series([decision_time])).iloc[0]
    else:
        decision = pd.Timestamp(decision_time)
    decision = decision.tz_localize("UTC") if decision.tzinfo is None else decision.tz_convert("UTC")
    result = frame.loc[frame["close_time"] <= decision].copy().reset_index(drop=True)
    if result.empty:
        raise ValueError("no_closed_candles_at_decision_time")
    return result, decision.isoformat()


def calculate_indicators(candles: Iterable[Any], *, decision_time: Any | None = None) -> list[IndicatorResult]:
    """Return 27 values and mark unavailable lookbacks as InsufficientData."""
    frame, _ = _closed(_normalise(candles), decision_time)
    # Let each indicator report InsufficientData independently. A global 1,000-bar
    # gate made weekly and newly listed contracts impossible to inspect.
    close, high, low = frame["close"], frame["high"], frame["low"]
    price = float(close.iloc[-1])
    out: list[IndicatorResult] = []

    def add(
        name: str, group: str, params: dict[str, int], value: Any, status: str,
        formula: str = "",
        components: dict[str, Any] | None = None,
    ) -> None:
        if not formula:
            period = params.get("period")
            if name.startswith("SMA"):
                formula = f"rolling_mean(close,{period})"
            elif name.startswith("EMA"):
                formula = f"EMA(close,{period}); alpha=2/({period}+1)"
            elif name.startswith("HMA"):
                formula = f"WMA(2*WMA(close,{max(1, period // 2)})-WMA(close,{period}),sqrt({period}))"
            else:
                formula = f"standard_{name}_formula; parameters={params}"
        out.append(IndicatorResult(
            name, group, params, formula, _finite(value), status,
            {key: _finite(component) for key, component in (components or {}).items()},
        ))

    for period in MA_PERIODS:
        for prefix, series in (("SMA", _sma(close, period)), ("EMA", _ema(close, period))):
            value = series.iloc[-1]
            number = _finite(value)
            status = "InsufficientData" if number is None else "Buy" if price > number else "Sell"
            add(f"{prefix}{period}", "moving_averages", {"period": period}, value, status)

    rsi = _rsi(close).iloc[-1]
    status = "Neutral" if _finite(rsi) is None and len(close) >= 15 else _zone_direction(rsi, 30, 70)
    add("RSI", "oscillators", {"period": 14}, rsi, status,
        "100 - 100/(1 + EWMGain(14)/EWMLoss(14)); alpha=1/14, adjust=False")

    macd = _ema(close, 12) - _ema(close, 26)
    macd_signal = _ema(macd, 9)
    add("MACD", "oscillators", {"fast": 12, "slow": 26, "signal": 9}, macd.iloc[-1],
        "InsufficientData" if pd.isna(macd_signal.iloc[-1]) else "Buy" if macd.iloc[-1] > macd_signal.iloc[-1] else "Sell",
        "EMA(12) - EMA(26); signal=EMA(MACD,9); status from MACD-signal",
        {"macd": macd.iloc[-1], "signal": macd_signal.iloc[-1], "histogram": macd.iloc[-1] - macd_signal.iloc[-1]})

    rsi_series = _rsi(close)
    stoch_min = rsi_series.rolling(14).min()
    stoch_max = rsi_series.rolling(14).max()
    stoch_range = stoch_max - stoch_min
    stoch_raw = 100 * (rsi_series - stoch_min) / stoch_range.replace(0, np.nan)
    stoch_k = stoch_raw.rolling(3).mean()
    stoch = stoch_k.iloc[-1]
    status = "Neutral" if _finite(stoch) is None and len(close) >= 30 else _zone_direction(stoch, 20, 80)
    add("StochRSI", "oscillators", {"period": 14, "k": 3, "d": 3}, stoch, status,
        "raw %K=100*(RSI14-LLV(RSI14,14))/(HHV(RSI14,14)-LLV); displayed %K=SMA(raw %K,3); auxiliary %D=SMA(%K,3)",
        {"raw_k": stoch_raw.iloc[-1], "k": stoch_k.iloc[-1], "d": stoch_k.rolling(3).mean().iloc[-1]})

    typical = (high + low + close) / 3
    tp_sma = _sma(typical, 20)
    mad = typical.rolling(20).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    cci_series = (typical - tp_sma) / (0.015 * mad.replace(0, np.nan))
    cci = cci_series.iloc[-1]
    status = "Neutral" if _finite(cci) is None and len(close) >= 20 else _zone_direction(cci, -100, 100, midpoint=0.0, midpoint_inclusive=False)
    add("CCI", "oscillators", {"period": 20}, cci, status,
        "(TypicalPrice - SMA(TypicalPrice,20))/(0.015*MeanAbsoluteDeviation(20))")

    hh, ll = high.rolling(14).max(), low.rolling(14).min()
    williams_series = -100 * (hh - close) / (hh - ll).replace(0, np.nan)
    williams = williams_series.iloc[-1]
    status = "Neutral" if _finite(williams) is None and len(close) >= 14 else _zone_direction(williams, -80, -20, midpoint=-50.0, midpoint_inclusive=False)
    add("Williams%R", "oscillators", {"period": 14}, williams, status,
        "-100*(HighestHigh(14)-Close)/(HighestHigh(14)-LowestLow(14))")

    momentum = (close / close.shift(20) * 100).iloc[-1]
    add("Momentum", "oscillators", {"period": 20}, momentum, "InsufficientData" if _finite(momentum) is None else "Buy" if momentum > 100 else "Sell",
        "100 * Close / Close.shift(20); positive vs 100 is upward momentum")

    previous = close.shift(1)
    bp = close - pd.concat([low, previous], axis=1).min(axis=1)
    tr = _tr(high, low, close)
    avgs = [bp.rolling(period).sum() / tr.rolling(period).sum() for period in (7, 14, 28)]
    uo = (100 * (4 * avgs[0] + 2 * avgs[1] + avgs[2]) / 7).iloc[-1]
    status = "Neutral" if _finite(uo) is None and len(close) >= 28 else _zone_direction(uo, 30, 70)
    add("UltimateOscillator", "oscillators", {"p1": 7, "p2": 14, "p3": 28}, uo, status,
        "100*(4*Avg(BP/TR,7)+2*Avg(BP/TR,14)+Avg(BP/TR,28))/7; BP=Close-min(Low,PreviousClose)")

    ao = (_sma((high + low) / 2, 5) - _sma((high + low) / 2, 34)).iloc[-1]
    add("AwesomeOscillator", "oscillators", {"fast": 5, "slow": 34}, ao, _buy_else_sell(ao),
        "SMA((High+Low)/2,5) - SMA((High+Low)/2,34)")

    ppo = 100 * (_ema(close, 12) - _ema(close, 26)) / _ema(close, 26)
    ppo_signal = _ema(ppo, 9)
    ppo_status = "InsufficientData" if pd.isna(ppo_signal.iloc[-1]) else "Buy" if ppo.iloc[-1] > ppo_signal.iloc[-1] else "Sell"
    add("PPO", "oscillators", {"fast": 12, "slow": 26, "signal": 9}, ppo.iloc[-1], ppo_status,
        "PPO=100*(EMA(12)-EMA(26))/EMA(26); signal=EMA(PPO,9); status from PPO-signal",
        {"ppo": ppo.iloc[-1], "signal": ppo_signal.iloc[-1], "histogram": ppo.iloc[-1] - ppo_signal.iloc[-1]})

    for period in (5, 9):
        hma = _hma(close, period).iloc[-1]
        number = _finite(hma)
        status = "InsufficientData" if number is None else "Buy" if price > number else "Sell"
        add(f"HMA{period}", "oscillators", {"period": period}, hma, status)

    adx, plus_di, minus_di = _adx(high, low, close)
    adx_value = _finite(adx.iloc[-1])
    status = "Neutral" if adx_value is None and len(close) >= 27 else "InsufficientData" if adx_value is None else "Neutral" if adx_value < 20 else "Buy" if plus_di.iloc[-1] > minus_di.iloc[-1] else "Sell"
    add("ADX", "oscillators", {"period": 14}, adx.iloc[-1], status,
        "EWM(alpha=1/14, adjust=False) of DX; +DI/-DI use the same EWM smoothing; status direction from +DI vs -DI when ADX>=20",
        {"plus_di": plus_di.iloc[-1], "minus_di": minus_di.iloc[-1]})

    ema13 = _ema(close, 13)
    add("BullPower", "oscillators", {"period": 13}, (high - ema13).iloc[-1], _buy_else_sell((high - ema13).iloc[-1]),
        "High - EMA(Close,13)")
    add("BearPower", "oscillators", {"period": 13}, (low - ema13).iloc[-1], "InsufficientData" if _finite((low - ema13).iloc[-1]) is None else "Sell" if (low - ema13).iloc[-1] < 0 else "Buy",
        "Low - EMA(Close,13)")

    tenkan = (high.rolling(9).max() + low.rolling(9).min()) / 2
    kijun = (high.rolling(26).max() + low.rolling(26).min()) / 2
    # Current visible cloud = spans calculated 26 bars earlier, projected to now.
    span_a, span_b = ((tenkan + kijun) / 2).shift(26), ((high.rolling(52).max() + low.rolling(52).min()) / 2).shift(26)
    cloud = [_finite(span_a.iloc[-1]), _finite(span_b.iloc[-1])]
    if any(value is None for value in cloud):
        status = "InsufficientData"
    elif price > max(cloud):
        status = "Buy"
    elif price < min(cloud):
        status = "Sell"
    else:
        status = "Neutral"
    add("Ichimoku", "oscillators", {"tenkan": 9, "kijun": 26, "senkou_b": 52}, kijun.iloc[-1], status,
        "Tenkan=(HH9+LL9)/2; Kijun=(HH26+LL26)/2; SenkouA=(Tenkan+Kijun)/2 shifted +26; SenkouB=(HH52+LL52)/2 shifted +26; status=Close vs visible cloud",
        {"tenkan": tenkan.iloc[-1], "kijun": kijun.iloc[-1], "senkou_a_visible": span_a.iloc[-1],
         "senkou_b_visible": span_b.iloc[-1], "cloud_top": max(cloud) if all(value is not None for value in cloud) else None,
         "cloud_bottom": min(cloud) if all(value is not None for value in cloud) else None})
    return out



TU_TECHNICAL_PANEL_ORDER = (
    "PPO", "UltimateOscillator", "StochRSI", "MACD", "CCI", "Ichimoku",
    "HMA", "RSI", "Williams%R", "ADX", "AwesomeOscillator", "Momentum", "BullBearPower",
)


def build_tu_panel(results: list[IndicatorResult]) -> dict[str, Any]:
    """Project raw calculations into TU's published 13-row panel inventory.

    The raw Grok-compatible calculations remain untouched. Provider-facing
    statuses use only rules supported by repeated public-panel observations
    or conservative neutral/unverified fallbacks. This is not full calibration.
    """
    by_name = {item.name: item for item in results}

    def row(
        name: str,
        *,
        panel_name: str | None = None,
        status: str | None = None,
        status_provenance: str = "grok_handoff_unverified_against_tu",
    ) -> dict[str, Any]:
        item = by_name[name]
        return {
            "name": panel_name or name,
            "value": item.value,
            "status": item.status if status is None else status,
            "components": dict(item.components or {}),
            "status_provenance": status_provenance,
            "entry_eligible": False,
        }

    moving_averages = [
        row(
            f"{prefix}{period}",
            status_provenance="ma_price_vs_average_direction_spotchecked_36_of_36_5m_not_fully_calibrated",
        )
        for period in MA_PERIODS
        for prefix in ("SMA", "EMA")
    ]
    technical_indicators = [
        row("PPO", status="Unverified", status_provenance="ppo_status_not_calibrated_against_provider"),
        row(
            "UltimateOscillator",
            status=(
                "Neutral"
                if by_name["UltimateOscillator"].value is None
                and by_name["UltimateOscillator"].status == "Neutral"
                else _extreme_only_status(by_name["UltimateOscillator"].value, 30, 70)
            ),
            status_provenance="public_panel_consistent_extreme_only_30_70_not_fully_calibrated",
        ),
        row(
            "StochRSI",
            status="Unverified",
            status_provenance=(
                "public_panel_examples_conflict_on_middle_band_status;"
                "provider_thresholds_and_formula_not_calibrated"
            ),
        ),
        row(
            "MACD",
            status="Unverified",
            status_provenance=(
                "public_examples_match_macd_zero_line_direction;"
                "near_zero_neutral_rule_and_formula_not_calibrated"
            ),
        ),
        row("CCI", status="Unverified", status_provenance="cci_status_mapping_not_resolved"),
        row("Ichimoku", status="Unverified", status_provenance="ichimoku_status_not_calibrated_against_provider"),
        {
            "name": "HMA",
            "value": None,
            "status": "Unverified",
            "components": {
                "hma5": by_name["HMA5"].value,
                "hma9": by_name["HMA9"].value,
            },
            "status_provenance": "hma_composite_status_not_resolved_from_public_panel",
            "entry_eligible": False,
        },
        row(
            "RSI",
            status=(
                "Neutral"
                if by_name["RSI"].value is None and by_name["RSI"].status == "Neutral"
                else _midline_direction(by_name["RSI"].value)
            ),
            status_provenance="public_panel_consistent_50_midline_not_fully_calibrated",
        ),
        row(
            "Williams%R",
            status="Unverified",
            status_provenance="near_threshold_public_snapshot_conflicts_with_simple_extreme_bucket",
        ),
        row(
            "ADX",
            status="Unverified",
            status_provenance=(
                "public_adx_values_and_labels_do_not_expose_di_components;"
                "direction_rule_not_calibrated_against_provider"
            ),
        ),
        row("AwesomeOscillator", status="Unverified", status_provenance="ao_status_mapping_not_resolved"),
        row("Momentum", status="Unverified", status_provenance="momentum_status_mapping_not_resolved"),
        {
            "name": "BullBearPower",
            "value": None,
            "status": "Unverified",
            "components": {
                "bull_power": by_name["BullPower"].value,
                "bear_power": by_name["BearPower"].value,
            },
            "status_provenance": "composite_formula_and_status_not_verified",
            "entry_eligible": False,
        },
    ]
    statuses = [item["status"] for item in technical_indicators]
    ma_statuses = [item["status"] for item in moving_averages]

    def count_votes(vote_statuses: list[str]) -> dict[str, int]:
        return {
            "buy": sum(status in ("Buy", "Oversold") for status in vote_statuses),
            "sell": sum(status in ("Sell", "Overbought") for status in vote_statuses),
            "neutral": sum(status == "Neutral" for status in vote_statuses),
            "unverified": sum(status == "Unverified" for status in vote_statuses),
            "insufficient_data": sum(status == "InsufficientData" for status in vote_statuses),
            "total": len(vote_statuses),
        }

    counts = count_votes(statuses)
    combined_vote_counts = count_votes(ma_statuses + statuses)
    return {
        "moving_averages": moving_averages,
        "technical_indicators": technical_indicators,
        "inventory": {"moving_averages": 12, "technical_indicators": 13},
        "candidate_counts": counts,
        "combined_vote_counts": combined_vote_counts,
        "candidate_buy_share_of_directional": None,
        "status_calibrated": False,
        "entry_eligible": False,
        "blocking_reasons": [
            "TU status thresholds are not fully verified against provider snapshots",
            "PPO, StochRSI, MACD, CCI, Ichimoku, Williams %R, ADX, AO, Momentum, HMA, and BBP remain unverified",
            "Bull Bear Power(13) composite formula/status is not verified",
        ],
    }

def compare_tu_panel_snapshot(
    analysis: dict[str, Any],
    observed_panel: dict[str, Any],
) -> dict[str, Any]:
    """Compare one ASTRA calculation with a manually captured TU panel.

    This reports numeric and status agreement separately. It never changes
    calibration or entry eligibility: a single snapshot is evidence, not
    approval to trade.
    """
    expected_panel = analysis.get("tu_panel")
    if not isinstance(expected_panel, dict):
        raise ValueError("analysis_missing_tu_panel")

    groups = ("moving_averages", "technical_indicators")
    comparisons: dict[str, Any] = {}
    totals = {
        "matched_rows": 0,
        "expected_rows": 0,
        "observed_rows": 0,
        "missing_rows": 0,
        "unknown_rows": 0,
        "status_comparable": 0,
        "status_matches": 0,
        "numeric_comparable": 0,
        "absolute_error_sum": 0.0,
        "absolute_percent_error_sum": 0.0,
        "percent_error_count": 0,
    }

    for group in groups:
        expected_rows = expected_panel.get(group) or []
        observed_rows = observed_panel.get(group) or []
        expected_by_name = {row.get("name"): row for row in expected_rows}
        if len(expected_by_name) != len(expected_rows):
            raise ValueError(f"duplicate_expected_row_name:{group}")
        observed_names = [row.get("name") for row in observed_rows]
        if len(set(observed_names)) != len(observed_names):
            raise ValueError(f"duplicate_observed_row_name:{group}")
        totals["expected_rows"] += len(expected_rows)
        totals["observed_rows"] += len(observed_rows)

        rows: list[dict[str, Any]] = []
        group_unknown_rows = 0
        group_status_matches = 0
        group_status_comparable = 0
        group_numeric_errors: list[float] = []
        group_percent_errors: list[float] = []
        for observed in observed_rows:
            name = observed.get("name")
            expected = expected_by_name.get(name)
            if expected is None:
                rows.append({"name": name, "matched": False, "reason": "unknown_row"})
                group_unknown_rows += 1
                continue

            expected_value = _finite(expected.get("value"))
            observed_value = _finite(observed.get("value"))
            expected_status = expected.get("status")
            observed_status = observed.get("status")
            status_comparable = (
                isinstance(expected_status, str)
                and isinstance(observed_status, str)
                and expected_status not in ("Unverified", "InsufficientData")
                and observed_status not in ("Unverified", "InsufficientData")
            )
            status_match = (
                expected_status == observed_status if status_comparable else None
            )
            absolute_error = (
                abs(expected_value - observed_value)
                if expected_value is not None and observed_value is not None
                else None
            )
            percent_error = (
                absolute_error / abs(observed_value) * 100
                if absolute_error is not None and observed_value not in (None, 0.0)
                else None
            )
            rows.append({
                "name": name,
                "matched": True,
                "expected_value": expected_value,
                "observed_value": observed_value,
                "absolute_error": absolute_error,
                "absolute_percent_error": percent_error,
                "expected_status": expected_status,
                "observed_status": observed_status,
                "status_comparable": status_comparable,
                "status_match": status_match,
            })
            totals["matched_rows"] += 1
            if status_comparable:
                totals["status_comparable"] += 1
                group_status_comparable += 1
                if status_match:
                    totals["status_matches"] += 1
                    group_status_matches += 1
            if absolute_error is not None:
                totals["numeric_comparable"] += 1
                totals["absolute_error_sum"] += absolute_error
                group_numeric_errors.append(absolute_error)
            if percent_error is not None:
                totals["percent_error_count"] += 1
                totals["absolute_percent_error_sum"] += percent_error
                group_percent_errors.append(percent_error)

        missing_names = [
            name for name in expected_by_name if name not in observed_names
        ]
        for name in missing_names:
            rows.append({"name": name, "matched": False, "reason": "missing_observation"})
        missing_count = len(missing_names)
        matched_count = sum(row["matched"] for row in rows)
        totals["missing_rows"] += missing_count
        totals["unknown_rows"] += group_unknown_rows

        comparisons[group] = {
            "rows": rows,
            "expected_rows": len(expected_rows),
            "observed_rows": len(observed_rows),
            "matched_rows": matched_count,
            "missing_rows": missing_count,
            "unknown_rows": group_unknown_rows,
            "row_coverage_rate": (
                matched_count / len(expected_rows) if expected_rows else None
            ),
            "status_comparable": group_status_comparable,
            "status_matches": group_status_matches,
            "status_match_rate": (
                group_status_matches / group_status_comparable
                if group_status_comparable else None
            ),
            "numeric_comparable": len(group_numeric_errors),
            "mean_absolute_error": (
                sum(group_numeric_errors) / len(group_numeric_errors)
                if group_numeric_errors else None
            ),
            "mean_absolute_percent_error": (
                sum(group_percent_errors) / len(group_percent_errors)
                if group_percent_errors else None
            ),
        }

    return {
        "symbol": analysis.get("symbol"),
        "timeframe": analysis.get("timeframe"),
        "expected_exchange": (analysis.get("manifest") or {}).get("exchange"),
        "observed_source": observed_panel.get("source"),
        "observed_time_utc": observed_panel.get("observed_time_utc"),
        "groups": comparisons,
        "totals": {
            **totals,
            "row_coverage_rate": (
                totals["matched_rows"] / totals["expected_rows"]
                if totals["expected_rows"] else None
            ),
            "status_match_rate": (
                totals["status_matches"] / totals["status_comparable"]
                if totals["status_comparable"] else None
            ),
            "mean_absolute_error": (
                totals["absolute_error_sum"] / totals["numeric_comparable"]
                if totals["numeric_comparable"] else None
            ),
            "mean_absolute_percent_error": (
                totals["absolute_percent_error_sum"] / totals["percent_error_count"]
                if totals["percent_error_count"] else None
            ),
        },
        "calibration_changed": False,
        "entry_eligible": False,
        "warning": "single_snapshot_comparison_is_not_provider_calibration",
    }


def _canonical_asset(symbol: Any) -> str | None:
    """Return a base-asset key for common exchange/provider symbol formats."""
    if not isinstance(symbol, str) or not symbol.strip():
        return None
    compact = "".join(character for character in symbol.upper() if character.isalnum())
    for quote in ("USDT", "USDC", "BUSD", "USD"):
        if compact.endswith(quote) and len(compact) > len(quote):
            return compact[:-len(quote)]
    return compact or None


def _utc_iso_timestamp(value: Any) -> str | None:
    """Normalize an explicit timestamp to UTC; never infer missing alignment."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        timestamp = pd.Timestamp(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(timestamp) or timestamp.tzinfo is None:
        # A naive timestamp has no proven timezone. Treating it as UTC would
        # silently turn an unknown local/provider time into false alignment.
        return None
    return timestamp.tz_convert("UTC").isoformat()


def aggregate_tu_panel_snapshots(
    pairs: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate only caller-verified aligned panel comparisons.

    Set observed_panel["alignment_verified"] only when the capture includes
    explicit `symbol`, `timeframe`, and `last_closed_candle_time_utc` fields.
    The aggregator independently checks the base asset (so BTC/USD and
    BTC-USDT can match), exact timeframe, and exact UTC last-closed candle time.
    Missing or mismatched metadata raises an error instead of trusting a caller
    boolean. Unverified pairs remain visible in comparisons but are excluded
    from metrics.
    """
    samples = list(pairs)
    if not samples:
        raise ValueError("empty_snapshot_batch")
    aggregate: dict[str, dict[str, dict[str, Any]]] = {
        group: {} for group in ("moving_averages", "technical_indicators")
    }
    source_counts: dict[str, int] = {}
    timeframe_counts: dict[str, int] = {}
    symbol_counts: dict[str, int] = {}
    reports: list[dict[str, Any]] = []
    included_pair_count = 0
    excluded_unaligned_pair_count = 0
    for index, pair in enumerate(samples):
        if not isinstance(pair, dict):
            raise ValueError(f"invalid_snapshot_pair:{index}")
        analysis, observed = pair.get("analysis"), pair.get("observed_panel")
        if not isinstance(analysis, dict) or not isinstance(observed, dict):
            raise ValueError(f"invalid_snapshot_pair:{index}")
        report = compare_tu_panel_snapshot(analysis, observed)
        alignment_requested = observed.get("alignment_verified") is True
        alignment_validation = {
            "requested": alignment_requested,
            "verified": False,
            "checks": {},
        }
        if alignment_requested:
            manifest = analysis.get("manifest") or {}
            expected_symbol = _canonical_asset(analysis.get("symbol"))
            observed_symbol = _canonical_asset(observed.get("symbol"))
            expected_timeframe = analysis.get("timeframe")
            observed_timeframe = observed.get("timeframe")
            expected_close = _utc_iso_timestamp(manifest.get("last_closed_candle_time_utc"))
            observed_close = _utc_iso_timestamp(observed.get("last_closed_candle_time_utc"))
            required = {
                "symbol": (expected_symbol, observed_symbol),
                "timeframe": (expected_timeframe, observed_timeframe),
                "last_closed_candle_time_utc": (expected_close, observed_close),
            }
            missing = [
                key for key, (expected, actual) in required.items()
                if expected is None or actual is None
            ]
            if missing:
                raise ValueError(
                    f"alignment_metadata_missing:{index}:{','.join(missing)}"
                )
            mismatches = [
                key for key, (expected, actual) in required.items()
                if expected != actual
            ]
            alignment_validation["checks"] = {
                key: {"expected": expected, "observed": actual, "matched": expected == actual}
                for key, (expected, actual) in required.items()
            }
            if mismatches:
                raise ValueError(
                    f"alignment_metadata_mismatch:{index}:{','.join(mismatches)}"
                )
            alignment_validation["verified"] = True
        report["alignment_validation"] = alignment_validation
        report["alignment_verified"] = alignment_validation["verified"]
        reports.append(report)
        if not report["alignment_verified"]:
            excluded_unaligned_pair_count += 1
            continue
        included_pair_count += 1
        symbol = str(report.get("symbol") or "unknown")
        timeframe = str(report.get("timeframe") or "unknown")
        source = str(report.get("observed_source") or "unknown")
        for counts, key in (
            (symbol_counts, symbol), (timeframe_counts, timeframe),
            (source_counts, source),
        ):
            counts[key] = counts.get(key, 0) + 1
        for group, result in report["groups"].items():
            for row in result["rows"]:
                if not row.get("matched"):
                    continue
                name = str(row["name"])
                stats = aggregate[group].setdefault(name, {
                    "samples": 0, "numeric_samples": 0, "status_samples": 0,
                    "status_matches": 0, "absolute_error_sum": 0.0,
                    "absolute_percent_error_sum": 0.0, "percent_error_samples": 0,
                    "symbols": {}, "timeframes": {}, "sources": {},
                    "by_symbol_timeframe": {},
                })
                stats["samples"] += 1
                for field, key in (
                    ("symbols", symbol), ("timeframes", timeframe), ("sources", source),
                ):
                    stats[field][key] = stats[field].get(key, 0) + 1
                bucket = stats["by_symbol_timeframe"].setdefault(
                    f"{symbol}|{timeframe}",
                    {
                        "symbol": symbol, "timeframe": timeframe, "samples": 0,
                        "numeric_samples": 0, "absolute_error_sum": 0.0,
                        "status_samples": 0, "status_matches": 0,
                        "percent_error_samples": 0, "absolute_percent_error_sum": 0.0,
                    },
                )
                bucket["samples"] += 1
                if row.get("status_comparable"):
                    stats["status_samples"] += 1
                    stats["status_matches"] += int(row.get("status_match") is True)
                    bucket["status_samples"] += 1
                    bucket["status_matches"] += int(row.get("status_match") is True)
                if row.get("absolute_error") is not None:
                    stats["numeric_samples"] += 1
                    stats["absolute_error_sum"] += row["absolute_error"]
                    bucket["numeric_samples"] += 1
                    bucket["absolute_error_sum"] += row["absolute_error"]
                if row.get("absolute_percent_error") is not None:
                    stats["percent_error_samples"] += 1
                    stats["absolute_percent_error_sum"] += row["absolute_percent_error"]
                    bucket["percent_error_samples"] += 1
                    bucket["absolute_percent_error_sum"] += row["absolute_percent_error"]
    indicators: dict[str, dict[str, dict[str, Any]]] = {}
    for group, rows in aggregate.items():
        indicators[group] = {}
        for name, stats in rows.items():
            by_symbol_timeframe = {}
            for key, bucket in stats["by_symbol_timeframe"].items():
                by_symbol_timeframe[key] = {
                    **bucket,
                    "mean_absolute_error": (
                        bucket["absolute_error_sum"] / bucket["numeric_samples"]
                        if bucket["numeric_samples"] else None
                    ),
                    "status_match_rate": (
                        bucket["status_matches"] / bucket["status_samples"]
                        if bucket["status_samples"] else None
                    ),
                    "mean_absolute_percent_error": (
                        bucket["absolute_percent_error_sum"] / bucket["percent_error_samples"]
                        if bucket["percent_error_samples"] else None
                    ),
                }
            indicators[group][name] = {
                **stats,
                "by_symbol_timeframe": by_symbol_timeframe,
                "mean_absolute_error": (
                    stats["absolute_error_sum"] / stats["numeric_samples"]
                    if stats["numeric_samples"] else None
                ),
                "status_match_rate": (
                    stats["status_matches"] / stats["status_samples"]
                    if stats["status_samples"] else None
                ),
                "mean_absolute_percent_error": (
                    stats["absolute_percent_error_sum"] / stats["percent_error_samples"]
                    if stats["percent_error_samples"] else None
                ),
            }
    return {
        "pair_count": len(samples),
        "included_pair_count": included_pair_count,
        "excluded_unaligned_pair_count": excluded_unaligned_pair_count,
        "symbols": symbol_counts,
        "timeframes": timeframe_counts, "sources": source_counts,
        "indicators": indicators, "comparisons": reports,
        "calibration_changed": False, "entry_eligible": False,
        "warning": (
            "only_explicitly_alignment_verified_pairs_are_aggregated;"
            "batch_comparison_is_evidence_only_not_provider_calibration"
        ),
    }


def evaluate_tu_timeframe_agreement(
    snapshot_30m: dict[str, Any],
    snapshot_1h: dict[str, Any],
    *,
    threshold: float = 0.62,
) -> dict[str, Any]:
    """Research-only 30m/1h gate using all votes, including Neutral, in the denominator."""
    if not 0 < threshold <= 1:
        raise ValueError("threshold_must_be_between_zero_and_one")

    def direction(
        snapshot: dict[str, Any],
    ) -> tuple[str | None, float | None, float | None, str | None]:
        if snapshot.get("status_calibrated") is not True or snapshot.get("entry_eligible") is not True:
            return None, None, None, "provider_panel_not_calibrated"
        counts = snapshot.get("combined_vote_counts") or {}
        required = ("buy", "sell", "neutral", "unverified", "insufficient_data", "total")
        if any(type(counts.get(key)) is not int for key in required):
            raise ValueError("invalid_candidate_vote_counts")
        values = [counts[key] for key in required]
        if any(value < 0 for value in values):
            raise ValueError("negative_candidate_vote_count")
        buy, sell, neutral = counts["buy"], counts["sell"], counts["neutral"]
        total = buy + sell + neutral + counts["unverified"] + counts["insufficient_data"]
        if counts["total"] != total or total != 25:
            return None, None, None, "incomplete_25_vote_inventory"
        if counts["unverified"] or counts["insufficient_data"]:
            return None, None, None, "incomplete_indicator_panel"
        if buy + sell + neutral <= 0:
            return None, None, None, "no_votes"
        directional_total = buy + sell
        strict_buy_share = buy / total
        strict_sell_share = sell / total
        directional_buy_share = buy / directional_total if directional_total else 0.0
        directional_sell_share = sell / directional_total if directional_total else 0.0
        if strict_buy_share >= threshold:
            return "Buy", strict_buy_share, directional_buy_share, None
        if strict_sell_share >= threshold:
            return "Sell", strict_sell_share, directional_sell_share, None
        return None, max(strict_buy_share, strict_sell_share), max(
            directional_buy_share, directional_sell_share
        ), "strict_vote_share_below_threshold"

    d30, s30, directional30, e30 = direction(snapshot_30m)
    d1h, s1h, directional1h, e1h = direction(snapshot_1h)
    eligible = d30 is not None and d30 == d1h
    return {
        "eligible": eligible,
        "direction": d30 if eligible else None,
        "threshold": threshold,
        "timeframes": {
            "30m": {
                "direction": d30,
                "strict_share": s30,
                "directional_share": directional30,
                "blocking_reason": e30,
            },
            "1h": {
                "direction": d1h,
                "strict_share": s1h,
                "directional_share": directional1h,
                "blocking_reason": e1h,
            },
        },
        "blocking_reason": None if eligible else (
            "timeframe_directions_do_not_agree" if d30 and d1h and d30 != d1h
            else "one_or_both_timeframes_not_eligible"
        ),
        "research_only": True,
    }


def summarise(results: list[IndicatorResult]) -> dict[str, Any]:
    """Transparent count hypothesis, explicitly not the official TU forecast."""
    def count(group: str) -> dict[str, int]:
        statuses = [item.status for item in results if item.group == group]
        return {
            "buy": sum(s == "Buy" for s in statuses), "sell": sum(s == "Sell" for s in statuses),
            "neutral": sum(s == "Neutral" for s in statuses), "overbought": sum(s == "Overbought" for s in statuses),
            "oversold": sum(s == "Oversold" for s in statuses),
            "insufficient_data": sum(s == "InsufficientData" for s in statuses), "total": len(statuses),
        }
    ma, osc = count("moving_averages"), count("oscillators")
    provider_counts = {
        "moving_averages": {
            "buy": ma["buy"] + ma["oversold"], "neutral": ma["neutral"],
            "sell": ma["sell"] + ma["overbought"],
        },
        "indicators": {
            "buy": osc["buy"] + osc["oversold"], "neutral": osc["neutral"],
            "sell": osc["sell"] + osc["overbought"],
        },
    }
    return {"moving_averages": ma, "technical_indicators": osc,
            "provider_comparable_counts": provider_counts,
            "aggregation": "not_calculated_correlated_indicators_are_not_independent_votes",
            "is_official_tu_formula": False}


def analyse(candles: Iterable[Any], *, symbol: str, timeframe: str, decision_time: Any | None = None) -> dict[str, Any]:
    rows = list(candles)
    frame, decision = _closed(_normalise(rows, default_timeframe=timeframe), decision_time)
    results = calculate_indicators(frame.to_dict("records"))
    # Include candle identity as well as prices: identical OHLCV values at
    # different timestamps are different market snapshots.
    csv = frame[["timestamp", "close_time", "open", "high", "low", "close", "volume"]].to_csv(index=False).encode()
    return {
        "symbol": symbol, "timeframe": timeframe, "indicators": [item.to_dict() for item in results],
        "summary": summarise(results),
        "tu_panel": build_tu_panel(results),
        "manifest": {"exchange": "BingX", "market": "USDT-M Perpetual", "symbol": symbol, "timeframe": timeframe,
                     "closed_candle_count": len(frame), "decision_time_utc": decision,
                     "last_closed_candle_time_utc": frame["close_time"].iloc[-1].isoformat(),
                     "sha256": hashlib.sha256(csv).hexdigest(),
                     "ema200_full_warmup_bars": EMA200_FULL_WARMUP_CANDLES,
                     "ema200_full_warmup_complete": len(frame) >= EMA200_FULL_WARMUP_CANDLES},
    }
