"""Historical BingX USDT-M indicator replay core (research-only).

Turns BingX kline rows into per-bar indicator history with the TU-style
reconstruction. This is a replay of ASTRA's own calculations on historical
exchange candles. It is explicitly NOT a Traders Union backtest: no historical
TU reference values exist in this pipeline, and none are invented.
"""
from __future__ import annotations

from itertools import pairwise
from typing import Any

import pandas as pd

from astra_bot.research.tu_indicator_history import (
    calculate_indicator_history,
    history_metadata,
)

REPLAY_SYMBOLS = ("BTC-USDT", "ETH-USDT", "SOL-USDT", "HYPE-USDT", "INJ-USDT")
REPLAY_TIMEFRAMES = ("5m", "15m", "30m", "1h", "4h", "1d", "1w")
TIMEFRAME_MS = {
    "5m": 5 * 60_000,
    "15m": 15 * 60_000,
    "30m": 30 * 60_000,
    "1h": 60 * 60_000,
    "4h": 4 * 60 * 60_000,
    "1d": 24 * 60 * 60_000,
    "1w": 7 * 24 * 60 * 60_000,
}
BINGX_KLINES_URL = "https://open-api.bingx.com/openApi/swap/v2/quote/klines"
PAGE_SIZE = 500


def _parse_kline_row(row: dict[str, Any]) -> dict[str, Any]:
    open_time = int(row["time"])
    return {
        "timestamp": open_time,
        "close_time": None,
        "open": float(row["open"]),
        "high": float(row["high"]),
        "low": float(row["low"]),
        "close": float(row["close"]),
        "volume": float(row.get("volume") or 0.0),
    }


def kline_rows_to_candles(
    rows: list[dict[str, Any]],
    *,
    timeframe: str,
    closed_only: bool = False,
) -> list[dict[str, Any]]:
    """Normalize BingX kline rows, deduplicate, and enforce monotonic order.

    BingX klines include the currently forming bar as the last row. With
    ``closed_only=True`` the trailing bar whose close time has not passed yet
    is dropped so only confirmed candles remain.
    """
    if timeframe not in TIMEFRAME_MS:
        raise ValueError(f"unsupported_timeframe:{timeframe}")
    step_ms = TIMEFRAME_MS[timeframe]
    parsed = [_parse_kline_row(row) for row in rows]
    by_time: dict[int, dict[str, Any]] = {}
    for candle in parsed:
        by_time[candle["timestamp"]] = candle
    ordered = [by_time[key] for key in sorted(by_time)]
    for previous, current in pairwise(ordered):
        if current["timestamp"] - previous["timestamp"] != step_ms:
            raise ValueError(
                "kline_gap_detected:"
                f"{timeframe}:{previous['timestamp']}->{current['timestamp']}"
            )
    if closed_only and ordered:
        import time as _time

        now_ms = int(_time.time() * 1000)
        ordered = [row for row in ordered if row["timestamp"] + step_ms <= now_ms]
    for candle in ordered:
        candle["close_time"] = candle["timestamp"] + step_ms
    if not ordered:
        raise ValueError("no_candles_after_normalisation")
    return ordered


async def fetch_bingx_klines(
    session: Any,
    *,
    symbol: str,
    interval: str,
    bars: int,
) -> list[dict[str, Any]]:
    """Fetch up to ``bars`` klines ending at the newest bar (read-only)."""
    if interval not in TIMEFRAME_MS:
        raise ValueError(f"unsupported_interval:{interval}")
    if bars < 1:
        raise ValueError("bars_must_be_positive")
    collected: dict[int, dict[str, Any]] = {}
    end_time: int | None = None
    while len(collected) < bars:
        params: dict[str, Any] = {
            "symbol": symbol,
            "interval": interval,
            "limit": PAGE_SIZE,
        }
        if end_time is not None:
            params["endTime"] = end_time
        async with session.get(BINGX_KLINES_URL, params=params) as response:
            if response.status != 200:
                body = (await response.text())[:240]
                raise RuntimeError(f"bingx_klines_http_{response.status}:{body}")
            payload = await response.json(content_type=None)
        if not isinstance(payload, dict) or payload.get("code") != 0:
            raise RuntimeError(f"bingx_klines_api_error:{str(payload)[:240]}")
        rows = payload.get("data") or []
        if not rows:
            break
        fresh = 0
        for row in rows:
            stamp = int(row["time"])
            if stamp not in collected:
                collected[stamp] = row
                fresh += 1
        earliest = min(int(row["time"]) for row in rows)
        if end_time is not None and earliest >= end_time:
            break
        if fresh == 0:
            break
        end_time = earliest - 1
    ordered = [collected[key] for key in sorted(collected)]
    return ordered[-bars:]


def build_replay_history(candles: list[dict[str, Any]]) -> pd.DataFrame:
    """Per-bar indicator history from closed candles (no future bars used)."""
    return calculate_indicator_history(candles)


def replay_manifest(
    *,
    symbol: str,
    timeframe: str,
    history: pd.DataFrame,
    source: str = "bingx_usdm_public_klines",
) -> dict[str, Any]:
    """Describe one replay artifact without claiming TU parity."""
    metadata = history_metadata(history)
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "source": source,
        "bar_count": metadata["bar_count"],
        "first_open_time_utc": metadata["first_open_time_utc"],
        "last_open_time_utc": metadata["last_open_time_utc"],
        "indicator_value_columns": metadata["indicator_value_columns"],
        "indicator_status_columns": metadata["indicator_status_columns"],
        "tu_status_columns": metadata["tu_status_columns"],
        "status_calibrated": False,
        "entry_eligible": False,
        "is_tu_backtest": False,
        "label": "bingx_indicator_replay_not_a_tu_backtest",
        "note": (
            "historical TU reference values are absent by design; "
            "this replay cannot validate TU formula equivalence"
        ),
    }
