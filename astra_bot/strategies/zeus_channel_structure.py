"""Shadow-only channel geometry using independent, alternating boundaries.

This is a research candidate, not an order-producing strategy. It scans every
closed candle supplied by the caller (no fixed 48-bar window), fits upper and
lower boundaries independently, and requires alternating swing touches.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from statistics import median
from typing import Any


@dataclass(frozen=True)
class ChannelStructure:
    accepted: bool
    reason: str
    upper_slope: float = 0.0
    lower_slope: float = 0.0
    upper_intercept: float = 0.0
    lower_intercept: float = 0.0
    upper_touches: int = 0
    lower_touches: int = 0
    upper_probes: int = 0
    lower_probes: int = 0
    alternating_touches: int = 0
    touch_sequence: tuple[str, ...] = ()
    width_pct: float = 0.0
    price_position: float | None = None
    bars: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "reason": self.reason,
            "upper_slope": round(self.upper_slope, 10),
            "lower_slope": round(self.lower_slope, 10),
            "upper_intercept": round(self.upper_intercept, 8),
            "lower_intercept": round(self.lower_intercept, 8),
            "upper_touches": self.upper_touches,
            "lower_touches": self.lower_touches,
            "upper_probes": self.upper_probes,
            "lower_probes": self.lower_probes,
            "alternating_touches": self.alternating_touches,
            "touch_sequence": list(self.touch_sequence),
            "width_pct": round(self.width_pct, 6),
            "price_position": (
                round(self.price_position, 4)
                if self.price_position is not None
                else None
            ),
            "bars": self.bars,
        }


def _value(candle: Any, name: str) -> float:
    raw = (
        candle.get(name)
        if isinstance(candle, dict)
        else getattr(candle, name, None)
    )
    return float(raw)


def _line(points: list[tuple[int, float]]) -> tuple[float, float]:
    """Theil-Sen line: median pairwise slope and median residual intercept."""
    if len(points) < 2:
        return 0.0, points[0][1] if points else 0.0
    slopes = [
        (y2 - y1) / (x2 - x1)
        for (x1, y1), (x2, y2) in combinations(points, 2)
        if x2 != x1
    ]
    if not slopes:
        return 0.0, median(y for _, y in points)
    slope = median(slopes)
    intercept = median(y - slope * x for x, y in points)
    return slope, intercept


def _pivots(values: list[float], radius: int, *, high: bool) -> list[int]:
    out: list[int] = []
    for i in range(radius, len(values) - radius):
        sample = values[i - radius : i + radius + 1]
        point = values[i]
        if high:
            is_pivot = point == max(sample) and sample.count(point) == 1
        else:
            is_pivot = point == min(sample) and sample.count(point) == 1
        if is_pivot:
            out.append(i)
    return out


def _atr(candles: list[Any]) -> float:
    tail = candles[-15:]
    trs: list[float] = []
    for i in range(1, len(tail)):
        high = _value(tail[i], "high")
        low = _value(tail[i], "low")
        prev = _value(tail[i - 1], "close")
        trs.append(max(high - low, abs(high - prev), abs(low - prev)))
    return sum(trs) / len(trs) if trs else 0.0


def detect_alternating_channel(
    candles: list[Any],
    *,
    pivot_radius: int = 2,
    min_alternating_touches: int = 3,
    tolerance_atr: float = 0.25,
    tolerance_price_pct: float = 0.0015,
    probe_atr_mult: float = 0.5,
    probe_price_pct: float = 0.003,
) -> ChannelStructure:
    """Describe a channel across all supplied closed bars; never emits a trade."""
    n = len(candles)
    if n < max(12, pivot_radius * 2 + 5):
        return ChannelStructure(False, "insufficient_bars", bars=n)

    highs = [_value(c, "high") for c in candles]
    lows = [_value(c, "low") for c in candles]
    closes = [_value(c, "close") for c in candles]
    if any(v <= 0 for v in highs + lows + closes):
        return ChannelStructure(False, "invalid_prices", bars=n)

    hi_idx = _pivots(highs, pivot_radius, high=True)
    lo_idx = _pivots(lows, pivot_radius, high=False)
    if len(hi_idx) < 2 or len(lo_idx) < 2:
        return ChannelStructure(False, "insufficient_swings", bars=n)

    upper_points = [(i, highs[i]) for i in hi_idx]
    lower_points = [(i, lows[i]) for i in lo_idx]
    upper_slope, upper_intercept = _line(upper_points)
    lower_slope, lower_intercept = _line(lower_points)

    upper_start = upper_intercept
    lower_start = lower_intercept
    upper_end = upper_intercept + upper_slope * (n - 1)
    lower_end = lower_intercept + lower_slope * (n - 1)
    if min(upper_start - lower_start, upper_end - lower_end) <= 0:
        return ChannelStructure(False, "boundaries_cross_or_invert", bars=n)

    atr = _atr(candles)
    price = closes[-1]
    tolerance = max(atr * tolerance_atr, price * tolerance_price_pct)
    probe_tolerance = max(atr * probe_atr_mult, price * probe_price_pct)
    upper_hits: list[int] = []
    lower_hits: list[int] = []
    upper_probes: list[int] = []
    lower_probes: list[int] = []
    for i in hi_idx:
        line_price = upper_intercept + upper_slope * i
        overshoot = highs[i] - line_price
        if abs(overshoot) <= tolerance:
            upper_hits.append(i)
        elif 0 < overshoot <= probe_tolerance and closes[i] <= line_price + tolerance:
            # Wick crossed the boundary, but the candle closed back inside.
            upper_probes.append(i)
    for i in lo_idx:
        line_price = lower_intercept + lower_slope * i
        overshoot = line_price - lows[i]
        if abs(overshoot) <= tolerance:
            lower_hits.append(i)
        elif 0 < overshoot <= probe_tolerance and closes[i] >= line_price - tolerance:
            lower_probes.append(i)
    upper_events = upper_hits + upper_probes
    lower_events = lower_hits + lower_probes
    events = sorted(
        [(i, "upper") for i in upper_events]
        + [(i, "lower") for i in lower_events]
    )

    # Repeated taps on the same side do not add confirmation. A same-side tap
    # restarts the candidate sequence; accepted runs are strictly alternating.
    best: list[tuple[int, str]] = []
    run: list[tuple[int, str]] = []
    for event in events:
        if run and run[-1][1] == event[1]:
            run = [event]
        else:
            run.append(event)
        if len(run) > len(best):
            best = list(run)

    width = upper_end - lower_end
    mid = (upper_end + lower_end) / 2.0
    width_pct = width / mid if mid > 0 else 0.0
    position = (price - lower_end) / width if width > 0 else None
    upper_count = sum(side == "upper" for _, side in best)
    lower_count = sum(side == "lower" for _, side in best)
    accepted = (
        len(best) >= min_alternating_touches
        and upper_count >= 1
        and lower_count >= 1
    )

    return ChannelStructure(
        accepted=accepted,
        reason="" if accepted else "not_enough_alternating_touches",
        upper_slope=upper_slope,
        lower_slope=lower_slope,
        upper_intercept=upper_intercept,
        lower_intercept=lower_intercept,
        upper_touches=len(upper_hits),
        lower_touches=len(lower_hits),
        upper_probes=len(upper_probes),
        lower_probes=len(lower_probes),
        alternating_touches=len(best),
        touch_sequence=tuple(side for _, side in best),
        width_pct=width_pct,
        price_position=position,
        bars=n,
    )
