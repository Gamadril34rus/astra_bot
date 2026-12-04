"""Independent TU_ONLY, ASTRA_ONLY and ASTRA_TU virtual portfolios.

This layer is a research/demo ledger only. It never submits exchange orders.
Each portfolio owns separate cash, positions, fees, funding, marks and drawdown.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any

from astra_bot.decision.tu_signal_consensus import ConsensusDecision
from astra_bot.research.isolated_shadow import (
    ExecutionQuote,
    ExitIntent,
    ReplayBar,
    Signal,
    VariantDecision,
    VirtualPortfolio,
    signal_data_unknown_reason,
    ZoneDecision,
    ZoneState,
)

PORTFOLIO_NAMES = ("TU_ONLY", "ASTRA_ONLY", "ASTRA_TU")
SCHEMA_VERSION = 1
DEFAULT_INITIAL_CAPITAL = 100_000.0  # Synthetic research capital, not exchange wallet.


def _new_portfolio(name: str, initial_capital: float) -> VirtualPortfolio:
    return VirtualPortfolio(
        name=name,
        initial_capital=initial_capital,
        risk_fraction=0.01,
        max_open=5,
        fee_taker=0.0005,
        max_leverage=6.0,
        max_position_value_usdt=50_000.0,
        session_gate_enabled=False,
        performance_halt_enabled=False,
        period_loss_halts_enabled=False,
        max_hold_ms=9 * 60 * 60 * 1000,
        drawdown_stop_pct=10.0,
    )


@dataclass
class TriPortfolioReplay:
    """Fan a single market event into three isolated ledgers."""

    initial_capital: float = DEFAULT_INITIAL_CAPITAL
    portfolios: dict[str, VirtualPortfolio] = field(init=False)
    seen_event_ids: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        if self.initial_capital <= 0:
            raise ValueError("initial_capital must be positive")
        self.portfolios = {
            name: _new_portfolio(name, self.initial_capital)
            for name in PORTFOLIO_NAMES
        }

    def apply_signal(
        self,
        *,
        event_id: str,
        signal: Signal,
        tu_consensus: ConsensusDecision,
        execution_price: float | None,
        execution_quantity: float | None,
        execution_timestamp_ms: int | None,
    ) -> dict[str, Any]:
        if event_id in self.seen_event_ids:
            return {"duplicate": True, "event_id": event_id}
        self.seen_event_ids.add(event_id)

        is_channel = signal.strategy == "zeus_channel_boundary"
        is_tu_signal = signal.strategy == "tu_technical_consensus"
        tu_agrees = bool(
            tu_consensus.accepted
            and tu_consensus.side == signal.side
        )
        tu_only_accepts = is_tu_signal and tu_agrees
        rules = {
            "TU_ONLY": (
                tu_only_accepts,
                "TU_30M_1H_CONFIRMED" if tu_only_accepts else (
                    "TU_SIGNAL_SOURCE_REQUIRED" if not is_tu_signal
                    else "TU_CONSENSUS_REJECTED" if not tu_consensus.accepted
                    else "TU_DIRECTION_MISMATCH"
                ),
            ),
            "ASTRA_ONLY": (
                is_channel,
                "ASTRA_CHANNEL_SIGNAL" if is_channel else "ASTRA_NON_CHANNEL_EXCLUDED",
            ),
            "ASTRA_TU": (
                is_channel and tu_agrees,
                "ASTRA_CHANNEL_TU_CONFIRMED" if is_channel and tu_agrees else (
                    "ASTRA_NON_CHANNEL_EXCLUDED" if not is_channel
                    else "TU_CONSENSUS_REJECTED_OR_MISMATCH"
                ),
            ),
        }
        zone = ZoneDecision(ZoneState.UNKNOWN, reason="not_used_by_tri_portfolio_gate")
        signal_unknown = signal_data_unknown_reason(signal)
        results: dict[str, Any] = {}
        for name in PORTFOLIO_NAMES:
            accepted, reason = rules[name]
            if signal_unknown is not None:
                accepted = False
                reason = f"UNKNOWN_SIGNAL_DATA:{signal_unknown}"
            decision = VariantDecision(name, accepted, reason, zone)
            portfolio_signal = signal
            # A supplied target is treated as the full bracket when no explicit
            # partial TP schedule is provided. Callers may pass take_profit_levels
            # in metadata to model multiple exits.
            if (
                signal.target_reference is not None
                and "take_profit_levels" not in signal.metadata
            ):
                portfolio_signal = replace(
                    signal,
                    metadata={
                        **signal.metadata,
                        "take_profit_levels": [
                            {"price": signal.target_reference, "fraction": 1.0}
                        ],
                    },
                )
            results[name] = self.portfolios[name].attempt(
                portfolio_signal,
                decision,
                execution_price=execution_price,
                execution_quantity=execution_quantity,
                execution_timestamp_ms=execution_timestamp_ms,
                attempt_id=f"{event_id}:{name}",
            )
        return {
            "event_id": event_id,
            "signal_id": signal.signal_id,
            "tu_consensus": tu_consensus.to_dict(),
            "portfolio_results": results,
        }

    def apply_clock_event(
        self,
        *,
        event_id: str,
        timestamp_ms: int,
        quotes: list[ExecutionQuote],
    ) -> dict[str, Any]:
        """Run max-hold timers and executable-side exits on each clock tick."""
        if event_id in self.seen_event_ids:
            return {"duplicate": True, "event_id": event_id}
        self.seen_event_ids.add(event_id)
        intents: list[ExitIntent] = []
        executions: dict[str, list[dict[str, Any]]] = {}
        for name, portfolio in self.portfolios.items():
            intents.extend(portfolio.process_time_limit(timestamp_ms))
            rows = []
            for position_id, position in list(portfolio.positions.items()):
                if position.pending_exit is not None:
                    rows.append(portfolio.execute_pending_exit(position_id, quotes))
            executions[name] = rows
        return {
            "event_id": event_id,
            "exit_intents": [asdict(intent) for intent in intents],
            "executions": executions,
        }

    def apply_bar_event(
        self,
        *,
        event_id: str,
        bar: ReplayBar,
        quotes: list[ExecutionQuote],
    ) -> dict[str, Any]:
        if event_id in self.seen_event_ids:
            return {"duplicate": True, "event_id": event_id}
        self.seen_event_ids.add(event_id)
        intents: list[ExitIntent] = []
        executions: dict[str, list[dict[str, Any]]] = {}
        for name, portfolio in self.portfolios.items():
            intents.extend(portfolio.process_bar(bar))
            rows = []
            for position_id, position in list(portfolio.positions.items()):
                if position.pending_exit is not None:
                    rows.append(portfolio.execute_pending_exit(position_id, quotes))
            executions[name] = rows
        return {
            "event_id": event_id,
            "exit_intents": [asdict(intent) for intent in intents],
            "executions": executions,
        }

    def apply_funding_event(
        self,
        *,
        event_id: str,
        portfolio_name: str,
        position_id: str,
        cash_amount: float | None,
        ts_ms: int,
    ) -> dict[str, Any]:
        portfolio = self._portfolio(portfolio_name)
        namespaced = f"funding:{portfolio_name}:{event_id}"
        if namespaced in self.seen_event_ids:
            return {"duplicate": True, "event_id": event_id}
        result = portfolio.apply_funding_event(
            position_id, event_id=event_id, cash_amount=cash_amount, ts_ms=ts_ms
        )
        if result.get("applied"):
            self.seen_event_ids.add(namespaced)
        return result

    def apply_funding_coverage(
        self,
        *,
        event_id: str,
        portfolio_name: str,
        position_id: str,
        through_ms: int,
        cumulative_cash_amount: float,
        source_verified: bool,
    ) -> dict[str, Any]:
        portfolio = self._portfolio(portfolio_name)
        namespaced = f"funding-coverage:{portfolio_name}:{event_id}"
        if namespaced in self.seen_event_ids:
            return {"duplicate": True, "event_id": event_id}
        result = portfolio.set_funding_coverage(
            position_id,
            through_ms=through_ms,
            cumulative_cash_amount=cumulative_cash_amount,
            source_verified=source_verified,
        )
        if result.get("covered"):
            self.seen_event_ids.add(namespaced)
        return result

    def mark_to_market(
        self,
        *,
        event_id: str,
        marks: dict[str, float],
        timestamp_ms: int,
    ) -> dict[str, Any]:
        if event_id in self.seen_event_ids:
            return {"duplicate": True, "event_id": event_id}
        self.seen_event_ids.add(event_id)
        return {
            name: portfolio.mark_to_market(marks, timestamp_ms=timestamp_ms)
            for name, portfolio in self.portfolios.items()
        }

    def metrics(
        self,
        marks: dict[str, float] | None = None,
        *,
        mark_timestamp_ms: int | None = None,
    ) -> dict[str, Any]:
        return {
            name: portfolio.metrics(marks, mark_timestamp_ms=mark_timestamp_ms)
            for name, portfolio in self.portfolios.items()
        }

    def _portfolio(self, name: str) -> VirtualPortfolio:
        try:
            return self.portfolios[name]
        except KeyError as exc:
            raise ValueError(f"unknown portfolio: {name}") from exc

    def export_state(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "initial_capital": self.initial_capital,
            "seen_event_ids": sorted(self.seen_event_ids),
            "portfolios": {
                name: portfolio.export_state()
                for name, portfolio in self.portfolios.items()
            },
        }

    @classmethod
    def import_state(cls, state: dict[str, Any]) -> TriPortfolioReplay:
        if state.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("unsupported tri-portfolio state schema")
        rows = state.get("portfolios")
        if not isinstance(rows, dict) or set(rows) != set(PORTFOLIO_NAMES):
            raise ValueError("state must contain exactly TU_ONLY, ASTRA_ONLY and ASTRA_TU")
        replay = cls(initial_capital=float(state["initial_capital"]))
        replay.portfolios = {
            name: VirtualPortfolio.import_state(rows[name])
            for name in PORTFOLIO_NAMES
        }
        replay.seen_event_ids = set(state.get("seen_event_ids", []))
        return replay
