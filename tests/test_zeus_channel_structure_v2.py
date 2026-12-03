"""Tests for the research-only alternating body-channel detector."""
from __future__ import annotations

import pytest

from astra_bot.strategies.zeus_channel_structure_v2 import (
    detect_alternating_body_channel,
)


def _synthetic_channel():
    candles = []
    upper = {3: 110.0, 9: 111.0, 15: 112.0}
    lower = {6: 90.0, 12: 92.0, 18: 94.0}
    for index in range(22):
        opening, closing = 100.0, 101.0
        if index in upper:
            opening, closing = upper[index] - 5.0, upper[index]
        elif index in lower:
            opening, closing = lower[index] + 5.0, lower[index]
        candles.append(
            {
                "open": opening,
                "high": max(opening, closing) + 4.0,
                "low": min(opening, closing) - 4.0,
                "close": closing,
            }
        )
    return candles


def test_detects_alternating_body_touches_with_independent_slopes():
    channel = detect_alternating_body_channel(
        _synthetic_channel(), min_touches=6, pivot_radius=2
    )

    assert channel is not None
    assert channel.touch_sequence == "H-L-H-L-H-L"
    assert channel.upper > channel.lower > 0
    assert channel.upper_slope != pytest.approx(channel.lower_slope)
    assert len(channel.touches) == 6


def test_detector_uses_body_levels_not_wick_extremes():
    candles = _synthetic_channel()
    channel = detect_alternating_body_channel(
        candles, min_touches=6, pivot_radius=2
    )

    assert channel is not None
    assert channel.upper < max(candle["high"] for candle in candles)
    assert channel.lower > min(candle["low"] for candle in candles)


def test_requires_two_points_per_independent_boundary():
    with pytest.raises(ValueError, match="at least 4"):
        detect_alternating_body_channel(
            _synthetic_channel(), min_touches=3, pivot_radius=2
        )


def test_insufficient_history_returns_none():
    assert detect_alternating_body_channel(_synthetic_channel()[:6]) is None
