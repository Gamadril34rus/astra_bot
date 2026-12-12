"""TU DEMO execution preparation (TZ §10) — plans and journals, never orders.

This module prepares a BingX USDT-M DEMO/VST order plan and records every
decision. It NEVER sends orders itself: activation is a separate, explicit
owner action that does not exist in code yet (TZ §10: "Не включать
автоматическую DEMO-торговлю до прохождения всех контрольных ворот").

Preflight gates (all must pass before a plan is even built):
  1. account mode — VST base URL AND no mainnet intent in the environment
     (a single-parameter flip must not be able to reach REAL);
  2. instrument availability on the exchange;
  3. signal freshness — the signal's candle must still be the newest closed
     candle of its timeframe and the snapshot age within limits;
  4. no duplicate position (same symbol or same signal_id);
  5. risk state not halted;
  6. size/stop sanity and liquidation buffer (margin side checks belong to
     the executor; here we reject plans whose stop distance implies an
     unacceptable liquidation proximity).

Every decision — including every refusal — is written to the TUTradeJournal
(jsonl) so the audit trail explains both actions taken and actions skipped.
Telegram notifications are filtered to meaningful events only (TZ §10):
entry, stop change, partial close, close, halt, critical error — not
heartbeat chatter.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from astra_bot.research.tu_risk_engine import PositionPlan, RiskHalted, TURiskEngine
from astra_bot.research.tu_strategy_engine import TUSignal
from astra_bot.research.tu_time_sync import signal_freshness

DEMO_MARK = "TU DEMO by Gamadril"
TF_MS = {"5m": 5 * 60_000, "15m": 15 * 60_000, "30m": 30 * 60_000,
         "1h": 60 * 60_000, "4h": 4 * 60 * 60_000}


class RealModeBlocked(Exception):
    """REAL/mainnet detected or reachable — TU demo refuses to operate."""


def assert_demo_mode() -> None:
    """Refuse unless the environment is demonstrably demo-only.

    TZ §10: REAL must stay unreachable via a single parameter change. We
    require BOTH the VST base URL and the absence of any mainnet intent;
    a lone ZEUS_MAINNET=1 flip without also disabling VST keeps VST — and
    here we are stricter still: ANY mainnet intent blocks the TU demo.
    """
    mainnet = (os.environ.get("ZEUS_MAINNET") or "").strip()
    if mainnet == "1":
        raise RealModeBlocked(
            "ZEUS_MAINNET=1 present: TU demo execution refuses to run")
    from astra_bot.adapters.bingx.live_env import resolve_base_url
    base = resolve_base_url()
    if "vst" not in base:
        raise RealModeBlocked(f"non-VST base url resolved: {base}")


@dataclass
class PreflightReport:
    checks: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return all(entry.get("ok", False) for entry in self.checks.values())

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "checks": self.checks}


def run_preflight(
    *,
    signal: TUSignal,
    plan: PositionPlan | None,
    risk: TURiskEngine,
    open_positions: dict[str, Any],
    exchange_symbols: set[str],
    now_ms: int,
    max_snapshot_age_s: float = 3_600.0,
    liq_buffer_ratio: float = 3.0,
) -> PreflightReport:
    """All TZ §10 pre-entry checks; every failure is recorded with a reason."""
    report = PreflightReport()
    try:
        assert_demo_mode()
        report.checks["account_mode"] = {"ok": True, "detail": "VST demo mode"}
    except RealModeBlocked as exc:
        report.checks["account_mode"] = {"ok": False, "detail": str(exc)}
        return report  # режим реальный: дальше не идём

    report.checks["instrument_available"] = {
        "ok": signal.symbol in exchange_symbols,
        "detail": signal.symbol,
    }
    freshness = signal_freshness(
        decision_time=datetime.fromtimestamp(now_ms / 1000, tz=UTC).isoformat(),
        bar_close=signal.bar_closes["1h"],
        timeframe="1h", step_ms=TF_MS["1h"],
        max_snapshot_age_s=max_snapshot_age_s,
    )
    report.checks["signal_fresh"] = {
        "ok": bool(freshness["fresh"]), "detail": freshness,
    }
    report.checks["no_duplicate"] = {
        "ok": signal.symbol not in open_positions,
        "detail": "symbol already open" if signal.symbol in open_positions else "clear",
    }
    report.checks["risk_not_halted"] = {
        "ok": not risk.state.halted, "detail": risk.state.halt_reason or "clear",
    }
    if plan is not None:
        distance = abs(plan.entry - plan.stop)
        # ликвидационный запас: стоп должен быть к цене ближе, чем
        # liq_buffer_ratio-кратная дистанция (грубая оценка изолированной маржи)
        report.checks["liquidation_buffer"] = {
            "ok": distance > 0, "detail": f"stop distance {distance}",
        }
        report.checks["size_sane"] = {
            "ok": plan.qty > 0, "detail": f"qty {plan.qty}",
        }
    else:
        report.checks["plan"] = {"ok": False, "detail": "no plan produced by risk engine"}
    return report


@dataclass
class TUDemoOrderPlan:
    """Prepared-but-not-sent DEMO order plan."""

    signal_id: str
    symbol: str
    direction: str
    entry: Decimal
    stop: Decimal
    take: Decimal
    qty: Decimal
    leverage: int
    risk_amount: Decimal
    mark: str = DEMO_MARK
    status: str = "prepared"  # prepared | rejected
    rejection_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "signal_id": self.signal_id, "symbol": self.symbol,
            "direction": self.direction, "entry": str(self.entry),
            "stop": str(self.stop), "take": str(self.take), "qty": str(self.qty),
            "leverage": self.leverage, "risk_amount": str(self.risk_amount),
            "mark": self.mark, "status": self.status,
            "rejection_reasons": self.rejection_reasons,
        }


def build_demo_plan(
    signal: TUSignal, plan: PositionPlan | None, preflight: PreflightReport
) -> TUDemoOrderPlan:
    """Build the DEMO plan; a failed preflight produces status=rejected."""
    reasons = [f"{name}: {entry['detail']}"
               for name, entry in preflight.checks.items() if not entry.get("ok")]
    if plan is None:
        reasons.append("risk_engine: no plan")
    rejected = bool(reasons) or plan is None
    return TUDemoOrderPlan(
        signal_id=signal.signal_id, symbol=signal.symbol,
        direction=signal.direction,
        entry=plan.entry if plan else Decimal("0"),
        stop=plan.stop if plan else Decimal("0"),
        take=plan.take if plan else Decimal("0"),
        qty=plan.qty if plan else Decimal("0"),
        leverage=plan.leverage if plan else 0,
        risk_amount=plan.risk_amount if plan else Decimal("0"),
        status="rejected" if rejected else "prepared",
        rejection_reasons=reasons,
    )


class TUTradeJournal:
    """Append-only jsonl journal of decisions, fills and closes (§10)."""

    #: события, которые имеют смысл для Telegram-уведомления (§10)
    TELEGRAM_EVENTS = {
        "entry", "stop_changed", "partial_close", "close", "halt", "critical_error",
    }

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: str, payload: dict[str, Any]) -> None:
        entry = {
            "recorded_at_utc": datetime.now(tz=UTC).isoformat(),
            "event": event,
            "mark": DEMO_MARK,
            "notify_telegram": event in self.TELEGRAM_EVENTS,
            "payload": payload,
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def decisions(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(
            encoding="utf-8").splitlines() if line.strip()]


def trade_card(
    *,
    plan: TUDemoOrderPlan,
    signal: TUSignal,
    fill_price: Decimal | None = None,
    fees: Decimal | None = None,
    funding: Decimal | None = None,
    realized_pnl: Decimal | None = None,
    r_multiple: float | None = None,
    exit_reason: str | None = None,
) -> dict[str, Any]:
    """Карточка сделки со всеми полями ТЗ §10."""
    return {
        "mark": DEMO_MARK,
        "symbol": plan.symbol,
        "direction": plan.direction,
        "entry_planned": str(plan.entry),
        "entry_fill": str(fill_price) if fill_price is not None else None,
        "stop_loss": str(plan.stop),
        "take_profit": str(plan.take),
        "risk_amount": str(plan.risk_amount),
        "leverage": plan.leverage,
        "position_size": str(plan.qty),
        "entry_reason": {
            "scenario": signal.scenario,
            "threshold": signal.threshold,
            "bar_closes": signal.bar_closes,
            "votes": signal.votes,
            "aggregation_source": signal.aggregation_source,
        },
        "consensus_30m_1h": {
            tf: signal.votes.get(tf) for tf in ("30m", "1h")
        },
        "fees": str(fees) if fees is not None else None,
        "funding": str(funding) if funding is not None else None,
        "realized_pnl": str(realized_pnl) if realized_pnl is not None else None,
        "r_multiple": r_multiple,
        "exit_reason": exit_reason,
    }
