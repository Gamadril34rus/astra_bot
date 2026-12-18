"""Astra proportional margin sizing (owner overhaul 15.12.2026).

Replaces the legacy fixed-risk sizing (conf-ladder % of wallet / stop distance)
with a margin-proportional scheme:

    margin_per_position = equity * MARGIN_FRAC
    qty                 = margin_per_position * LEVERAGE / entry

Properties:
- Balance shrinks -> positions shrink; balance grows -> positions grow
  (exact proportional coupling to the account wallet, no fixed bet).
- Stop distance no longer drives quantity; it only defines exit geometry.
- M2/M3/M4 margin-budget gates (live_margin_budget) remain the hard safety
  rails: one position <=25% equity margin, book <=55%, free >=25%.

Env overrides:
- ASTRA_MARGIN_FRAC  fraction of equity per position margin (default 0.10,
  clamp 0.02..0.30)
- ASTRA_LEVERAGE     fixed trade leverage (default 6, clamp 1..10 and broker
  max_leverage; feasibility vs stop distance applied by callers)
"""
from __future__ import annotations

import os
from decimal import ROUND_DOWN, Decimal

import logging

logger = logging.getLogger(__name__)

DEFAULT_MARGIN_FRAC = Decimal("0.10")
DEFAULT_LEVERAGE = 6
_LEV_CAP = 10  # mirror LiveBrokerConfig.max_leverage default


def _env_decimal(name: str, default: Decimal, lo: Decimal, hi: Decimal) -> Decimal:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        val = Decimal(raw)
    except Exception:
        return default
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except Exception:
        return default
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


def margin_frac() -> Decimal:
    """Fraction of total wallet equity committed as margin per position."""
    return _env_decimal("ASTRA_MARGIN_FRAC", DEFAULT_MARGIN_FRAC, Decimal("0.02"), Decimal("0.30"))


def sizing_leverage(cap: int | None = None) -> int:
    """Fixed leverage for margin sizing, clamped to [1, cap or _LEV_CAP]."""
    hi = _LEV_CAP if cap is None else max(1, min(int(cap), _LEV_CAP))
    return _env_int("ASTRA_LEVERAGE", DEFAULT_LEVERAGE, 1, hi)


def margin_budget(equity: Decimal | int | float | str) -> Decimal:
    """Margin budget for ONE position = wallet * MARGIN_FRAC (quantized 0.01).

    The proportional core: budget tracks the live account balance. Heat
    governor halving (caller) keeps drawdown protection.
    """
    try:
        eq = Decimal(str(equity))
    except Exception:
        return Decimal("0")
    if eq <= 0:
        return Decimal("0")
    return (eq * margin_frac()).quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def feasible_leverage(
    leverage: int,
    entry: Decimal,
    stop: Decimal,
    *,
    maintenance_margin_pct: float = 0.005,
) -> int:
    """Cap leverage so the stop is not inside the liquidation zone.

    lev_max = 1 / (stop_distance_pct + maintenance_margin) - 1.
    """
    try:
        e = Decimal(str(entry))
        s = Decimal(str(stop))
    except Exception:
        return max(1, int(leverage))
    if e <= 0:
        return max(1, int(leverage))
    dist_pct = abs(e - s) / e
    if dist_pct <= 0:
        return max(1, int(leverage))
    feasible = int(1.0 / (float(dist_pct) + maintenance_margin_pct)) - 1
    return max(1, min(int(leverage), feasible))


def qty_from_margin(
    margin: Decimal | int | float | str,
    entry: Decimal | int | float | str,
    leverage: int,
    step_size: Decimal | int | float | str = Decimal("0.001"),
) -> Decimal:
    """qty = margin * leverage / entry, floored to exchange step size."""
    try:
        m = Decimal(str(margin))
        e = Decimal(str(entry))
    except Exception:
        return Decimal("0")
    lev = max(1, int(leverage or 1))
    if m <= 0 or e <= 0:
        return Decimal("0")
    try:
        step = Decimal(str(step_size)) if step_size is not None else Decimal("0.001")
    except Exception:
        step = Decimal("0.001")
    if step <= 0:
        step = Decimal("0.001")
    raw = (m * Decimal(lev)) / e
    n = (raw / step).to_integral_value(rounding=ROUND_DOWN)
    return n * step


def planned_risk(
    qty: Decimal | int | float | str,
    entry: Decimal | int | float | str,
    stop: Decimal | int | float | str,
) -> Decimal:
    """Planned dollar risk of a sized position: qty * |entry - stop|.

    Recorded on the plan as `risk_budget` so post-fill D5 checks, PF
    accounting and R-multiples stay meaningful under margin sizing.
    """
    try:
        q = Decimal(str(qty))
        e = Decimal(str(entry))
        s = Decimal(str(stop))
    except Exception:
        return Decimal("0")
    if q <= 0 or e <= 0:
        return Decimal("0")
    return (q * abs(e - s)).quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def size_position(
    equity: Decimal | int | float | str,
    entry: Decimal | int | float | str,
    stop: Decimal | int | float | str,
    step_size: Decimal | int | float | str = Decimal("0.001"),
    *,
    leverage_cap: int | None = None,
    margin_frac_override: Decimal | None = None,
) -> dict[str, Decimal | int]:
    """Full proportional sizing for one candidate.

    Returns {"margin", "leverage", "qty", "risk"} — margin is the position
    margin in USDT, risk is planned dollar risk (qty * stop distance).
    """
    try:
        eq = Decimal(str(equity))
    except Exception:
        eq = Decimal("0")
    frac = margin_frac_override if margin_frac_override is not None else margin_frac()
    lev = feasible_leverage(sizing_leverage(leverage_cap), Decimal(str(entry)), Decimal(str(stop)))
    m = (eq * frac).quantize(Decimal("0.01"), rounding=ROUND_DOWN) if eq > 0 else Decimal("0")
    q = qty_from_margin(m, entry, lev, step_size)
    r = planned_risk(q, entry, stop)
    return {"margin": m, "leverage": lev, "qty": q, "risk": r}
