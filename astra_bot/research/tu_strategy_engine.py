"""TU multi-timeframe strategy engine (TZ §6).

Builds trade signals from the reconstructed TU status panels:

* Core: 30m + 1h must agree in direction with a strict vote share >= 62%
  (reuse of decision.tu_signal_consensus — no parallel consensus logic).
* Votes come from tu_status_engine; Unresolved rows are EXCLUDED from both
  numerator and denominator (TZ Gate 2: unconfirmed indicators must not get
  unjustified weight) and the panel keeps the ASTRA_TU_RECONSTRUCTION mark,
  never claiming to be TU_NATIVE.
* Scenarios: A 30m+1h; B +4h same direction; C +15m confirmation; D + BTC
  market-direction filter. Nothing is chosen in advance: the backtest
  compares them on identical data.
* Every signal carries a unique id (content + candle fingerprint) so a
  re-read of the same snapshot can never open a second identical position.
* 5m is never a standalone signal timeframe; weekly AI commentary is not
  used at all.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from astra_bot.decision.tu_signal_consensus import (
    DEFAULT_THRESHOLD,
    TIMEFRAMES,
    ConsensusDecision,
    TimeframeVotes,
    VoteCounts,
    evaluate_consensus,
)
from astra_bot.research.tu_time_sync import signal_freshness

SCENARIOS = ("A", "B", "C", "D")
SCENARIO_TIMEFRAMES = {
    "A": ("30m", "1h"),
    "B": ("30m", "1h", "4h"),
    "C": ("30m", "1h", "15m"),
    "D": ("30m", "1h"),
}


@dataclass(frozen=True)
class TUStrategyConfig:
    scenario: str = "A"
    threshold: float = DEFAULT_THRESHOLD
    #: max candle age of the slowest timeframe before a signal is stale
    max_bar_age_seconds: float = 2 * 3600
    #: 4h direction gate (scenario B)
    htf_timeframe: str = "4h"
    #: 15m confirmation gate (scenario C)
    confirmation_timeframe: str = "15m"
    #: scenario D: BTC market filter — BTC consensus direction must match
    btc_filter: bool = False


@dataclass
class TUSignal:
    signal_id: str
    symbol: str
    direction: str  # long/short
    scenario: str
    created_utc: str
    bar_closes: dict[str, str]
    votes: dict[str, Any]
    threshold: float
    aggregation_source: str = "ASTRA_TU_RECONSTRUCTION"

    def to_dict(self) -> dict[str, Any]:
        return {
            "signal_id": self.signal_id,
            "symbol": self.symbol,
            "direction": self.direction,
            "scenario": self.scenario,
            "created_utc": self.created_utc,
            "bar_closes": self.bar_closes,
            "votes": self.votes,
            "threshold": self.threshold,
            "aggregation_source": self.aggregation_source,
        }


def _panel_votes(panel: Any) -> dict[str, Any]:
    """Accept both TUStatusPanel objects and {"votes": {...}} dicts."""
    if isinstance(panel, dict):
        return panel["votes"]
    return panel.votes


def _panel_to_timeframe_votes(panel: Any) -> TimeframeVotes:
    """Status-panel votes -> consensus TimeframeVotes.

    Unresolved rows are excluded entirely (not counted as neutral): the
    reconstruction does not guess their direction, so they carry no weight.
    """
    panel_votes = _panel_votes(panel)
    ma = panel_votes["moving_averages"]
    ta = panel_votes["technical_indicators"]
    return TimeframeVotes(
        moving_averages=VoteCounts(buy=ma["buy"], neutral=ma["neutral"], sell=ma["sell"]),
        indicators=VoteCounts(buy=ta["buy"], neutral=ta["neutral"], sell=ta["sell"]),
    )


def _combined_direction(votes: TimeframeVotes) -> str | None:
    combined = votes.combined
    if combined.total == 0 or combined.buy == combined.sell:
        return None
    return "long" if combined.buy > combined.sell else "short"


def _signal_fingerprint(
    symbol: str, direction: str, bar_closes: dict[str, str], scenario: str
) -> str:
    payload = {
        "symbol": symbol.upper(),
        "direction": direction,
        "scenario": scenario,
        "bar_closes": dict(sorted(bar_closes.items())),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()[:32]


class TUMultiTimeframeEngine:
    """Pure decision logic: panels + context -> signal or explicit rejection."""

    def __init__(self, config: TUStrategyConfig | None = None) -> None:
        self.config = config or TUStrategyConfig()

    # -- core: 30m + 1h ------------------------------------------------
    def _core_consensus(
        self, panels: dict[str, Any]
    ) -> tuple[ConsensusDecision, dict[str, TimeframeVotes]]:
        snapshots = {
            "30m": _panel_to_timeframe_votes(panels["30m"]),
            "1h": _panel_to_timeframe_votes(panels["1h"]),
        }
        decision = evaluate_consensus(snapshots, threshold=self.config.threshold)
        return decision, snapshots

    def evaluate(
        self,
        *,
        symbol: str,
        panels: dict[str, Any],
        bar_closes: dict[str, str],
        decision_time: str,
        btc_panels: dict[str, Any] | None = None,
    ) -> tuple[TUSignal | None, str]:
        """Evaluate one decision point; returns (signal, rejection_reason)."""
        missing = [tf for tf in TIMEFRAMES if tf not in panels]
        if missing:
            return None, f"missing_panels:{','.join(missing)}"

        decision, snapshots = self._core_consensus(panels)
        if not decision.accepted:
            return None, decision.reason

        # freshness of the slowest core timeframe (1h)
        freshness = signal_freshness(
            decision_time=decision_time,
            bar_close=bar_closes["1h"],
            timeframe="1h",
            step_ms=60 * 60_000,
            max_snapshot_age_s=self.config.max_bar_age_seconds,
        )
        if not freshness["fresh"]:
            return None, f"stale_signal:{freshness['stale_reason']}"

        direction = decision.side
        votes_audit = {tf: snapshots[tf].to_dict() for tf in TIMEFRAMES}
        votes_audit["threshold"] = self.config.threshold
        used_bar_closes = {tf: bar_closes[tf] for tf in TIMEFRAMES}

        if self.config.scenario == "B":
            htf = self.config.htf_timeframe
            if htf not in panels:
                return None, f"missing_panels:{htf}"
            htf_direction = _combined_direction(_panel_to_timeframe_votes(panels[htf]))
            if htf_direction is None:
                return None, "htf_direction_undefined"
            if htf_direction != direction:
                return None, "htf_direction_conflict"
            votes_audit[htf] = _panel_to_timeframe_votes(panels[htf]).to_dict()
            used_bar_closes[htf] = bar_closes[htf]

        if self.config.scenario == "C":
            ctf = self.config.confirmation_timeframe
            if ctf not in panels:
                return None, f"missing_panels:{ctf}"
            ctf_direction = _combined_direction(_panel_to_timeframe_votes(panels[ctf]))
            if ctf_direction is None:
                return None, "confirmation_direction_undefined"
            if ctf_direction != direction:
                return None, "confirmation_direction_conflict"
            votes_audit[ctf] = _panel_to_timeframe_votes(panels[ctf]).to_dict()
            used_bar_closes[ctf] = bar_closes[ctf]

        if self.config.scenario == "D" or self.config.btc_filter:
            if not btc_panels or "30m" not in btc_panels or "1h" not in btc_panels:
                return None, "missing_btc_panels"
            btc_snapshots = {
                "30m": _panel_to_timeframe_votes(btc_panels["30m"]),
                "1h": _panel_to_timeframe_votes(btc_panels["1h"]),
            }
            btc_decision = evaluate_consensus(btc_snapshots, threshold=self.config.threshold)
            if not btc_decision.accepted:
                return None, "btc_market_direction_undefined"
            if btc_decision.side != direction:
                return None, "btc_market_direction_conflict"
            votes_audit["btc"] = {
                tf: btc_snapshots[tf].to_dict() for tf in TIMEFRAMES
            }

        signal_id = _signal_fingerprint(symbol, direction, used_bar_closes, self.config.scenario)
        signal = TUSignal(
            signal_id=signal_id,
            symbol=symbol,
            direction=direction,
            scenario=self.config.scenario,
            created_utc=decision_time,
            bar_closes=used_bar_closes,
            votes=votes_audit,
            threshold=self.config.threshold,
        )
        return signal, "confirmed"

    @staticmethod
    def is_duplicate(signal_id: str, seen_ids: set[str]) -> bool:
        return signal_id in seen_ids
