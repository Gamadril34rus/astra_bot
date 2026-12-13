#!/usr/bin/env python3
"""BingX-only 30d replay: current 4h channel vs alternating body channel.

The script is research-only. It fetches public USDT-M swap candles/funding,
simulates 15m execution with a 9h maximum hold, conservative stop-first
intrabar handling, taker fees, and funding. No orders are sent.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import requests

from astra_bot.research.alternating_channel import detect_alternating_channel
from astra_bot.strategies.zeus_channel_boundary import (
    ZeusChannelBoundaryConfig,
    ZeusChannelBoundaryStrategy,
)

BASE = "https://open-api.bingx.com"
KLINES = f"{BASE}/openApi/swap/v3/quote/klines"
FUNDING = f"{BASE}/openApi/swap/v2/quote/fundingRate"
INTERVALS = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000}
DEFAULT_SYMBOLS = ("BTC-USDT", "ETH-USDT", "SOL-USDT", "HYPE-USDT", "INJ-USDT")
TAKER_ROUND_TRIP = 0.001
PAPER_TP2_RR = 2.0
REQUEST_INTERVAL_SECONDS = 1.0 / float(os.environ.get("BINGX_RESEARCH_QPS", "0.2"))
MAX_HOLD_MS = 9 * 60 * 60 * 1000


def _request_json(session: requests.Session, url: str, params: dict[str, Any]) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(4):
        try:
            response = session.get(url, params=params, timeout=30)
            response.raise_for_status()
            payload = response.json()
            code = int(payload.get("code", -1))
            if code == 0:
                time.sleep(REQUEST_INTERVAL_SECONDS)
                return payload
            message = str(payload.get("msg") or payload)
            if code == 100410 or "100410" in message or "too frequent" in message.lower():
                if attempt == 3:
                    raise RuntimeError(f"BingX endpoint cooldown retries exhausted: {message}")
                time.sleep(300.0)
                continue
            raise RuntimeError(f"BingX API error: {message}")
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            time.sleep((1, 3, 8, 15)[attempt])
    raise RuntimeError(f"BingX request failed after retries: {last_error}")

def fetch_klines(
    session: requests.Session, symbol: str, interval: str, start_ms: int, end_ms: int
) -> list[dict[str, float]]:
    step = INTERVALS[interval]
    rows: dict[int, dict[str, float]] = {}
    cursor = start_ms
    while cursor <= end_ms:
        page_end = min(end_ms, cursor + step * 499)
        payload = _request_json(
            session,
            KLINES,
            {
                "symbol": symbol,
                "interval": interval,
                "startTime": cursor,
                "endTime": page_end,
                "limit": 500,
            },
        )
        data = payload.get("data") or []
        if isinstance(data, dict):
            data = data.get("klines", data.get("data", [])) or []
        for item in data:
            ts = int(item.get("time") or item.get("openTime") or 0)
            if not ts:
                continue
            rows[ts] = {
                "time": ts,
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"]),
            }
        cursor = page_end + 1
    return [rows[key] for key in sorted(rows)]


def fetch_funding(
    session: requests.Session, symbol: str, start_ms: int, end_ms: int
) -> list[dict[str, float]]:
    payload = _request_json(session, FUNDING, {"symbol": symbol, "limit": 1000})
    data = payload.get("data") or []
    if isinstance(data, dict):
        data = data.get("fundingRates", data.get("data", [])) or []
    result = []
    for item in data:
        ts = int(item.get("fundingTime") or item.get("time") or 0)
        if start_ms <= ts <= end_ms:
            result.append({"time": ts, "rate": float(item.get("fundingRate") or 0)})
    return sorted(result, key=lambda x: x["time"])


def _ema(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None
    alpha = 2.0 / (period + 1)
    result = values[0]
    for value in values[1:]:
        result = value * alpha + result * (1.0 - alpha)
    return result


def _hourly_bias(
    candles: list[dict[str, float]], timestamp_ms: int
) -> tuple[str, float]:
    closed = [x for x in candles if x["time"] + INTERVALS["1h"] <= timestamp_ms]
    closes = [x["close"] for x in closed]
    fast, slow = _ema(closes, 8), _ema(closes, 21)
    if fast is None or slow is None or slow <= 0:
        return "neutral", 0.0
    spread = (fast - slow) / slow
    return ("up" if spread > 0 else "down" if spread < 0 else "neutral"), spread


def _bias_aligned(bias: str, side: str) -> bool:
    return (side == "long" and bias == "up") or (side == "short" and bias == "down")


def _countertrend_confirmation(
    candles: list[dict[str, float]], index: int, side: str
) -> bool:
    if index < 2:
        return False
    current, previous = candles[index - 1], candles[index - 2]
    if side == "long":
        return current["close"] > current["open"] and current["close"] > previous["high"]
    return current["close"] < current["open"] and current["close"] < previous["low"]


def _simulate(
    candles: list[dict[str, float]],
    entry_index: int,
    side: str,
    entry: float,
    stop: float,
    target: float,
    funding: list[dict[str, float]],
) -> dict[str, Any] | None:
    risk = abs(entry - stop)
    if entry <= 0 or risk <= 0 or (side == "long" and not stop < entry < target) or (
        side == "short" and not target < entry < stop
    ):
        return None
    entry_time = int(candles[entry_index]["time"])
    end_index = entry_index
    while (
        end_index < len(candles)
        and int(candles[end_index]["time"]) < entry_time + MAX_HOLD_MS
    ):
        end_index += 1
    if entry_index >= end_index:
        return None
    exit_price, exit_time, reason = None, None, "max_hold"
    for bar in candles[entry_index:end_index]:
        if side == "long":
            stop_hit, target_hit = bar["low"] <= stop, bar["high"] >= target
        else:
            stop_hit, target_hit = bar["high"] >= stop, bar["low"] <= target
        if stop_hit:
            exit_price, exit_time, reason = stop, int(bar["time"] + INTERVALS["15m"]), "stop"
            break
        if target_hit:
            exit_price, exit_time, reason = target, int(bar["time"] + INTERVALS["15m"]), "target"
            break
    if exit_price is None:
        last = candles[end_index - 1]
        exit_price, exit_time = last["close"], int(last["time"] + INTERVALS["15m"])
    sign = 1.0 if side == "long" else -1.0
    gross_r = sign * (exit_price - entry) / risk
    fee_r = TAKER_ROUND_TRIP * entry / risk
    funding_rate = sum(
        item["rate"]
        for item in funding
        if int(candles[entry_index]["time"]) <= item["time"] < int(exit_time)
    )
    funding_r = sign * funding_rate * entry / risk
    net_r = gross_r - fee_r - funding_r
    return {
        "side": side,
        "entry_time": int(candles[entry_index]["time"]),
        "exit_time": exit_time,
        "entry": entry,
        "exit": exit_price,
        "stop": stop,
        "target": target,
        "reason": reason,
        "gross_r": gross_r,
        "fee_r": fee_r,
        "funding_r": funding_r,
        "net_r": net_r,
    }


def _summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    if not trades:
        return {"trades": 0, "wins": 0, "losses": 0, "net_r": 0.0, "pf": 0.0, "max_dd_r": 0.0}
    wins = [x["net_r"] for x in trades if x["net_r"] > 0]
    losses = [x["net_r"] for x in trades if x["net_r"] < 0]
    equity = peak = max_dd = 0.0
    for trade in trades:
        equity += trade["net_r"]
        peak = max(peak, equity)
        max_dd = min(max_dd, equity - peak)
    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": len(wins) / len(trades),
        "net_r": sum(x["net_r"] for x in trades),
        "avg_r": sum(x["net_r"] for x in trades) / len(trades),
        "pf": sum(wins) / abs(sum(losses)) if losses else float("inf"),
        "max_dd_r": max_dd,
        "fees_r": sum(x["fee_r"] for x in trades),
        "funding_r": sum(x["funding_r"] for x in trades),
    }


def _paper_strategy() -> ZeusChannelBoundaryStrategy:
    return ZeusChannelBoundaryStrategy(
        ZeusChannelBoundaryConfig(
            enabled=True,
            lookback=48,
            min_width_pct=0.01,
            max_width_pct=0.12,
            near_boundary_width_frac=0.20,
            use_parallel_clone=True,
            parallel_tol=0.25,
            min_rr=2.0,
            enable_breakout_hold=True,
            enable_breakout_retest=True,
            retest_atr_mult=0.15,
            min_hold_bars=2,
            max_hold_bars=5,
            min_stop_pct=0.01,
            require_htf_bias=True,
            tp1_rr=1.5,
            tp2_rr=2.0,
            tp1_fraction=0.4,
            tp2_fraction=0.6,
        )
    )


def _as_candles(rows: list[dict[str, float]]) -> list[SimpleNamespace]:
    return [
        SimpleNamespace(
            open=x["open"], high=x["high"], low=x["low"], close=x["close"]
        )
        for x in rows
    ]


def _new_channel_candidate(
    channel: dict[str, Any], price: float, elapsed_fraction: float
) -> tuple[str, float, float, float] | None:
    upper = float(channel["upper"]) + float(channel["upper_slope"]) * elapsed_fraction
    lower = float(channel["lower"]) + float(channel["lower_slope"]) * elapsed_fraction
    width = upper - lower
    if width <= 0:
        return None
    if price <= lower + 0.20 * width:
        side = "long"
        stop = min(lower * 0.997, price * 0.99)
        target = upper
    elif price >= upper - 0.20 * width:
        side = "short"
        stop = max(upper * 1.003, price * 1.01)
        target = lower
    else:
        return None
    risk = abs(price - stop)
    if risk <= 0 or abs(target - price) / risk < 2.0:
        return None
    return side, price, stop, target


def replay_symbol(
    symbol: str,
    four_h: list[dict[str, float]],
    one_h: list[dict[str, float]],
    fifteen_m: list[dict[str, float]],
    funding: list[dict[str, float]],
) -> tuple[dict[str, list[dict[str, Any]]], int]:
    strategy = _paper_strategy()
    variants = (
        "old_baseline",
        "old_1h_aligned",
        "old_countertrend_15m_confirm",
        "old_strong_opposition_veto",
        "alternating_body_channel",
        "alternating_channel_countertrend_confirm",
    )
    trades = {name: [] for name in variants}
    seen = {name: set() for name in variants}
    available_after = {name: 0 for name in variants}
    last_structure_ts = None
    structure: dict[str, Any] | None = None
    detected_count = 0
    closed_4h: list[dict[str, float]] = []
    h4_index = 0

    for index, bar in enumerate(fifteen_m):
        timestamp = int(bar["time"])
        while h4_index < len(four_h) and four_h[h4_index]["time"] + INTERVALS["4h"] <= timestamp:
            closed_4h.append(four_h[h4_index])
            h4_index += 1
        if len(closed_4h) < 48:
            continue
        structure_ts = int(closed_4h[-1]["time"])
        if structure_ts != last_structure_ts:
            structure = detect_alternating_channel(_as_candles(closed_4h))
            last_structure_ts = structure_ts
            if structure.get("found"):
                detected_count += 1

        price = float(bar["open"])
        diag = strategy.diagnose(_as_candles(closed_4h), current_price=price)
        old_candidate = None
        if diag.get("would_signal"):
            side = str(diag["direction"])
            stop = float(diag["stop"])
            risk = abs(price - stop)
            target = (
                price + risk * PAPER_TP2_RR
                if side == "long"
                else price - risk * PAPER_TP2_RR
            )
            old_candidate = (side, price, stop, target)
        alt_candidate = (
            _new_channel_candidate(
                structure,
                price,
                (timestamp - (structure_ts + INTERVALS["4h"])) / INTERVALS["4h"],
            )
            if structure and structure.get("found")
            else None
        )
        bias, spread = _hourly_bias(one_h, timestamp)
        confirm = {
            "long": _countertrend_confirmation(fifteen_m, index, "long"),
            "short": _countertrend_confirmation(fifteen_m, index, "short"),
        }

        candidates = {"old": old_candidate, "alt": alt_candidate}
        for name in variants:
            family = "alt" if name.startswith("alternating") else "old"
            candidate = candidates[family]
            if candidate is None:
                continue
            side, entry, stop, target = candidate
            if structure_ts in seen[name] or timestamp < available_after[name]:
                continue
            aligned = _bias_aligned(bias, side)
            allowed = True
            if name in {"old_1h_aligned"}:
                allowed = aligned
            elif name in {"old_countertrend_15m_confirm", "alternating_channel_countertrend_confirm"}:
                allowed = aligned or bias == "neutral" or confirm[side]
            elif name == "old_strong_opposition_veto":
                allowed = not (
                    (side == "long" and spread <= -0.005)
                    or (side == "short" and spread >= 0.005)
                )
            if not allowed:
                continue
            trade = _simulate(fifteen_m, index, side, entry, stop, target, funding)
            if trade is None:
                continue
            trade.update({"symbol": symbol, "variant": name, "bias_1h": bias, "ema_spread_1h_pct": spread * 100})
            trades[name].append(trade)
            seen[name].add(structure_ts)
            available_after[name] = int(trade["exit_time"])
    return trades, detected_count


def run(days: int, symbols: tuple[str, ...], output: Path) -> dict[str, Any]:
    session = requests.Session()
    end_ms = int(datetime.now(UTC).timestamp() * 1000)
    start_ms = end_ms - days * 24 * 60 * 60 * 1000
    all_trades: dict[str, list[dict[str, Any]]] = defaultdict(list)
    structures: dict[str, int] = {}
    for symbol in symbols:
        print(f"Downloading BingX {symbol}: 4h / 1h / 15m + funding", flush=True)
        four_h = fetch_klines(session, symbol, "4h", start_ms, end_ms)
        one_h = fetch_klines(session, symbol, "1h", start_ms, end_ms)
        fifteen_m = fetch_klines(session, symbol, "15m", start_ms, end_ms)
        funding = fetch_funding(session, symbol, start_ms, end_ms)
        print(
            f"  bars: 4h={len(four_h)} 1h={len(one_h)} 15m={len(fifteen_m)} funding={len(funding)}",
            flush=True,
        )
        symbol_trades, count = replay_symbol(symbol, four_h, one_h, fifteen_m, funding)
        structures[symbol] = count
        for variant, values in symbol_trades.items():
            all_trades[variant].extend(values)

    report: dict[str, Any] = {
        "source": "BingX USDT-M swap public klines + historical funding",
        "period_days": days,
        "start_utc": datetime.fromtimestamp(start_ms / 1000, UTC).isoformat(),
        "end_utc": datetime.fromtimestamp(end_ms / 1000, UTC).isoformat(),
        "symbols": list(symbols),
        "fee_round_trip": TAKER_ROUND_TRIP,
        "max_hold_hours": 9,
        "execution_model": {
            "entry": "next 15m bar open",
            "old_strategy_target": "2.0R, matching ZeusChannelBoundaryStrategy.evaluate",
            "alternating_channel_target": "opposite fitted channel boundary",
            "intrabar": "stop-first if stop and target touch the same 15m candle",
            "slippage": "not modeled",
            "live_exit_engine": "dynamic trailing/MAE/zone filters not modeled; this is an entry-edge screen",
        },
        "alternating_structures_detected": structures,
        "variants": {},
    }
    split_ms = start_ms + int(days * 2 / 3) * 24 * 60 * 60 * 1000
    for variant, values in all_trades.items():
        values.sort(key=lambda x: x["entry_time"])
        report["variants"][variant] = {
            "all": _summarize(values),
            "early_2_3": _summarize([x for x in values if x["entry_time"] < split_ms]),
            "late_1_3": _summarize([x for x in values if x["entry_time"] >= split_ms]),
            "by_symbol": {
                symbol: _summarize([x for x in values if x["symbol"] == symbol])
                for symbol in symbols
            },
            "trades": values,
        }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: {part: v[part] for part in ("all", "early_2_3", "late_1_3")} for k, v in report["variants"].items()}, indent=2), flush=True)
    print(f"Report saved: {output}", flush=True)
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--symbols", nargs="+", default=list(DEFAULT_SYMBOLS))
    parser.add_argument("--output", type=Path, default=Path("reports/research/alternating_channel_60d.json"))
    args = parser.parse_args()
    os.environ["ZEUS_RETEST_V1"] = "off"
    run(args.days, tuple(args.symbols), args.output)


if __name__ == "__main__":
    main()
