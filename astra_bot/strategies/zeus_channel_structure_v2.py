"""Research-only channel geometry using alternating candle-body touches.

This module is deliberately not wired into the live signal path. It provides a
separate detector for historical comparison against the current parallel-wick
proxy. The supplied candle history is scanned without a fixed bar lookback.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any, Sequence


@dataclass(frozen=True)
class ChannelTouch:
    index: int
    side: str
    price: float


@dataclass(frozen=True)
class AlternatingBodyChannel:
    upper: float
    lower: float
    upper_slope: float
    lower_slope: float
    width_pct: float
    atr: float
    touches: tuple[ChannelTouch, ...]

    @property
    def touch_sequence(self) -> str:
        return "-".join(touch.side for touch in self.touches)


def _value(candle: Any, key: str) -> float:
    raw = candle.get(key) if isinstance(candle, dict) else getattr(candle, key, None)
    value = float(raw)
    if not isfinite(value):
        raise ValueError(f"non-finite candle {key}")
    return value


def _fit_line(points: Sequence[ChannelTouch]) -> tuple[float, float] | None:
    if len(points) < 2:
        return None
    mean_x = sum(point.index for point in points) / len(points)
    mean_y = sum(point.price for point in points) / len(points)
    denominator = sum((point.index - mean_x) ** 2 for point in points)
    if denominator <= 0:
        return None
    slope = sum(
        (point.index - mean_x) * (point.price - mean_y) for point in points
    ) / denominator
    return slope, mean_y - slope * mean_x


def _atr14(candles: Sequence[Any]) -> float:
    if len(candles) < 2:
        return 0.0
    start = max(1, len(candles) - 14)
    true_ranges = []
    for index in range(start, len(candles)):
        previous_close = _value(candles[index - 1], "close")
        high = _value(candles[index], "high")
        low = _value(candles[index], "low")
        true_ranges.append(
            max(high - low, abs(high - previous_close), abs(low - previous_close))
        )
    return sum(true_ranges) / len(true_ranges) if true_ranges else 0.0


def detect_alternating_body_channel(
    candles: Sequence[Any],
    *,
    min_touches: int = 4,
    pivot_radius: int = 2,
    touch_atr_mult: float = 0.35,
) -> AlternatingBodyChannel | None:
    """Detect independently sloped channel lines from alternating body pivots.

    Pivot points use candle bodies (max(open, close) for upper touches and
    min(open, close) for lower touches). A pivot is only considered after
    pivot_radius later candles have closed. Consecutive same-side pivots
    collapse to the more extreme point, leaving a strictly alternating
    sequence. The last min_touches confirmed points are fitted separately,
    so the two boundary slopes are not forced to be parallel.

    The detector scans the full supplied history; it does not impose a fixed
    lookback in bars. Near-misses and wick-only overshoots are tolerated through
    the ATR-scaled residual allowance because the fitted geometry is based on
    candle bodies rather than wick extremes.
    """
    if min_touches < 4:
        raise ValueError("min_touches must be at least 4 for independent lines")
    if pivot_radius < 1:
        raise ValueError("pivot_radius must be positive")
    if not isfinite(touch_atr_mult) or touch_atr_mult <= 0:
        raise ValueError("touch_atr_mult must be finite and positive")
    if len(candles) < 2 * pivot_radius + min_touches + 1:
        return None

    body_highs = []
    body_lows = []
    for candle in candles:
        opening = _value(candle, "open")
        closing = _value(candle, "close")
        body_highs.append(max(opening, closing))
        body_lows.append(min(opening, closing))

    events: list[ChannelTouch] = []
    last_confirmed = len(candles) - pivot_radius
    for index in range(pivot_radius, last_confirmed):
        neighbors = [
            offset
            for offset in range(index - pivot_radius, index + pivot_radius + 1)
            if offset != index
        ]
        left = range(index - pivot_radius, index)
        right = range(index + 1, index + pivot_radius + 1)
        left_highs = [body_highs[offset] for offset in left]
        right_highs = [body_highs[offset] for offset in right]
        left_lows = [body_lows[offset] for offset in left]
        right_lows = [body_lows[offset] for offset in right]
        high = body_highs[index]
        low = body_lows[index]
        is_high = (
            high >= max(left_highs)
            and high >= max(right_highs)
            and high > min(left_highs)
            and high > min(right_highs)
        )
        is_low = (
            low <= min(left_lows)
            and low <= min(right_lows)
            and low < max(left_lows)
            and low < max(right_lows)
        )
        if is_high == is_low:
            continue
        touch = ChannelTouch(index, "H" if is_high else "L", high if is_high else low)
        if events and events[-1].side == touch.side:
            previous = events[-1]
            more_extreme = (
                touch.price > previous.price
                if touch.side == "H"
                else touch.price < previous.price
            )
            if more_extreme:
                events[-1] = touch
        else:
            events.append(touch)

    touches = tuple(events[-min_touches:])
    if len(touches) < min_touches:
        return None
    upper_points = tuple(point for point in touches if point.side == "H")
    lower_points = tuple(point for point in touches if point.side == "L")
    upper_line = _fit_line(upper_points)
    lower_line = _fit_line(lower_points)
    if upper_line is None or lower_line is None:
        return None

    upper_slope, upper_intercept = upper_line
    lower_slope, lower_intercept = lower_line
    current_index = len(candles) - 1
    upper = upper_intercept + upper_slope * current_index
    lower = lower_intercept + lower_slope * current_index
    atr = _atr14(candles)
    if atr <= 0 or upper <= lower or lower <= 0:
        return None

    if any(
        abs(point.price - (upper_intercept + upper_slope * point.index))
        > touch_atr_mult * atr
        for point in upper_points
    ):
        return None
    if any(
        abs(point.price - (lower_intercept + lower_slope * point.index))
        > touch_atr_mult * atr
        for point in lower_points
    ):
        return None

    first_index = touches[0].index
    span = current_index - first_index
    steps = min(20, max(1, span))
    for step in range(steps + 1):
        index = first_index + span * step / steps
        if upper_intercept + upper_slope * index <= lower_intercept + lower_slope * index:
            return None

    midpoint = (upper + lower) / 2
    if midpoint <= 0:
        return None
    return AlternatingBodyChannel(
        upper=upper,
        lower=lower,
        upper_slope=upper_slope,
        lower_slope=lower_slope,
        width_pct=(upper - lower) / midpoint,
        atr=atr,
        touches=touches,
    )
