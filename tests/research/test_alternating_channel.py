from __future__ import annotations

from itertools import pairwise
from types import SimpleNamespace

from astra_bot.research.alternating_channel import detect_alternating_channel


def _channel_bars(*, lower_touches=True, near_miss_index=None):
    bars = []
    upper_touch = {8, 24, 40, 56, 72}
    lower_touch = {16, 32, 48, 64} if lower_touches else set()
    for i in range(80):
        upper = 105.0 + 0.04 * i
        lower = 95.0 - 0.01 * i
        mid = (upper + lower) / 2
        op, cl = mid - 0.1, mid + 0.1
        if i in upper_touch:
            op, cl = upper - 0.2, upper
        if i in lower_touch:
            op, cl = lower + 0.2, lower
        if i == near_miss_index:
            op, cl = upper - 0.2, upper + 0.2
        bars.append(
            SimpleNamespace(
                open=op,
                high=max(op, cl) + 0.1,
                low=min(op, cl) - 0.1,
                close=cl,
            )
        )
    return bars


def test_detects_asymmetric_sloped_channel_with_alternating_body_touches():
    result = detect_alternating_channel(_channel_bars())
    assert result["found"] is True
    assert result["touch_count"] >= 7
    assert result["upper_touch_count"] >= 3
    assert result["lower_touch_count"] >= 3
    assert abs(result["upper_slope"] - result["lower_slope"]) > 0.01
    sides = [item["side"] for item in result["touches"]]
    assert all(left != right for left, right in pairwise(sides))


def test_accepts_near_miss_inside_atr_tolerance():
    result = detect_alternating_channel(
        _channel_bars(near_miss_index=40), tolerance_atr=0.25
    )
    assert result["found"] is True
    assert result["touch_count"] >= 7


def test_does_not_invent_channel_without_lower_boundary_touches():
    result = detect_alternating_channel(_channel_bars(lower_touches=False))
    assert result["found"] is False
    assert result["reason"] in {
        "not_enough_boundary_pivots",
        "no_alternating_channel",
    }


def test_uses_history_beyond_legacy_48_bar_window():
    bars = _channel_bars()
    result = detect_alternating_channel(bars)
    assert result["found"] is True
    assert result["start_index"] < len(bars) - 48
