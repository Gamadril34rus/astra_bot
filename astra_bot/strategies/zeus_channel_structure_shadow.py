"""Research-only body channel detector with alternating boundary touches.

This module does not emit trading signals. It provides a shadow diagnostic for
comparing the live wick/parallel channel proxy with the owner's body-based,
potentially asymmetric channel rules.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any


def _value(bar: Any, key: str) -> float:
    raw = bar.get(key) if isinstance(bar, dict) else getattr(bar, key, None)
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"non_finite_{key}")
    return value


def _line(points: list[tuple[int, float]]) -> tuple[float, float]:
    if len(points) < 2:
        raise ValueError("insufficient_pivots")
    xs = [float(x) for x, _ in points]
    ys = [y for _, y in points]
    x_mean = sum(xs) / len(xs)
    y_mean = sum(ys) / len(ys)
    denom = sum((x - x_mean) ** 2 for x in xs)
    if denom <= 1e-12:
        raise ValueError("degenerate_pivots")
    slope = sum((x - x_mean) * (y - y_mean) for x, y in points) / denom
    intercept = y_mean - slope * x_mean
    return slope, intercept


def _atr(highs: list[float], lows: list[float], closes: list[float]) -> float:
    trs = []
    for i in range(max(1, len(closes) - 14), len(closes)):
        trs.append(
            max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
        )
    return sum(trs) / len(trs) if trs else max(highs[-1] - lows[-1], 1e-12)


def _pivot_indices(values: list[float], *, high: bool, radius: int = 2) -> list[int]:
    out = []
    for i in range(radius, len(values) - radius):
        window = values[i - radius : i + radius + 1]
        value = values[i]
        is_pivot = (
            high and value >= max(window) and value > max(window[:radius])
        ) or (
            not high and value <= min(window) and value < min(window[:radius])
        )
        if is_pivot:
            out.append(i)
    return out


def diagnose_body_channel(
    candles: Sequence[Any],
    *,
    current_price: float | None = None,
    lookback: int = 48,
    min_touches: int = 3,
    min_width_pct: float = 0.01,
    max_width_pct: float = 0.12,
    near_width_frac: float = 0.20,
) -> dict[str, Any]:
    """Return a shadow-only body-channel diagnostic; never creates an order.

    Upper/lower boundaries are independently fitted to confirmed body pivots.
    A valid touch sequence must alternate sides and contain both boundaries.
    """
    out: dict[str, Any] = {
        "detector": "body_channel_alternating_v1",
        "has_channel": False,
        "candidate_at_boundary": False,
        "reject_reason": "insufficient_data",
        "touch_sequence": [],
    }
    if lookback < 12 or len(candles) < lookback:
        return out
    bars = list(candles[-lookback:])
    try:
        opens = [_value(b, "open") for b in bars]
        closes = [_value(b, "close") for b in bars]
        highs = [_value(b, "high") for b in bars]
        lows = [_value(b, "low") for b in bars]
    except (TypeError, ValueError, OverflowError) as exc:
        out["reject_reason"] = str(exc) or "invalid_ohlc"
        return out
    if any(
        lo <= 0 or hi < lo or min(op, cl) < lo or max(op, cl) > hi
        for op, cl, hi, lo in zip(opens, closes, highs, lows, strict=True)
    ):
        out["reject_reason"] = "invalid_ohlc_geometry"
        return out

    body_highs = [max(op, cl) for op, cl in zip(opens, closes, strict=True)]
    body_lows = [min(op, cl) for op, cl in zip(opens, closes, strict=True)]
    hi_pivots = _pivot_indices(body_highs, high=True)
    lo_pivots = _pivot_indices(body_lows, high=False)
    if len(hi_pivots) < 2 or len(lo_pivots) < 2:
        out["reject_reason"] = "insufficient_body_pivots"
        return out
    try:
        upper_slope, upper_intercept = _line(
            [(i, body_highs[i]) for i in hi_pivots]
        )
        lower_slope, lower_intercept = _line(
            [(i, body_lows[i]) for i in lo_pivots]
        )
    except ValueError as exc:
        out["reject_reason"] = str(exc)
        return out

    # Extend each independently fitted line just enough to contain all bodies.
    upper_intercept += max(
        body_highs[i] - (upper_intercept + upper_slope * i)
        for i in range(lookback)
    )
    lower_intercept += min(
        body_lows[i] - (lower_intercept + lower_slope * i)
        for i in range(lookback)
    )
    upper_now = upper_intercept + upper_slope * (lookback - 1)
    lower_now = lower_intercept + lower_slope * (lookback - 1)
    upper_start = upper_intercept
    lower_start = lower_intercept
    if min(upper_start - lower_start, upper_now - lower_now) <= 0:
        out["reject_reason"] = "crossed_channel_lines"
        return out

    mid = (upper_now + lower_now) / 2.0
    width = upper_now - lower_now
    width_pct = width / mid if mid > 0 else math.inf
    out.update(
        upper=round(upper_now, 8),
        lower=round(lower_now, 8),
        upper_slope=round(upper_slope, 10),
        lower_slope=round(lower_slope, 10),
        width_pct=round(width_pct, 8),
        upper_pivots=len(hi_pivots),
        lower_pivots=len(lo_pivots),
    )
    if not min_width_pct <= width_pct <= max_width_pct:
        out["reject_reason"] = "width_out_of_band"
        return out

    atr = _atr(highs, lows, closes)
    tolerance = max(atr * 0.20, mid * 0.0015)
    events: list[tuple[int, str, float]] = []
    for i in hi_pivots:
        line = upper_intercept + upper_slope * i
        distance = abs(body_highs[i] - line)
        if distance <= tolerance:
            events.append((i, "upper", distance))
    for i in lo_pivots:
        line = lower_intercept + lower_slope * i
        distance = abs(body_lows[i] - line)
        if distance <= tolerance:
            events.append((i, "lower", distance))
    events.sort(key=lambda item: item[0])

    alternating: list[tuple[int, str, float]] = []
    for event in events:
        if not alternating or alternating[-1][1] != event[1]:
            alternating.append(event)
        elif event[2] < alternating[-1][2]:
            alternating[-1] = event
    sequence = [
        {"bar": i, "side": side, "distance": round(distance, 8)}
        for i, side, distance in alternating
    ]
    out["touch_sequence"] = sequence
    out["alternating_touches"] = len(sequence)
    out["tolerance"] = round(tolerance, 8)
    if len(sequence) < min_touches or {x[1] for x in alternating} != {"upper", "lower"}:
        out["reject_reason"] = "insufficient_alternating_touches"
        return out

    out["has_channel"] = True
    price = float(current_price) if current_price is not None else closes[-1]
    if not math.isfinite(price) or price <= 0:
        out["reject_reason"] = "invalid_current_price"
        return out
    width_abs = upper_now - lower_now
    near_upper = (
        upper_now - near_width_frac * width_abs <= price <= upper_now + tolerance
    )
    near_lower = (
        lower_now - tolerance <= price <= lower_now + near_width_frac * width_abs
    )
    out["near_upper"] = near_upper
    out["near_lower"] = near_lower
    if near_upper and not near_lower:
        out["direction"] = "short"
        if closes[-1] >= opens[-1] or body_highs[-1] < upper_now - 2 * tolerance:
            out["reject_reason"] = "no_bearish_boundary_reaction"
            return out
    elif near_lower and not near_upper:
        out["direction"] = "long"
        if closes[-1] <= opens[-1] or body_lows[-1] > lower_now + 2 * tolerance:
            out["reject_reason"] = "no_bullish_boundary_reaction"
            return out
    else:
        out["reject_reason"] = "middle_or_ambiguous_channel"
        return out
    out["reaction_confirmed"] = True
    out["candidate_at_boundary"] = True
    out["reject_reason"] = ""
    return out
