"""Research-only OHLC backtest mechanics for externally supplied, calibrated signals.

This module does not reconstruct TU signals, scrape providers, or enable trading.
Signals are accepted only when their producer explicitly marks both calibration
and entry eligibility true. All timestamps are UTC epoch milliseconds.
"""
from __future__ import annotations

import itertools
import math
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timezone
from dataclasses import asdict, dataclass
from typing import Any

BAR_INTERVAL_MS = 15 * 60 * 1000
MAX_HOLD_MS = 9 * 60 * 60 * 1000


@dataclass(frozen=True)
class BacktestConfig:
    stop_pct: float
    take_profit_pct: float
    fee_rate: float = 0.0005
    slippage_rate: float = 0.0
    max_hold_ms: int = MAX_HOLD_MS

    def __post_init__(self) -> None:
        if not 0 < self.stop_pct < 1:
            raise ValueError("stop_pct_must_be_between_zero_and_one")
        if not 0 < self.take_profit_pct < 1:
            raise ValueError("take_profit_pct_must_be_between_zero_and_one")
        if not 0 <= self.fee_rate < 1:
            raise ValueError("fee_rate_must_be_between_zero_and_one")
        if not 0 <= self.slippage_rate < 1:
            raise ValueError("slippage_rate_must_be_between_zero_and_one")
        if not 0 < self.max_hold_ms <= MAX_HOLD_MS or self.max_hold_ms % BAR_INTERVAL_MS:
            raise ValueError("max_hold_must_be_a_15m_multiple_and_no_more_than_9h")


def _timestamp(row: dict[str, Any], key: str) -> int:
    value = row.get(key)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or int(value) != value
    ):
        raise ValueError(f"invalid_timestamp:{key}")
    return int(value)


def _price(row: dict[str, Any], key: str) -> float:
    value = float(row[key])
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"invalid_price:{key}")
    return value


def simulate(
    candles: Iterable[dict[str, Any]],
    signals: Iterable[dict[str, Any]],
    funding: Iterable[dict[str, Any]],
    config: BacktestConfig,
) -> dict[str, Any]:
    """Simulate 15m entries/exits; stop wins when stop and target touch together.

    Candle keys: open_time_ms, close_time_ms, open, high, low, close.
    Signal keys: available_at_ms, side ('long'|'short'), status_calibrated,
    entry_eligible. The signal becomes actionable only at/after available_at_ms;
    entry is at the next candle open, never at the signal candle close.
    Funding keys: funding_time_ms, funding_rate. Positive funding is paid by longs
    and received by shorts. Mark price is the latest completed candle close.
    """
    bars = sorted(list(candles), key=lambda row: _timestamp(row, "open_time_ms"))
    events = sorted(list(funding), key=lambda row: _timestamp(row, "funding_time_ms"))
    if not bars:
        raise ValueError("empty_candle_series")
    for row in bars:
        if _timestamp(row, "close_time_ms") - _timestamp(row, "open_time_ms") != BAR_INTERVAL_MS:
            raise ValueError("candles_must_be_native_15m")
    for left, right in itertools.pairwise(bars):
        if _timestamp(right, "open_time_ms") != _timestamp(left, "close_time_ms"):
            raise ValueError("candle_gap_or_overlap")
    for row in bars:
        opened, high, low, close = (
            _price(row, name) for name in ("open", "high", "low", "close")
        )
        if high < max(opened, close) or low > min(opened, close) or high < low:
            raise ValueError("invalid_candle_ohlc")
        if _timestamp(row, "close_time_ms") <= _timestamp(row, "open_time_ms"):
            raise ValueError("invalid_candle_interval")

    accepted: list[dict[str, Any]] = []
    rejected = 0
    for signal in sorted(list(signals), key=lambda row: _timestamp(row, "available_at_ms")):
        if signal.get("status_calibrated") is not True or signal.get("entry_eligible") is not True:
            rejected += 1
            continue
        if signal.get("side") not in ("long", "short"):
            rejected += 1
            continue
        accepted.append(signal)

    trades: list[dict[str, Any]] = []
    used_entry_times: set[int] = set()
    next_available_entry_time = -1
    for signal in accepted:
        available = _timestamp(signal, "available_at_ms")
        entry_index = next(
            (i for i, bar in enumerate(bars) if _timestamp(bar, "open_time_ms") >= available),
            None,
        )
        if entry_index is None:
            continue
        entry_bar = bars[entry_index]
        entry_time = _timestamp(entry_bar, "open_time_ms")
        if entry_time in used_entry_times or entry_time < next_available_entry_time:
            continue
        used_entry_times.add(entry_time)
        side = signal["side"]
        direction = 1 if side == "long" else -1
        raw_entry = _price(entry_bar, "open")
        entry = raw_entry * (1 + config.slippage_rate * direction)
        stop = entry * (1 - direction * config.stop_pct)
        target = entry * (1 + direction * config.take_profit_pct)
        deadline = entry_time + config.max_hold_ms
        exit_price = None
        exit_time = None
        exit_reason = "max_hold"
        for bar in bars[entry_index:]:
            opened = _timestamp(bar, "open_time_ms")
            closed = _timestamp(bar, "close_time_ms")
            if opened > deadline:
                break
            high, low = _price(bar, "high"), _price(bar, "low")
            stop_hit = low <= stop if direction == 1 else high >= stop
            target_hit = high >= target if direction == 1 else low <= target
            if stop_hit:
                bar_open = _price(bar, "open")
                stop_fill = min(stop, bar_open) if direction == 1 else max(stop, bar_open)
                exit_price, exit_time, exit_reason = stop_fill, closed, "stop"
                break
            if target_hit:
                bar_open = _price(bar, "open")
                target_fill = max(target, bar_open) if direction == 1 else min(target, bar_open)
                exit_price, exit_time, exit_reason = target_fill, closed, "take_profit"
                break
            if closed >= deadline:
                exit_price, exit_time = _price(bar, "close"), closed
                break
        if exit_price is None:
            last = next((bar for bar in reversed(bars) if _timestamp(bar, "close_time_ms") <= deadline), None)
            if last is None:
                continue
            exit_price, exit_time = _price(last, "close"), _timestamp(last, "close_time_ms")
        exit_price *= 1 - config.slippage_rate * direction

        gross = direction * (exit_price - entry)
        entry_notional = entry
        exit_notional = exit_price
        fees = config.fee_rate * (entry_notional + exit_notional)
        funding_cost = 0.0
        funding_count = 0
        for event in events:
            funding_time = _timestamp(event, "funding_time_ms")
            if entry_time < funding_time <= int(exit_time):
                mark = next(
                    (_price(bar, "close") for bar in reversed(bars)
                     if _timestamp(bar, "close_time_ms") <= funding_time),
                    None,
                )
                if mark is None:
                    raise ValueError(f"funding_mark_unavailable:{funding_time}")
                rate = float(event["funding_rate"])
                if not math.isfinite(rate):
                    raise ValueError(f"invalid_funding_rate:{funding_time}")
                funding_cost += direction * rate * mark
                funding_count += 1
        net = gross - fees - funding_cost
        next_available_entry_time = int(exit_time)
        trades.append({
            "side": side,
            "entry_time_ms": entry_time,
            "exit_time_ms": int(exit_time),
            "entry_price": entry,
            "exit_price": exit_price,
            "exit_reason": exit_reason,
            "gross_pnl_per_unit": gross,
            "fees_per_unit": fees,
            "funding_cost_per_unit": funding_cost,
            "funding_events": funding_count,
            "net_pnl_per_unit": net,
            "return_on_entry_notional": net / entry,
        })

    wins = [trade for trade in trades if trade["return_on_entry_notional"] > 0]
    losses = [trade for trade in trades if trade["return_on_entry_notional"] < 0]
    gross_profit = sum(t["return_on_entry_notional"] for t in wins)
    gross_loss = -sum(t["return_on_entry_notional"] for t in losses)
    equity, peak, max_drawdown = 1.0, 1.0, 0.0
    monthly = defaultdict(lambda: {"trade_count": 0, "wins": 0, "net_return_sum": 0.0})
    for trade in trades:
        trade_return = trade["return_on_entry_notional"]
        equity *= max(0.0, 1.0 + trade_return)
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, (peak - equity) / peak if peak else 0.0)
        month = datetime.fromtimestamp(trade["exit_time_ms"] / 1000, tz=timezone.utc).strftime("%Y-%m")
        monthly[month]["trade_count"] += 1
        monthly[month]["wins"] += int(trade_return > 0)
        monthly[month]["net_return_sum"] += trade_return
    for stats in monthly.values():
        stats["win_rate"] = stats["wins"] / stats["trade_count"]
    return {
        "mode": "mechanics_only_calibrated_signal_input",
        "exchange": "BingX USDT-M perpetual swaps",
        "entry_timeframe": "15m",
        "max_hold_ms": config.max_hold_ms,
        "stop_first_on_intrabar_collision": True,
        "signals_rejected_unverified": rejected,
        "trade_count": len(trades),
        "win_rate": len(wins) / len(trades) if trades else None,
        "profit_factor": gross_profit / gross_loss if gross_loss else None,
        "profit_factor_undefined_no_losses": gross_loss == 0,
        "expectancy_per_trade_return": sum(t["return_on_entry_notional"] for t in trades) / len(trades) if trades else None,
        "max_drawdown_fraction": max_drawdown,
        "monthly": dict(sorted(monthly.items())),
        "total_fees_per_unit": sum(t["fees_per_unit"] for t in trades),
        "total_funding_cost_per_unit": sum(t["funding_cost_per_unit"] for t in trades),
        "config": asdict(config),
        "trades": trades,
        "provider_parity_verified": False,
        "trading_enabled": False,
    }
