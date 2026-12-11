from __future__ import annotations

import itertools

from types import SimpleNamespace

from astra_bot.strategies.zeus_channel_structure_shadow import diagnose_body_channel


def _bars():
    rows = []
    for i in range(48):
        mid = 100.0 + 0.03 * i
        upper = 104.0 + 0.04 * i
        lower = 96.0 + 0.02 * i
        op, cl = mid - 0.1, mid + 0.1
        if i in {6, 20, 34}:
            op, cl = upper - 0.2, upper
        elif i in {13, 27, 41}:
            op, cl = lower, lower + 0.2
        rows.append(
            SimpleNamespace(
                open=op,
                high=max(op, cl) + 0.1,
                low=min(op, cl) - 0.1,
                close=cl,
            )
        )
    lower_last = 96.0 + 0.02 * 47
    rows[-1].open = lower_last + 0.1
    rows[-1].close = lower_last + 0.3
    rows[-1].high = rows[-1].close + 0.1
    rows[-1].low = rows[-1].open - 0.1
    return rows, lower_last + 0.3


def test_body_channel_accepts_asymmetric_slopes_and_alternating_touches():
    bars, price = _bars()
    result = diagnose_body_channel(bars, current_price=price)
    assert result["has_channel"] is True
    assert result["candidate_at_boundary"] is True
    assert result["direction"] == "long"
    assert result["upper_slope"] != result["lower_slope"]
    assert result["alternating_touches"] >= 3
    sides = [item["side"] for item in result["touch_sequence"]]
    assert all(left != right for left, right in itertools.pairwise(sides))
    assert set(sides) == {"upper", "lower"}


def test_body_channel_rejects_middle_entries():
    bars, _ = _bars()
    result = diagnose_body_channel(bars, current_price=101.0)
    assert result["has_channel"] is True
    assert result["candidate_at_boundary"] is False
    assert result["reject_reason"] == "middle_or_ambiguous_channel"


def test_body_channel_rejects_non_alternating_one_sided_structure():
    bars, _ = _bars()
    # Remove all lower-body pivot touches while retaining the same OHLC geometry.
    for i in {13, 27, 41}:
        mid = 100.0 + 0.03 * i
        bars[i].open = mid - 0.1
        bars[i].close = mid + 0.1
        bars[i].high = mid + 0.2
        bars[i].low = mid - 0.2
    result = diagnose_body_channel(bars, current_price=101.0)
    assert result["candidate_at_boundary"] is False
    assert result["reject_reason"] in {
        "insufficient_body_pivots",
        "insufficient_alternating_touches",
    }



def test_body_channel_does_not_treat_a_large_breakout_as_a_boundary_bounce():
    bars, _ = _bars()
    result = diagnose_body_channel(bars, current_price=130.0)
    assert result["has_channel"] is True
    assert result["candidate_at_boundary"] is False
    assert result["reject_reason"] == "middle_or_ambiguous_channel"


def test_body_channel_allows_a_small_boundary_overshoot():
    bars, _ = _bars()
    upper = 104.0 + 0.04 * 47
    bars[-1].open = upper - 0.1
    bars[-1].close = upper - 0.3
    bars[-1].high = bars[-1].open + 0.1
    bars[-1].low = bars[-1].close - 0.1
    probe = diagnose_body_channel(bars, current_price=101.0)
    price = probe["upper"] + probe["tolerance"] * 0.5
    result = diagnose_body_channel(bars, current_price=price)
    assert result["candidate_at_boundary"] is True
    assert result["direction"] == "short"
