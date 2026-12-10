"""CSV adapters for the research-only TU mechanics backtest.

Maps the checked-in BingX USDT-M archive schema into tu_backtest_engine inputs.
It does not create, calibrate, or infer trading signals.
"""
from __future__ import annotations

import csv
import itertools
import math
from pathlib import Path
from typing import Any

from astra_bot.research.tu_backtest_engine import BAR_INTERVAL_MS


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"missing_csv_header:{path}")
        return list(reader)


def load_bingx_15m_csv(path: Path) -> list[dict[str, Any]]:
    """Load native archive candles; derive close_time from the documented 15m interval."""
    rows = _rows(path)
    required = {"open_time", "open", "high", "low", "close"}
    missing = required.difference(rows[0] if rows else {})
    if missing:
        raise ValueError(f"missing_candle_columns:{','.join(sorted(missing))}")
    candles: list[dict[str, Any]] = []
    for row in rows:
        try:
            open_time = int(row["open_time"])
            candle = {
                "open_time_ms": open_time,
                "close_time_ms": open_time + BAR_INTERVAL_MS,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
            }
        except (TypeError, ValueError, KeyError) as exc:
            raise ValueError(f"invalid_candle_row:{path}:{row}") from exc
        if not all(math.isfinite(candle[key]) and candle[key] > 0 for key in ("open", "high", "low", "close")):
            raise ValueError(f"invalid_candle_price:{path}:{open_time}")
        if (
            candle["high"] < max(candle["open"], candle["close"])
            or candle["low"] > min(candle["open"], candle["close"])
            or candle["high"] < candle["low"]
        ):
            raise ValueError(f"invalid_candle_ohlc:{path}:{open_time}")
        candles.append(candle)
    candles.sort(key=lambda item: item["open_time_ms"])
    if not candles:
        raise ValueError(f"empty_candle_archive:{path}")
    if len({item["open_time_ms"] for item in candles}) != len(candles):
        raise ValueError(f"duplicate_candle_open_time:{path}")
    for left, right in itertools.pairwise(candles):
        if right["open_time_ms"] != left["close_time_ms"]:
            raise ValueError(f"candle_gap_or_overlap:{path}:{left['open_time_ms']}:{right['open_time_ms']}")
    return candles


def load_funding_csv(path: Path, symbol: str) -> list[dict[str, Any]]:
    rows = _rows(path)
    required = {"symbol", "funding_time_ms", "funding_rate"}
    missing = required.difference(rows[0] if rows else {})
    if missing:
        raise ValueError(f"missing_funding_columns:{','.join(sorted(missing))}")
    events = []
    normalized = symbol.replace("-", "").upper()
    for row in rows:
        if row["symbol"].replace("-", "").upper() != normalized:
            continue
        try:
            timestamp = int(row["funding_time_ms"])
            rate = float(row["funding_rate"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid_funding_row:{row}") from exc
        if not math.isfinite(rate):
            raise ValueError(f"invalid_funding_rate:{timestamp}")
        events.append({"funding_time_ms": timestamp, "funding_rate": rate})
    events.sort(key=lambda item: item["funding_time_ms"])
    if len({item["funding_time_ms"] for item in events}) != len(events):
        raise ValueError(f"duplicate_funding_timestamp:{symbol}")
    return events


def load_signal_csv(path: Path, symbol: str) -> list[dict[str, Any]]:
    """Load externally produced signals; strict booleans prevent truthy-string bypasses."""
    rows = _rows(path)
    required = {"symbol", "available_at_ms", "side", "status_calibrated", "entry_eligible"}
    missing = required.difference(rows[0] if rows else {})
    if missing:
        raise ValueError(f"missing_signal_columns:{','.join(sorted(missing))}")
    normalized = symbol.replace("-", "").upper()
    signals = []
    for row in rows:
        if row["symbol"].replace("-", "").upper() != normalized:
            continue
        calibrated = row["status_calibrated"].strip().lower()
        eligible = row["entry_eligible"].strip().lower()
        if calibrated not in {"true", "false"} or eligible not in {"true", "false"}:
            raise ValueError(f"invalid_signal_boolean:{row}")
        try:
            available_at = int(row["available_at_ms"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid_signal_timestamp:{row}") from exc
        signals.append({
            "available_at_ms": available_at,
            "side": row["side"].strip().lower(),
            "status_calibrated": calibrated == "true",
            "entry_eligible": eligible == "true",
        })
    signals.sort(key=lambda item: item["available_at_ms"])
    return signals
