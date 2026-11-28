"""Traders Union technical-vote consensus primitives.

This module deliberately contains no network client and no order execution.
The fetch adapter must supply separately parsed 30m/1h Moving Average and
Technical Indicator counts. Decisions are fail-closed when data is missing,
stale, malformed, or directionally tied.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

TIMEFRAMES = ("30m", "1h")
PORTFOLIOS = ("TU_ONLY", "ASTRA_ONLY", "ASTRA_TU")
DEFAULT_THRESHOLD = 0.62


@dataclass(frozen=True)
class VoteCounts:
    buy: int = 0
    neutral: int = 0
    sell: int = 0

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")

    @property
    def total(self) -> int:
        return self.buy + self.neutral + self.sell

    def share(self, side: str) -> float | None:
        """Strict share: denominator includes neutral votes."""
        if self.total == 0:
            return None
        count = self.buy if side == "long" else self.sell if side == "short" else 0
        return count / self.total

    def directional_share(self, side: str) -> float | None:
        """Diagnostic share excluding neutral votes; never used for entry gating."""
        denominator = self.buy + self.sell
        if denominator == 0:
            return None
        count = self.buy if side == "long" else self.sell if side == "short" else 0
        return count / denominator

    def to_dict(self) -> dict[str, int]:
        return asdict(self)


@dataclass(frozen=True)
class TimeframeVotes:
    moving_averages: VoteCounts
    indicators: VoteCounts

    @property
    def combined(self) -> VoteCounts:
        return VoteCounts(
            buy=self.moving_averages.buy + self.indicators.buy,
            neutral=self.moving_averages.neutral + self.indicators.neutral,
            sell=self.moving_averages.sell + self.indicators.sell,
        )

    def to_dict(self) -> dict[str, dict[str, int]]:
        return {
            "moving_averages": self.moving_averages.to_dict(),
            "indicators": self.indicators.to_dict(),
            "combined": self.combined.to_dict(),
        }


@dataclass(frozen=True)
class ConsensusDecision:
    accepted: bool
    side: str | None
    reason: str
    threshold: float
    timeframe_metrics: dict[str, dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "side": self.side,
            "reason": self.reason,
            "threshold": self.threshold,
            "timeframes": self.timeframe_metrics,
        }


def evaluate_consensus(
    snapshots: Mapping[str, TimeframeVotes],
    *,
    threshold: float = DEFAULT_THRESHOLD,
) -> ConsensusDecision:
    """Require the same strict-majority direction at both 30m and 1h.

    MA and indicator buckets remain visible in the audit record, while the
    gate uses their combined counts. Neutral votes remain in the denominator.
    """
    if not 0.5 < threshold <= 1.0:
        raise ValueError("threshold must be > 0.50 and <= 1.00")

    missing = [tf for tf in TIMEFRAMES if tf not in snapshots]
    if missing:
        return ConsensusDecision(False, None, "missing_timeframe:" + ",".join(missing),
                                 threshold, {})

    metrics: dict[str, dict[str, Any]] = {}
    sides: list[str] = []
    for timeframe in TIMEFRAMES:
        votes = snapshots[timeframe]
        combined = votes.combined
        if combined.total == 0:
            return ConsensusDecision(False, None, f"empty_votes:{timeframe}",
                                     threshold, metrics)
        if combined.buy == combined.sell:
            return ConsensusDecision(False, None, f"direction_tie:{timeframe}",
                                     threshold, metrics)
        side = "long" if combined.buy > combined.sell else "short"
        strict = combined.share(side)
        directional = combined.directional_share(side)
        assert strict is not None
        metrics[timeframe] = {
            **votes.to_dict(),
            "strict_share": round(strict, 6),
            "directional_share": round(directional or 0.0, 6),
            "direction": side,
            "passes_threshold": strict >= threshold,
        }
        sides.append(side)

    if sides[0] != sides[1]:
        return ConsensusDecision(False, None, "timeframe_direction_conflict",
                                 threshold, metrics)
    if not all(metrics[tf]["passes_threshold"] for tf in TIMEFRAMES):
        return ConsensusDecision(False, None, "below_strict_vote_threshold",
                                 threshold, metrics)
    return ConsensusDecision(True, sides[0], "confirmed_30m_1h_consensus",
                             threshold, metrics)


def snapshot_fingerprint(
    symbol: str,
    snapshots: Mapping[str, TimeframeVotes],
) -> str:
    """Stable content fingerprint; timestamps are intentionally excluded."""
    payload = {
        "symbol": str(symbol).upper(),
        "timeframes": {
            tf: snapshots[tf].to_dict()
            for tf in TIMEFRAMES if tf in snapshots
        },
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def is_new_snapshot(
    symbol: str,
    snapshots: Mapping[str, TimeframeVotes],
    previous_fingerprint: str | None,
) -> tuple[bool, str]:
    current = snapshot_fingerprint(symbol, snapshots)
    return current != previous_fingerprint, current


def _parse_count(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("vote counts cannot be booleans")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
    else:
        raise ValueError("vote counts must be integer values")
    if parsed < 0:
        raise ValueError("vote counts cannot be negative")
    return parsed


def parse_vote_counts(value: Mapping[str, Any]) -> VoteCounts:
    """Validate a normalized provider payload; no HTML assumptions here."""
    try:
        return VoteCounts(
            buy=_parse_count(value["buy"]),
            neutral=_parse_count(value["neutral"]),
            sell=_parse_count(value["sell"]),
        )
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("invalid normalized vote-count payload") from exc


def parse_timeframe_votes(value: Mapping[str, Any]) -> TimeframeVotes:
    try:
        return TimeframeVotes(
            moving_averages=parse_vote_counts(value["moving_averages"]),
            indicators=parse_vote_counts(value["indicators"]),
        )
    except (KeyError, TypeError) as exc:
        raise ValueError("timeframe payload requires MA and indicator buckets") from exc
