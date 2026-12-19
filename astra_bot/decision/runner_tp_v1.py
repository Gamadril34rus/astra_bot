"""astra_flow v6 (owner 19.12) — exchange runner-TP leg.

Validated on the 2.6y faithful sim (19 pairs, Binance Vision 1h/4h, fees
0.05%/side, caps 5/3): the exit ladder TP1 1.2R×30% + runner 2.0R×70%
lifts WR 32%→39.5%, cuts max DD −81R→−50R and keeps PF ≈1.05 with every
year ≥1.0 — versus pure-trail runners that gave back the 1.3–2.2R MFE
tail (live WLD/ENA/AAVE cases 18–19.12).

Design: ONE extra TAKE_PROFIT_MARKET order with close_position=True at
entry ± ZEUS_RUNNER_TP_RR × R, placed right after the entry + its STOP +
the 30% TP1 leg (open_with_protection). closePosition semantics keep the
qty problem away: the order closes whatever remains when it triggers
(the TP1 leg at the nearer 1.2R level fills first on the way up).

Safety:
- ZEUS_RUNNER_TP_RR unset/garbage/out-of-range → no-op (legacy profile);
- rejected placement is NON-FATAL: the exchange STOP (closePosition)
  still protects the whole position and the runner simply falls back to
  the trail profile (same geometry the v5 validation approved);
- leftover orders are cleaned by the existing sync/flat flows that
  already cancel stale protective orders for closed symbols.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

logger = logging.getLogger(__name__)


def runner_tp_rr() -> Decimal | None:
    """ZEUS_RUNNER_TP_RR → Decimal in (0, 5]; None when unset/invalid."""
    import os

    raw = (os.environ.get("ZEUS_RUNNER_TP_RR") or "").strip()
    if not raw:
        return None
    try:
        rr = Decimal(raw)
    except Exception:
        return None
    if rr <= 0 or rr > Decimal("5"):
        return None
    return rr


async def place_runner_tp(
    broker: Any,
    *,
    symbol: str,
    side: str,
    entry: Decimal,
    initial_stop: Decimal,
    qty: Decimal,
) -> dict[str, Any]:
    """Place the runner TAKE_PROFIT (closePosition) leg for a fresh entry.

    Called from live_arm_wiring right after a successful
    broker.open_with_protection — the entry, its STOP and the 30% TP1 leg
    are already on the exchange at that point. Never raises: failures are
    journaled and returned.
    """
    from astra_bot.decision.live_broker import unique_client_order_id

    rr = runner_tp_rr()
    if rr is None:
        return {"status": "off"}
    try:
        entry = Decimal(str(entry))
        stop0 = Decimal(str(initial_stop))
        qty = Decimal(str(qty))
    except Exception:
        return {"status": "bad_args"}
    risk = abs(entry - stop0)
    if risk <= 0 or qty <= 0:
        return {"status": "bad_args"}
    side_l = str(side or "").lower()
    if side_l not in ("long", "short"):
        return {"status": "bad_side"}
    if side_l == "long":
        price = entry + risk * rr
        order_side, ps = "SELL", "LONG"
    else:
        price = entry - risk * rr
        order_side, ps = "BUY", "SHORT"
    if price <= 0:
        return {"status": "bad_price"}
    try:
        order = await broker.client.place_order(
            symbol=symbol,
            side=order_side,
            order_type="TAKE_PROFIT_MARKET",
            quantity=qty,  # closePosition closes the remainder; qty is API-required
            stop_price=price,
            position_side=ps,
            reduce_only=False,
            close_position=True,
            client_order_id=unique_client_order_id(symbol, "rt"),
        )
        logger.info(
            "runner_tp_v1 %s %s leg @ %s (rr=%s, closePosition)",
            symbol, side_l, price, rr,
        )
        return {
            "status": "placed",
            "order_id": str(getattr(order, "id", None) or ""),
            "price": str(price),
        }
    except Exception as exc:
        # Non-fatal by design: STOP protects everything; runner falls back
        # to the trail profile. Journal for the owner dashboard.
        try:
            from astra_bot.decision.live_arm_wiring import append_journal

            append_journal({
                "event": "runner_tp_v1_failed",
                "symbol": symbol,
                "side": side_l,
                "tp": str(price),
                "rr": float(rr),
                "error": f"{type(exc).__name__}: {exc}",
                "ts": __import__("time").time(),
            })
        except Exception:
            pass
        logger.warning("runner_tp_v1 %s failed: %s", symbol, exc)
        return {"status": "failed", "error": str(exc)[:200]}
