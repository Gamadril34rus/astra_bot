"""Build fail-closed TU consensus entries from fresh TU votes and BingX candles.

This module only creates candidate rows for the existing VST arm executor.
It never places orders. Direction comes from Traders Union 30m/1h consensus;
entry, stop and target references come exclusively from BingX 15m candles.
"""
from __future__ import annotations

import json
import math
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from astra_bot.decision.tu_signal_consensus import (
    DEFAULT_THRESHOLD,
    evaluate_consensus,
    parse_timeframe_votes,
)

LATEST_PATH = Path("models/tu_signal_latest.json")
TU_STRATEGY = "tu_technical_consensus"
MAX_SNAPSHOT_AGE_SEC = 15 * 60
MAX_CANDLE_AGE_SEC = 15 * 60
ATR_PERIOD = 14
SWING_LOOKBACK = 12
ATR_STOP_MULTIPLE = 1.4
MIN_STOP_PCT = 0.01
TARGET_R_MULTIPLE = 2.0
SUPPORTED_SYMBOLS = ("BTC-USDT", "ETH-USDT", "SOL-USDT", "HYPE-USDT", "INJ-USDT")


def _value(row: Any, *names: str) -> float | None:
    for name in names:
        raw = row.get(name) if isinstance(row, dict) else getattr(row, name, None)
        if raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(value):
            return value
    return None


def _iso_timestamp(value: Any) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        # A naive timestamp would be interpreted in the runner's local timezone,
        # making freshness depend on the machine rather than the source.
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def _snapshot_capture_time(snapshot: dict[str, Any]) -> float | None:
    """Read the timestamp schema written by the TU poller, with legacy fallback."""
    return _iso_timestamp(snapshot.get("capture_time_utc")) or _iso_timestamp(
        snapshot.get("fetched_at")
    )


def _load_latest(path: Path = LATEST_PATH) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _true_ranges(candles: list[Any]) -> list[float]:
    ranges: list[float] = []
    previous_close: float | None = None
    for candle in candles:
        high = _value(candle, "high", "high_price", "h")
        low = _value(candle, "low", "low_price", "l")
        close = _value(candle, "close", "close_price", "c")
        if high is None or low is None or close is None or high < low or low <= 0:
            raise ValueError("invalid_15m_ohlc")
        tr = high - low
        if previous_close is not None:
            tr = max(tr, abs(high - previous_close), abs(low - previous_close))
        ranges.append(tr)
        previous_close = close
    return ranges


def build_tu_candidate(
    symbol: str,
    snapshot: dict[str, Any],
    candles: list[Any],
    *,
    now: float | None = None,
    threshold: float = DEFAULT_THRESHOLD,
) -> dict[str, Any] | None:
    """Pure candidate builder; returns None whenever source/market data is unsafe."""
    now = time.time() if now is None else float(now)
    fetched_at = _snapshot_capture_time(snapshot)
    if fetched_at is None or fetched_at > now + 5 or now - fetched_at > MAX_SNAPSHOT_AGE_SEC:
        return None
    provider_bar_close = _iso_timestamp(snapshot.get("provider_bar_close_time_utc"))
    if (
        snapshot.get("alignment_verified") is not True
        or provider_bar_close is None
        or provider_bar_close > fetched_at + 5
    ):
        return None
    if len(candles) < 2:
        return None

    tf_payload = snapshot.get("timeframes")
    if not isinstance(tf_payload, dict):
        return None
    try:
        votes = {
            timeframe: parse_timeframe_votes(tf_payload[timeframe])
            for timeframe in ("30m", "1h")
        }
        decision = evaluate_consensus(votes, threshold=threshold)
    except (KeyError, TypeError, ValueError):
        return None
    if not decision.accepted or decision.side not in {"long", "short"}:
        return None

    # BingX may include the currently forming candle, but it can also return
    # only closed bars. Select the latest confirmed 15m candle by its timestamp
    # instead of blindly discarding the final row.
    now_ms = int(now * 1000)
    forming_bar_open_ms = now_ms // (15 * 60 * 1000) * (15 * 60 * 1000)
    expected_closed_open_ms = forming_bar_open_ms - 15 * 60 * 1000

    def _open_time_ms(candle: Any) -> int | None:
        raw = _value(candle, "open_time", "time", "timestamp", "ts")
        if raw is None or raw <= 0:
            return None
        return int(raw * 1000 if raw < 1e10 else raw)

    latest_open_ms = _open_time_ms(candles[-1])
    if latest_open_ms == forming_bar_open_ms:
        forming_candle_present = True
        closed = candles[:-1]
    elif latest_open_ms == expected_closed_open_ms:
        forming_candle_present = False
        closed = candles
    else:
        return None

    if len(closed) < max(ATR_PERIOD + 1, SWING_LOOKBACK):
        return None
    last = closed[-1]
    closed_open_ms = _open_time_ms(last)
    if closed_open_ms != expected_closed_open_ms:
        return None
    open_time = closed_open_ms / 1000.0
    close_time = open_time + 15 * 60
    if close_time > now + 5 or now - close_time >= MAX_CANDLE_AGE_SEC:
        return None

    # The 30m and 1h TU votes can share one provider close only on an hourly
    # boundary. Require that timestamp to match the confirmed BingX 15m close;
    # a caller-provided alignment flag alone is not sufficient evidence.
    if (
        int(provider_bar_close * 1000) != int(close_time * 1000)
        or int(close_time) % 3600 != 0
    ):
        return None

    # Use the forming bar's latest close as the entry reference when present;
    # otherwise the last confirmed close is the freshest available price.
    entry_candle = candles[-1] if forming_candle_present else last
    entry = _value(entry_candle, "close", "close_price", "c")
    if entry is None or entry <= 0:
        return None

    try:
        tr = _true_ranges(closed[-(ATR_PERIOD + 1):])
    except ValueError:
        return None
    atr = sum(tr[-ATR_PERIOD:]) / ATR_PERIOD
    if not math.isfinite(atr) or atr <= 0:
        return None

    swing = closed[-SWING_LOOKBACK:]
    lows = [_value(c, "low", "low_price", "l") for c in swing]
    highs = [_value(c, "high", "high_price", "h") for c in swing]
    if any(v is None or v <= 0 for v in lows + highs):
        return None
    buffer = max(atr * 0.15, entry * 0.001)
    minimum_distance = max(atr * ATR_STOP_MULTIPLE, entry * MIN_STOP_PCT)
    if decision.side == "long":
        stop = min(min(lows) - buffer, entry - minimum_distance)
        if not 0 < stop < entry:
            return None
        risk = entry - stop
        target = entry + risk * TARGET_R_MULTIPLE
    else:
        stop = max(max(highs) + buffer, entry + minimum_distance)
        if not stop > entry:
            return None
        risk = stop - entry
        target = entry - risk * TARGET_R_MULTIPLE
        if target <= 0:
            return None

    # Require expected reward to cover a conservative 0.10% round-trip fee
    # allowance plus 0.05% round-trip slippage allowance.
    estimated_cost = entry * 0.0015
    net_reward = abs(target - entry) - estimated_cost
    net_risk = risk + estimated_cost
    if net_reward <= 0 or net_reward / net_risk < 1.7:
        return None

    strict_shares = [
        float(decision.timeframe_metrics[tf]["strict_share"])
        for tf in ("30m", "1h")
    ]
    confidence = min(strict_shares)
    fingerprint = str(snapshot.get("fingerprint") or "").strip()
    if len(fingerprint) < 16:
        return None
    signal_id = f"TU|{symbol}|{decision.side}|{fingerprint[:24]}"
    return {
        "signal_id": signal_id,
        "symbol": symbol,
        "side": decision.side,
        "entry": entry,
        "stop": stop,
        "tp": target,
        "ts": fetched_at,
        "retest_ts": int(open_time * 1000),
        "strategy": TU_STRATEGY,
        "confidence": confidence,
        "prior_r": round(net_reward / net_risk, 4),
        "source": "traders_union",
        "source_fingerprint": fingerprint,
        "source_fetched_at": snapshot.get("capture_time_utc") or snapshot.get("fetched_at"),
        "source_timeframes": decision.timeframe_metrics,
        "execution_timeframe": "15m",
        "atr_15m": atr,
        "stop_policy": "max(1.4_ATR,1pct,swing_12_plus_buffer)",
        "target_policy": "2R_before_estimated_costs",
    }


async def produce_tu_pending(
    client: Any,
    *,
    symbols: tuple[str, ...] | list[str] = SUPPORTED_SYMBOLS,
    latest_path: Path = LATEST_PATH,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Return TU candidates only when explicitly enabled on VST, never mainnet."""
    enabled = (os.environ.get("TU_DEMO_ENABLED") or "").strip().lower() in {"1", "true", "yes", "on"}
    vst = (os.environ.get("ZEUS_VST") or "").strip() == "1"
    mainnet = (os.environ.get("ZEUS_MAINNET") or "").strip() == "1"
    if not enabled or not vst or mainnet:
        return []

    latest = _load_latest(latest_path)
    snapshots = latest.get("snapshots")
    if not isinstance(snapshots, dict):
        return []
    rows: list[dict[str, Any]] = []
    for symbol in symbols:
        snapshot = snapshots.get(symbol)
        if not isinstance(snapshot, dict):
            continue
        try:
            candles = await client.get_candles(symbol, "15m", limit=80)
        except Exception:
            continue
        row = build_tu_candidate(symbol, snapshot, list(candles or []), now=now)
        if row is not None:
            rows.append(row)
    return rows
