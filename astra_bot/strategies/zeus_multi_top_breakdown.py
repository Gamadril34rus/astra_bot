"""Zeus multi-top / multi-bottom breakdown (owner 30.10).

Catch continuation dumps/pumps after 2-3 swing extremes - the gap that
missed BTC 29.10 19:00->30.10 04:00 (~5.5k drop) after flat highs near 81.9k.

Pure functions for live_arm_feed. No exchange IO. Short primary; long symmetric.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

Side = Literal["long", "short"]


@dataclass(frozen=True)
class BreakdownSignal:
    side: Side
    entry: float
    stop: float
    take_profit: float
    confidence: float
    neckline: float
    n_tops: int
    bar_index: int
    meta: dict[str, Any]


def _swing_highs(highs: Sequence[float], radius: int = 2) -> list[int]:
    out: list[int] = []
    n = len(highs)
    for i in range(radius, n - radius):
        h = highs[i]
        if all(h >= highs[j] for j in range(i - radius, i + radius + 1)):
            out.append(i)
    return out


def _swing_lows(lows: Sequence[float], radius: int = 2) -> list[int]:
    out: list[int] = []
    n = len(lows)
    for i in range(radius, n - radius):
        lo = lows[i]
        if all(lo <= lows[j] for j in range(i - radius, i + radius + 1)):
            out.append(i)
    return out


def detect_multi_top_breakdown(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    *,
    min_tops: int = 2,
    max_tops: int = 3,
    radius: int = 2,
    tops_flat_pct: float = 0.015,
    min_break_pct: float = 0.001,
    stop_buffer_pct: float = 0.002,
    tp1_rr: float = 0.6,
    require_close_break: bool = True,
    entry_price: float | None = None,
) -> BreakdownSignal | None:
    """Short after 2-3 flat swing highs + close below neckline.

    tops_flat_pct: max(max_top - min_top) / mid_top -- flat shelf of tops.
    Neckline: min low from first to last top inclusive.
    """
    n = len(closes)
    if n < radius * 2 + 10 or min_tops < 2:
        return None
    swings = _swing_highs(highs, radius=radius)
    if len(swings) < min_tops:
        return None
    i = n - 1
    swings = [s for s in swings if s <= i - radius]
    if len(swings) < min_tops:
        return None
    close = float(closes[i])
    low = float(lows[i])
    # Prefer more tops when flat; else fall back to fewer (2) so a third
    # non-flat swing does not kill a valid 2-top shelf (owner continuation).
    for n_use in range(min(max_tops, len(swings)), min_tops - 1, -1):
        use = swings[-n_use:]
        top_px = [float(highs[s]) for s in use]
        mid = sum(top_px) / len(top_px)
        if mid <= 0:
            continue
        if (max(top_px) - min(top_px)) / mid > tops_flat_pct:
            continue
        neck = min(float(lows[j]) for j in range(use[0], use[-1] + 1))
        broke = close < neck * (1.0 - min_break_pct)
        if not require_close_break:
            broke = broke or low < neck * (1.0 - min_break_pct)
        if not broke:
            continue
        if i >= 1 and float(closes[i - 1]) < neck:
            continue
        entry = float(entry_price) if entry_price is not None and float(entry_price) > 0 else close
        if entry >= neck:
            continue
        stop = max(top_px) * (1.0 + stop_buffer_pct)
        risk = stop - entry
        if risk <= 0:
            continue
        tp = entry - risk * tp1_rr
        conf = min(0.55 + 0.08 * (len(use) - 2) + 0.05, 0.85)
        return BreakdownSignal(
            side="short",
            entry=entry,
            stop=stop,
            take_profit=tp,
            confidence=conf,
            neckline=neck,
            n_tops=len(use),
            bar_index=i,
            meta={
                "tops": top_px,
                "top_idx": list(use),
                "pattern": "multi_top_breakdown",
                "tp1_rr": tp1_rr,
            },
        )
    return None


def detect_multi_bottom_breakout(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    *,
    min_bottoms: int = 2,
    max_bottoms: int = 3,
    radius: int = 2,
    bottoms_flat_pct: float = 0.015,
    min_break_pct: float = 0.001,
    stop_buffer_pct: float = 0.002,
    tp1_rr: float = 0.6,
    require_close_break: bool = True,
    entry_price: float | None = None,
) -> BreakdownSignal | None:
    """Long mirror: 2-3 flat swing lows + close above neckline."""
    n = len(closes)
    if n < radius * 2 + 10 or min_bottoms < 2:
        return None
    swings = _swing_lows(lows, radius=radius)
    i = n - 1
    swings = [s for s in swings if s <= i - radius]
    if len(swings) < min_bottoms:
        return None
    close = float(closes[i])
    high = float(highs[i])
    for n_use in range(min(max_bottoms, len(swings)), min_bottoms - 1, -1):
        use = swings[-n_use:]
        bot_px = [float(lows[s]) for s in use]
        mid = sum(bot_px) / len(bot_px)
        if mid <= 0:
            continue
        if (max(bot_px) - min(bot_px)) / mid > bottoms_flat_pct:
            continue
        neck = max(float(highs[j]) for j in range(use[0], use[-1] + 1))
        broke = close > neck * (1.0 + min_break_pct)
        if not require_close_break:
            broke = broke or high > neck * (1.0 + min_break_pct)
        if not broke:
            continue
        if i >= 1 and float(closes[i - 1]) > neck:
            continue
        entry = float(entry_price) if entry_price is not None and float(entry_price) > 0 else close
        if entry <= neck:
            continue
        stop = min(bot_px) * (1.0 - stop_buffer_pct)
        risk = entry - stop
        if risk <= 0:
            continue
        tp = entry + risk * tp1_rr
        conf = min(0.55 + 0.08 * (len(use) - 2) + 0.05, 0.85)
        return BreakdownSignal(
            side="long",
            entry=entry,
            stop=stop,
            take_profit=tp,
            confidence=conf,
            neckline=neck,
            n_tops=len(use),
            bar_index=i,
            meta={
                "bottoms": bot_px,
                "bottom_idx": list(use),
                "pattern": "multi_bottom_breakout",
                "tp1_rr": tp1_rr,
            },
        )
    return None



def confirm_breakout_retest(
    candles: Sequence[Any],
    *,
    side: str,
    neckline: float,
    breakout_close_time_ms: int,
    entry_price: float,
    min_break_pct: float = 0.001,
    retest_floor_pct: float = 0.002,
    retest_atr_mult: float = 0.15,
    max_chase_atr: float = 0.75,
) -> dict[str, float | int | str] | None:
    """Confirm a closed 1h retest after a 4h neckline break.

    The caller must pass CLOSED 1h candles only. A short retest must wick
    back to the neckline and close below it; long is the symmetric case.
    Entries too far from the neckline are rejected rather than chased.
    """
    import math

    if side not in {"long", "short"} or not math.isfinite(neckline) or neckline <= 0:
        return None
    if not math.isfinite(entry_price) or entry_price <= 0 or len(candles) < 22:
        return None

    def value(candle: Any, key: str) -> float:
        raw = candle.get(key) if isinstance(candle, dict) else getattr(candle, key, None)
        try:
            return float(raw)
        except (TypeError, ValueError):
            return 0.0

    def timestamp_ms(candle: Any) -> int:
        raw = int(value(candle, "open_time") or value(candle, "timestamp") or 0)
        return raw * 1000 if 0 < raw < 10_000_000_000 else raw

    last = candles[-1]
    bar_ts = timestamp_ms(last)
    if bar_ts < int(breakout_close_time_ms):
        return None

    highs = [value(c, "high") for c in candles]
    lows = [value(c, "low") for c in candles]
    closes = [value(c, "close") for c in candles]
    if any(v <= 0 for v in highs[-21:] + lows[-15:] + closes[-21:]):
        return None

    true_ranges = []
    for i in range(max(1, len(candles) - 14), len(candles)):
        true_ranges.append(
            max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        )
    atr = sum(true_ranges) / len(true_ranges) if true_ranges else 0.0
    if atr <= 0:
        return None

    def ema(values: list[float], period: int) -> float:
        alpha = 2.0 / (period + 1.0)
        result = values[0]
        for item in values[1:]:
            result = alpha * item + (1.0 - alpha) * result
        return result

    ema_fast = ema(closes[-21:], 8)
    ema_slow = ema(closes[-21:], 21)
    trend_bias = "up" if ema_fast > ema_slow else "down" if ema_fast < ema_slow else "flat"
    if (side == "short" and trend_bias != "down") or (
        side == "long" and trend_bias != "up"
    ):
        return None

    tolerance = max(neckline * retest_floor_pct, atr * retest_atr_mult)
    max_chase = max(neckline * 0.004, atr * max_chase_atr)
    # The current bar must be the FIRST post-break retest, not a later revisit.
    for prior in candles[:-1]:
        if timestamp_ms(prior) < int(breakout_close_time_ms):
            continue
        prior_hi = value(prior, "high")
        prior_lo = value(prior, "low")
        prior_close = value(prior, "close")
        if side == "short":
            if prior_hi >= neckline - tolerance or prior_close >= neckline:
                return None
        elif prior_lo <= neckline + tolerance or prior_close <= neckline:
            return None

    hi, lo, close = highs[-1], lows[-1], closes[-1]

    if side == "short":
        touched = neckline - tolerance <= hi <= neckline + tolerance
        rejected = close < neckline * (1.0 - min_break_pct * 0.25)
        near_entry = entry_price < neckline and neckline - entry_price <= max_chase
        extreme = hi
    else:
        touched = neckline - tolerance <= lo <= neckline + tolerance
        rejected = close > neckline * (1.0 + min_break_pct * 0.25)
        near_entry = entry_price > neckline and entry_price - neckline <= max_chase
        extreme = lo

    if not (touched and rejected and near_entry):
        return None
    return {
        "bar_ts": bar_ts,
        "atr": atr,
        "tolerance": tolerance,
        "retest_extreme": extreme,
        "retest_close": close,
        "ema_fast": ema_fast,
        "ema_slow": ema_slow,
        "trend_bias": trend_bias,
    }


def detect_breakdown_from_ohlc(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    **kwargs: Any,
) -> BreakdownSignal | None:
    """Prefer short multi-top; else long multi-bottom."""
    s = detect_multi_top_breakdown(highs, lows, closes, **kwargs)
    if s is not None:
        return s
    return detect_multi_bottom_breakout(highs, lows, closes, **kwargs)


def series_from_candles(candles: Sequence[Any]) -> tuple[list[float], list[float], list[float]]:
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    for c in candles:
        if isinstance(c, dict):
            highs.append(float(c["high"]))
            lows.append(float(c["low"]))
            closes.append(float(c["close"]))
        else:
            highs.append(float(c.high))
            lows.append(float(c.low))
            closes.append(float(c.close))
    return highs, lows, closes
