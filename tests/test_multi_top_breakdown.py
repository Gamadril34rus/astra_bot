"""Multi-top breakdown: 2-3 flat highs -> close under neckline -> short."""
from __future__ import annotations

from astra_bot.strategies.zeus_multi_top_breakdown import (
    detect_multi_bottom_breakout,
    detect_multi_top_breakdown,
)


def _series_flat_tops_then_break():
    # Build synthetic: 3 tops ~100, neck ~95, then close 94
    highs, lows, closes = [], [], []
    # base grind
    for i in range(20):
        highs.append(96.0 + i * 0.01)
        lows.append(94.0 + i * 0.01)
        closes.append(95.0 + i * 0.01)
    # top1 at idx 22
    for _ in range(2):
        highs.append(99.5)
        lows.append(96.0)
        closes.append(98.0)
    highs.append(100.0)
    lows.append(96.5)
    closes.append(99.0)  # swing high
    for _ in range(2):
        highs.append(99.2)
        lows.append(96.0)
        closes.append(97.5)
    # dip
    for _ in range(3):
        highs.append(97.0)
        lows.append(95.2)
        closes.append(95.8)
    # top2
    for _ in range(2):
        highs.append(99.6)
        lows.append(96.0)
        closes.append(98.2)
    highs.append(100.2)
    lows.append(96.5)
    closes.append(99.1)
    for _ in range(2):
        highs.append(99.0)
        lows.append(95.5)
        closes.append(97.0)
    # dip neck area
    for _ in range(3):
        highs.append(96.5)
        lows.append(95.0)
        closes.append(95.5)
    # top3
    for _ in range(2):
        highs.append(99.8)
        lows.append(96.0)
        closes.append(98.5)
    highs.append(100.1)
    lows.append(96.2)
    closes.append(99.0)
    for _ in range(2):
        highs.append(98.5)
        lows.append(95.0)
        closes.append(96.0)
    # break bar: close under neck (~95)
    highs.append(95.5)
    lows.append(93.5)
    closes.append(94.0)
    return highs, lows, closes


def test_multi_top_breakdown_short():
    h, lows, c = _series_flat_tops_then_break()
    sig = detect_multi_top_breakdown(h, lows, c, min_tops=2, max_tops=3, radius=2)
    assert sig is not None, "expected short breakdown"
    assert sig.side == "short"
    assert sig.entry == 94.0
    assert sig.stop > sig.entry
    assert sig.take_profit < sig.entry
    assert sig.n_tops >= 2


def test_no_signal_without_break():
    h, lows, c = _series_flat_tops_then_break()
    # remove break - last close still above neck
    c[-1] = 96.0
    h[-1] = 97.0
    lows[-1] = 95.5
    sig = detect_multi_top_breakdown(h, lows, c, min_tops=2, max_tops=3, radius=2)
    assert sig is None


def test_multi_bottom_breakout_long():
    # invert: flat lows ~100, neck resistance, close above
    lows, highs, closes = [], [], []
    for i in range(20):
        lows.append(104.0 - i * 0.01)
        highs.append(106.0 - i * 0.01)
        closes.append(105.0 - i * 0.01)
    # bottom1
    for _ in range(2):
        lows.append(100.5)
        highs.append(104.0)
        closes.append(102.0)
    lows.append(100.0)
    highs.append(103.5)
    closes.append(101.0)
    for _ in range(2):
        lows.append(100.8)
        highs.append(104.0)
        closes.append(102.5)
    for _ in range(3):
        lows.append(102.0)
        highs.append(105.0)
        closes.append(103.5)
    # bottom2
    for _ in range(2):
        lows.append(100.4)
        highs.append(104.0)
        closes.append(102.0)
    lows.append(99.9)
    highs.append(103.5)
    closes.append(101.2)
    for _ in range(2):
        lows.append(101.0)
        highs.append(105.0)
        closes.append(103.0)
    for _ in range(3):
        lows.append(102.5)
        highs.append(105.5)
        closes.append(104.0)
    # break up
    lows.append(104.0)
    highs.append(107.0)
    closes.append(106.5)
    sig = detect_multi_bottom_breakout(highs, lows, closes, min_bottoms=2, max_bottoms=3, radius=2)
    assert sig is not None
    assert sig.side == "long"
    assert sig.entry > sig.stop



def _hourly_bars(start_ts: int, count: int = 32, *, trend: str = "down"):
    bars = []
    for i in range(count):
        progress = i / max(count - 1, 1)
        close = 101.5 - 1.9 * progress if trend == "down" else 98.5 + 1.9 * progress
        bars.append({
            "open_time": start_ts + i * 3_600_000,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
        })
    return bars


def test_short_breakout_requires_closed_hourly_retest():
    from astra_bot.strategies.zeus_multi_top_breakdown import confirm_breakout_retest

    start = 1_700_000_000_000
    bars = _hourly_bars(start, trend="down")
    bars[-1].update(high=100.1, low=98.9, close=99.6)
    confirmed = confirm_breakout_retest(
        bars,
        side="short",
        neckline=100.0,
        breakout_close_time_ms=start + 31 * 3_600_000,
        entry_price=99.6,
    )
    assert confirmed is not None
    assert confirmed["bar_ts"] == start + 31 * 3_600_000


def test_long_breakout_requires_closed_hourly_retest():
    from astra_bot.strategies.zeus_multi_top_breakdown import confirm_breakout_retest

    start = 1_700_000_000_000
    bars = _hourly_bars(start, trend="up")
    bars[-1].update(high=101.1, low=99.9, close=100.4)
    confirmed = confirm_breakout_retest(
        bars,
        side="long",
        neckline=100.0,
        breakout_close_time_ms=start + 31 * 3_600_000,
        entry_price=100.4,
    )
    assert confirmed is not None


def test_retest_rejects_chase_or_pre_breakout_candle():
    from astra_bot.strategies.zeus_multi_top_breakdown import confirm_breakout_retest

    start = 1_700_000_000_000
    bars = _hourly_bars(start, trend="down")
    bars[-1].update(high=100.1, low=98.9, close=99.6)
    too_early = confirm_breakout_retest(
        bars, side="short", neckline=100.0,
        breakout_close_time_ms=start + 32 * 3_600_000,
        entry_price=99.6,
    )
    too_far = confirm_breakout_retest(
        bars, side="short", neckline=100.0,
        breakout_close_time_ms=start + 31 * 3_600_000,
        entry_price=98.5,
    )
    no_touch = _hourly_bars(start, trend="down")
    no_touch[-1].update(high=99.5, low=98.9, close=99.2)
    missed = confirm_breakout_retest(
        no_touch, side="short", neckline=100.0,
        breakout_close_time_ms=start + 31 * 3_600_000,
        entry_price=99.2,
    )
    assert too_early is None
    assert too_far is None
    assert missed is None



def test_retest_gate_rejects_second_retest():
    from astra_bot.strategies.zeus_multi_top_breakdown import confirm_breakout_retest

    start = 1_700_000_000_000
    bars = _hourly_bars(start, count=33, trend="down")
    bars[-2].update(high=100.1, low=98.9, close=99.6)
    bars[-1].update(high=100.1, low=98.9, close=99.6)
    result = confirm_breakout_retest(
        bars,
        side="short",
        neckline=100.0,
        breakout_close_time_ms=start + 31 * 3_600_000,
        entry_price=99.6,
    )
    assert result is None



def test_retest_gate_requires_1h_ema_alignment():
    from astra_bot.strategies.zeus_multi_top_breakdown import confirm_breakout_retest

    start = 1_700_000_000_000
    short_against_trend = _hourly_bars(start, trend="up")
    short_against_trend[-1].update(high=100.1, low=98.9, close=99.6)
    blocked_short = confirm_breakout_retest(
        short_against_trend, side="short", neckline=100.0,
        breakout_close_time_ms=start + 31 * 3_600_000, entry_price=99.6,
    )

    long_against_trend = _hourly_bars(start, trend="down")
    long_against_trend[-1].update(high=101.1, low=99.9, close=100.4)
    blocked_long = confirm_breakout_retest(
        long_against_trend, side="long", neckline=100.0,
        breakout_close_time_ms=start + 31 * 3_600_000, entry_price=100.4,
    )
    assert blocked_short is None
    assert blocked_long is None
