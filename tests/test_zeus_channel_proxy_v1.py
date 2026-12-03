"""Proxy v1 channel: lookback 48, width near, clone, retest shadow."""
from __future__ import annotations

import os
from astra_bot.strategies.zeus_channel_boundary import (
    ZeusChannelBoundaryConfig,
    ZeusChannelBoundaryStrategy,
    _retest_mode,
)
from astra_bot.decision.live_arm_feed import paper_channel_config


def test_paper_config_proxy_v1():
    c = paper_channel_config()
    assert c.lookback == 48
    assert c.near_boundary_width_frac == 0.20
    assert c.use_parallel_clone is True
    assert c.min_stop_pct == 0.01
    assert c.retest_atr_mult == 0.15
    assert c.enable_breakout_hold is True
    assert c.enable_breakout_retest is True


def test_retest_mode_default_shadow(monkeypatch):
    monkeypatch.delenv("ZEUS_RETEST_V1", raising=False)
    assert _retest_mode() == "shadow"
    monkeypatch.setenv("ZEUS_RETEST_V1", "live")
    assert _retest_mode() == "live"
    monkeypatch.setenv("ZEUS_RETEST_V1", "off")
    assert _retest_mode() == "off"


def test_default_config_lookback():
    c = ZeusChannelBoundaryConfig()
    assert c.lookback == 48
    assert c.near_boundary_width_frac == 0.20



def test_paper_config_requires_distinct_alternating_pivot_touches():
    c = paper_channel_config()
    assert c.require_alternating_touches is True
    assert c.touch_pivot_radius == 2


def test_alternating_touch_detector_accepts_near_misses_and_strict_sequence():
    from astra_bot.strategies.zeus_channel_boundary import _alternating_boundary_touches

    highs = [104.0] * 40
    lows = [96.0] * 40
    for i in (5, 15, 25):
        highs[i] = 109.5
    for i in (10, 20, 30):
        lows[i] = 90.5
    seq, upper, lower = _alternating_boundary_touches(
        highs, lows,
        upper_slope=0.0, upper_intercept=110.0,
        lower_slope=0.0, lower_intercept=90.0,
        tolerance=1.0, radius=2,
    )
    assert [side for _, side, _ in seq] == [
        "upper", "lower", "upper", "lower", "upper", "lower"
    ]
    assert upper == 3
    assert lower == 3


def test_alternating_touch_detector_does_not_count_repeated_same_side_wicks():
    from astra_bot.strategies.zeus_channel_boundary import _alternating_boundary_touches

    highs = [104.0] * 40
    lows = [96.0] * 40
    for i in (5, 15, 25, 30, 31):
        highs[i] = 109.5
    seq, upper, lower = _alternating_boundary_touches(
        highs, lows,
        upper_slope=0.0, upper_intercept=110.0,
        lower_slope=0.0, lower_intercept=90.0,
        tolerance=1.0, radius=2,
    )
    assert upper == 1
    assert lower == 0
    assert len(seq) == 1



def test_channel_diagnostic_requires_alternating_swing_pivots(monkeypatch):
    from types import SimpleNamespace
    import astra_bot.strategies.zeus_channel_boundary as channel

    def fixed_rails(values):
        return (0.0, 105.0) if sum(values) / len(values) > 100.0 else (0.0, 95.0)

    monkeypatch.setattr(channel, "_linreg", fixed_rails)
    cfg = ZeusChannelBoundaryConfig(
        enabled=True,
        lookback=40,
        min_touches=3,
        require_alternating_touches=True,
        touch_pivot_radius=2,
        use_parallel_clone=False,
        parallel_tol=1.0,
        min_width_pct=0.01,
        max_width_pct=0.12,
    )
    strat = ZeusChannelBoundaryStrategy(cfg)

    highs = [104.0] * 40
    lows = [96.0] * 40
    for i in (5, 15, 25):
        highs[i] = 104.5
    for i in (10, 20, 30):
        lows[i] = 95.5
    alternating = [
        SimpleNamespace(high=h, low=lo, close=100.0)
        for h, lo in zip(highs, lows, strict=True)
    ]
    good = strat.diagnose(alternating, current_price=100.0)
    assert good["has_channel"] is True
    assert good["touch_hi"] == 3
    assert good["touch_lo"] == 3

    no_bottom_touches = [
        SimpleNamespace(high=h, low=96.0, close=100.0)
        for h in highs
    ]
    bad = strat.diagnose(no_bottom_touches, current_price=100.0)
    assert bad["has_channel"] is False
    assert bad["reject_reason"] == "few_alternating_touches"
