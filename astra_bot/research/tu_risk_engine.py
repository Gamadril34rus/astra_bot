"""TU risk engine (TZ §8.1).

Risk is defined by the distance to the stop, never by leverage (TZ: "Не
подбирать плечо как способ увеличить риск"):

* position size = risk_amount / |entry - stop|, risk_amount = risk_pct of the
  current DEMO equity (default 1%);
* one position per instrument; total open risk capped; same-direction crypto
  positions capped (the instruments are correlated);
* drawdown guard: when the sub-strategy equity falls 10% below its peak, new
  entries are HALTED; resuming requires an explicit owner unlock flag
  (TZ §8.1) — the engine cannot un-halt itself;
* leverage/margin is checked only as an execution constraint: a plan that
  needs more leverage than allowed is rejected, not resized riskier.

Levels produced here are ASTRA's own risk levels and are labelled as such —
they are never presented as TU levels (TZ §6).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import Any

RISK_PCT = Decimal("0.01")            # 1% DEMO-баланса на сделку
MAX_TOTAL_RISK_PCT = Decimal("0.03")  # совокупный риск открытых позиций
MAX_SAME_DIRECTION = 3                # корреляция: одинаковые направления
DD_HALT_PCT = Decimal("0.10")         # 10% просадка подстратегии -> HALTED


class RiskHalted(Exception):
    """Sub-strategy is halted; no new entries until the owner unlocks."""


@dataclass
class RiskPosition:
    symbol: str
    direction: str
    risk_amount: Decimal
    entry: Decimal
    stop: Decimal


@dataclass
class RiskState:
    equity: Decimal
    peak_equity: Decimal
    halted: bool = False
    halt_reason: str = ""

    @property
    def drawdown_pct(self) -> Decimal:
        if self.peak_equity <= 0:
            return Decimal("0")
        dd = (self.peak_equity - self.equity) / self.peak_equity
        return max(Decimal("0"), dd)

    def update_equity(self, equity: Decimal) -> None:
        self.equity = equity
        if equity > self.peak_equity:
            self.peak_equity = equity
        if not self.halted and self.drawdown_pct >= DD_HALT_PCT:
            self.halted = True
            self.halt_reason = (
                f"drawdown {self.drawdown_pct:.2%} >= {DD_HALT_PCT:.0%}; "
                "owner unlock required (tu_risk unlock)")


@dataclass
class PositionPlan:
    symbol: str
    direction: str
    entry: Decimal
    stop: Decimal
    take: Decimal
    qty: Decimal
    risk_amount: Decimal
    risk_pct: Decimal
    leverage: int
    levels_source: str = "ASTRA_RISK_MODULE"  # never claim TU levels

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol, "direction": self.direction,
            "entry": str(self.entry), "stop": str(self.stop), "take": str(self.take),
            "qty": str(self.qty), "risk_amount": str(self.risk_amount),
            "risk_pct": str(self.risk_pct), "leverage": self.leverage,
            "levels_source": self.levels_source,
        }


@dataclass
class TURiskEngine:
    """Stateless per-call checks + explicit risk state ownership."""

    state: RiskState = field(default_factory=lambda: RiskState(Decimal("0"), Decimal("0")))
    risk_pct: Decimal = RISK_PCT
    max_total_risk_pct: Decimal = MAX_TOTAL_RISK_PCT
    max_same_direction: int = MAX_SAME_DIRECTION

    def check_halted(self) -> None:
        if self.state.halted:
            raise RiskHalted(self.state.halt_reason)

    def size_position(
        self,
        *,
        symbol: str,
        direction: str,
        entry: Decimal,
        stop: Decimal,
        take: Decimal,
        open_positions: list[RiskPosition],
        step_size: Decimal,
        max_leverage: int = 10,
        min_qty: Decimal = Decimal("0"),
    ) -> PositionPlan | None:
        """Compute the plan or reject with an explicit reason (None)."""
        self.check_halted()
        if entry <= 0 or stop <= 0 or take <= 0:
            return None
        distance = abs(entry - stop)
        if distance <= 0:
            return None
        if direction == "long" and not (stop < entry < take):
            return None
        if direction == "short" and not (take < entry < stop):
            return None
        if any(position.symbol == symbol for position in open_positions):
            return None  # one position per instrument

        risk_amount = (self.risk_pct * self.state.equity).quantize(Decimal("0.00000001"))
        if risk_amount <= 0:
            return None

        # совокупный риск
        open_risk = sum((p.risk_amount for p in open_positions), Decimal("0"))
        if open_risk + risk_amount > self.max_total_risk_pct * self.state.equity:
            return None

        # корреляция: максимум одинаковых направлений
        same = sum(
            1 for p in open_positions if p.direction == direction
        )
        if same >= self.max_same_direction:
            return None

        raw_qty = risk_amount / distance
        if step_size > 0:
            qty = (raw_qty / step_size).to_integral_value(rounding=ROUND_DOWN) * step_size
        else:
            qty = raw_qty
        if qty <= 0 or (min_qty and qty < min_qty):
            return None

        notional = qty * entry
        leverage = 1
        if notional > self.state.equity:
            leverage = int((notional / self.state.equity).to_integral_value(rounding="ROUND_UP"))
            if leverage > max_leverage:
                return None
        return PositionPlan(
            symbol=symbol, direction=direction, entry=entry, stop=stop, take=take,
            qty=qty, risk_amount=risk_amount, risk_pct=self.risk_pct,
            leverage=min(leverage, max_leverage),
        )

    def register_fill(self, plan: PositionPlan) -> RiskPosition:
        return RiskPosition(
            symbol=plan.symbol, direction=plan.direction,
            risk_amount=plan.risk_amount, entry=plan.entry, stop=plan.stop,
        )
