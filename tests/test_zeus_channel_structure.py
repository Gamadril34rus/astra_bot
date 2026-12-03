from __future__ import annotations

from types import SimpleNamespace

from astra_bot.strategies.zeus_channel_structure import detect_alternating_channel


def _alternating_asymmetric_channel(count: int = 40):
    bars = []
    upper_touches = {4, 12, 20, 28}
    lower_touches = {8, 16, 24, 32}
    for i in range(count):
        upper = 106.0 + 0.05 * i
        lower = 94.0 - 0.03 * i
        high = upper if i in upper_touches else upper - 1.0
        low = lower if i in lower_touches else lower + 1.0
        close = 100.0 + 0.01 * i
        bars.append(SimpleNamespace(high=high, low=low, close=close))
    return bars


def test_detects_asymmetric_sloped_channel_with_alternating_touches():
    result = detect_alternating_channel(_alternating_asymmetric_channel())
    assert result.accepted
    assert result.alternating_touches >= 3
    assert result.touch_sequence[:3] in (
        ("upper", "lower", "upper"),
        ("lower", "upper", "lower"),
    )
    assert result.upper_slope != result.lower_slope
    assert result.bars == 40


def test_scans_full_supplied_history_not_fixed_48_bar_tail():
    result = detect_alternating_channel(_alternating_asymmetric_channel(96))
    assert result.bars == 96
    assert result.accepted


def test_repeated_same_side_taps_do_not_count_as_alternation():
    bars = _alternating_asymmetric_channel()
    for i in (8, 16, 24, 32):
        bars[i].low += 2.0
    result = detect_alternating_channel(bars)
    assert not result.accepted
    assert result.reason in {"not_enough_alternating_touches", "insufficient_swings"}



def test_small_wick_probe_counts_when_close_returns_inside():
    bars = _alternating_asymmetric_channel()
    bars[20].high += 0.4
    result = detect_alternating_channel(
        bars,
        tolerance_atr=0.001,
        tolerance_price_pct=0.00001,
        probe_atr_mult=0.5,
        probe_price_pct=0.003,
    )
    assert result.accepted
    assert result.upper_probes >= 1


def test_robust_boundary_fit_resists_one_extreme_swing():
    bars = _alternating_asymmetric_channel()
    bars[20].high += 2.0
    result = detect_alternating_channel(bars)
    assert result.accepted
    assert abs(result.upper_slope - 0.05) < 1e-6
    assert abs(result.lower_slope + 0.03) < 1e-6
