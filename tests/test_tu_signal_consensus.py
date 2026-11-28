import pytest

from astra_bot.decision.tu_signal_consensus import (
    TimeframeVotes,
    VoteCounts,
    evaluate_consensus,
    is_new_snapshot,
    parse_vote_counts,
)


def votes(ma, indicators):
    return TimeframeVotes(VoteCounts(*ma), VoteCounts(*indicators))


def test_combined_strict_denominator_passes_both_timeframes():
    snapshots = {
        "30m": votes((8, 1, 1), (7, 1, 1)),
        "1h": votes((7, 1, 2), (7, 1, 1)),
    }
    decision = evaluate_consensus(snapshots)
    assert decision.accepted is True
    assert decision.side == "long"
    assert decision.reason == "confirmed_30m_1h_consensus"
    assert decision.timeframe_metrics["30m"]["strict_share"] == pytest.approx(15 / 19)


def test_neutral_votes_stay_in_strict_denominator():
    snapshots = {
        "30m": votes((8, 2, 3), (0, 0, 0)),
        "1h": votes((8, 2, 3), (0, 0, 0)),
    }
    decision = evaluate_consensus(snapshots)
    assert decision.accepted is False
    assert decision.reason == "below_strict_vote_threshold"
    assert decision.timeframe_metrics["30m"]["strict_share"] == pytest.approx(8 / 13)


def test_timeframe_conflict_rejects():
    snapshots = {
        "30m": votes((9, 0, 1), (9, 0, 1)),
        "1h": votes((1, 0, 9), (1, 0, 9)),
    }
    decision = evaluate_consensus(snapshots)
    assert decision.accepted is False
    assert decision.reason == "timeframe_direction_conflict"


def test_missing_or_empty_data_fails_closed():
    assert evaluate_consensus({}).reason == "missing_timeframe:30m,1h"
    empty = {"30m": votes((0, 0, 0), (0, 0, 0)),
             "1h": votes((1, 0, 0), (1, 0, 0))}
    assert evaluate_consensus(empty).reason == "empty_votes:30m"


def test_snapshot_fingerprint_suppresses_identical_repeated_poll():
    snapshots = {
        "30m": votes((8, 1, 1), (7, 1, 1)),
        "1h": votes((7, 1, 2), (7, 1, 1)),
    }
    is_new, fingerprint = is_new_snapshot("ETH-USDT", snapshots, None)
    assert is_new is True
    is_new_again, same = is_new_snapshot("ETH-USDT", snapshots, fingerprint)
    assert is_new_again is False
    assert same == fingerprint


def test_invalid_vote_counts_rejected():
    import pytest

    with pytest.raises(ValueError):
        VoteCounts(buy=-1, neutral=0, sell=0)
    with pytest.raises(ValueError):
        VoteCounts(buy=True, neutral=0, sell=0)
    with pytest.raises(ValueError):
        parse_vote_counts({"buy": True, "neutral": 0, "sell": 0})
    with pytest.raises(ValueError):
        parse_vote_counts({"buy": 1.5, "neutral": 0, "sell": 0})
