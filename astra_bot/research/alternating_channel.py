"""Research-only body-based channel detector with alternating touch validation.

No fixed lookback: every supplied closed candle is considered. Upper and lower
boundaries are fitted independently. This module is not wired to live orders.
"""
from __future__ import annotations

from itertools import combinations
from math import isfinite
from typing import Any


def _atr(candles: list[Any], period: int = 14) -> list[float]:
    values: list[float] = []
    trs: list[float] = []
    prev = None
    for bar in candles:
        h, l, c = float(bar.high), float(bar.low), float(bar.close)
        tr = h - l if prev is None else max(h - l, abs(h - prev), abs(l - prev))
        trs.append(max(0.0, tr))
        values.append(sum(trs[-period:]) / min(period, len(trs)))
        prev = c
    return values


def _pivots(values: list[float], radius: int, upper: bool) -> list[int]:
    result = []
    for i in range(radius, len(values) - radius):
        part = values[i - radius : i + radius + 1]
        if (
            upper and values[i] == max(part) and values[i] > min(part)
        ) or (
            not upper and values[i] == min(part) and values[i] < max(part)
        ):
            result.append(i)
    return result


def _lines(
    pivots: list[int], values: list[float], atr: list[float],
    min_span: int, tolerance_atr: float, limit: int,
) -> list[dict[str, Any]]:
    found = []
    for i, j in combinations(pivots, 2):
        if j - i < min_span:
            continue
        slope = (values[j] - values[i]) / (j - i)
        intercept = values[i] - slope * i
        touches = []
        for k in pivots:
            tol = max(atr[k] * tolerance_atr, abs(values[k]) * 0.0008)
            err = abs(values[k] - (intercept + slope * k))
            if err <= tol:
                touches.append((k, err / max(tol, 1e-12)))
        if len(touches) >= 2 and touches[-1][0] - touches[0][0] >= min_span:
            mean_err = sum(e for _, e in touches) / len(touches)
            score = 10 * len(touches) + (touches[-1][0] - touches[0][0]) / len(values) - mean_err
            found.append({"slope": slope, "intercept": intercept, "touches": touches, "score": score})
    found.sort(key=lambda x: x["score"], reverse=True)
    return found[:limit]


def _alternating(upper: list[tuple[int, float]], lower: list[tuple[int, float]]) -> list[dict[str, Any]]:
    events = sorted(
        [{"index": i, "side": side, "error": err}
         for side, touches in (("upper", upper), ("lower", lower))
         for i, err in touches],
        key=lambda x: (x["index"], x["error"]),
    )
    dedup = []
    for event in events:
        if dedup and event["index"] == dedup[-1]["index"]:
            if event["error"] < dedup[-1]["error"]:
                dedup[-1] = event
        else:
            dedup.append(event)
    chain = []
    for event in dedup:
        if not chain or event["side"] != chain[-1]["side"]:
            chain.append(event)
        elif event["error"] < chain[-1]["error"]:
            chain[-1] = event
    return chain


def detect_alternating_channel(
    candles: list[Any], *, pivot_radius: int = 2, min_span_bars: int = 8,
    min_touches: int = 3, tolerance_atr: float = 0.25,
    max_line_candidates: int = 32,
) -> dict[str, Any]:
    """Return best body-channel geometry or a rejection reason.

    A small body overshoot counts only when the next candle closes back inside.
    Touches must alternate upper/lower. Near misses are allowed within ATR
    tolerance. This reports structure only; it never creates an order signal.
    """
    empty = {"found": False, "reason": "insufficient_data", "touches": []}
    if len(candles) < max(2 * pivot_radius + 3, min_span_bars + 1):
        return empty
    tops = [max(float(x.open), float(x.close)) for x in candles]
    bottoms = [min(float(x.open), float(x.close)) for x in candles]
    closes = [float(x.close) for x in candles]
    atr = _atr(candles)
    ups = _lines(_pivots(tops, pivot_radius, True), tops, atr, min_span_bars, tolerance_atr, max_line_candidates)
    dns = _lines(_pivots(bottoms, pivot_radius, False), bottoms, atr, min_span_bars, tolerance_atr, max_line_candidates)
    if not ups or not dns:
        return {**empty, "reason": "not_enough_boundary_pivots"}

    best = None
    n = len(candles)
    for up in ups:
        for dn in dns:
            chain = _alternating(up["touches"], dn["touches"])
            if len(chain) < min_touches:
                continue
            start, end = chain[0]["index"], chain[-1]["index"]
            if end - start < min_span_bars:
                continue
            us, ui = up["slope"], up["intercept"]
            ds, di = dn["slope"], dn["intercept"]
            overshoots, error, valid = 0, 0.0, True
            for k in range(start, end + 1):
                u, d = ui + us * k, di + ds * k
                if not isfinite(u) or not isfinite(d) or u <= d:
                    valid = False
                    break
                tol = max(atr[k] * tolerance_atr, abs(closes[k]) * 0.0008)
                over = tops[k] - u
                under = d - bottoms[k]
                if over > tol:
                    returned = k < end and closes[k + 1] <= ui + us * (k + 1) + tol
                    if over > 0.5 * max(atr[k], tol) or not returned:
                        valid = False
                        break
                    overshoots += 1
                if under > tol:
                    returned = k < end and closes[k + 1] >= di + ds * (k + 1) - tol
                    if under > 0.5 * max(atr[k], tol) or not returned:
                        valid = False
                        break
                    overshoots += 1
                error += max(0.0, over, under) / max(tol, 1e-12)
            if not valid:
                continue
            widths = [(ui + us * k) - (di + ds * k) for k in (start, end, n - 1)]
            if min(widths) <= 0:
                continue
            upper_now, lower_now = ui + us * (n - 1), di + ds * (n - 1)
            mid = (upper_now + lower_now) / 2
            width_pct = (upper_now - lower_now) / mid if mid > 0 else 0
            if not 0.001 <= width_pct <= 0.20:
                continue
            score = 100 * len(chain) + 10 * (end - start) / n - 2 * error - 1.5 * overshoots
            if best is None or score > best["score"]:
                best = {
                    "found": True, "reason": None, "score": score,
                    "start_index": start, "end_index": end,
                    "upper_slope": us, "lower_slope": ds,
                    "upper": upper_now, "lower": lower_now,
                    "width_pct": width_pct, "touches": chain,
                    "touch_count": len(chain),
                    "upper_touch_count": sum(x["side"] == "upper" for x in chain),
                    "lower_touch_count": sum(x["side"] == "lower" for x in chain),
                    "overshoots": overshoots,
                }
    return best or {**empty, "reason": "no_alternating_channel"}
