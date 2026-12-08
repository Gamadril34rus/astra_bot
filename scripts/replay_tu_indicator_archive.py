#!/usr/bin/env python3
"""Replay archived BingX USDT-M candles through the research-only TU indicator panel.

This tool performs no network access and never changes trading configuration.
It fails closed on missing files, duplicate/misaligned timestamps, malformed OHLCV,
or gaps unless the caller explicitly requests a gap-tolerant research report.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from itertools import pairwise
from pathlib import Path
from typing import Any

from astra_bot.research.tu_indicator_reconstruction import analyse

TIMEFRAME_MS = {
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
    "1w": 604_800_000,
}
DEFAULT_SYMBOLS = ("BTC-USDT", "ETH-USDT", "SOL-USDT", "HYPE-USDT", "INJ-USDT")
DEFAULT_TIMEFRAMES = ("5m", "15m", "30m", "1h", "4h", "1d", "1w")
WEEK_ALIGNMENT_OFFSET_MS = 4 * 24 * 60 * 60 * 1000


def load_archive_csv(path: Path, timeframe: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Read one archive CSV and reconstruct explicit close timestamps in ms."""
    if timeframe not in TIMEFRAME_MS:
        raise ValueError(f"unsupported_timeframe:{timeframe}")
    if not path.is_file():
        raise FileNotFoundError(f"archive_not_found:{path}")
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    interval = TIMEFRAME_MS[timeframe]
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"open_time", "open", "high", "low", "close"}
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"archive_missing_columns:{','.join(sorted(missing))}:{path}")
        for line_number, raw in enumerate(reader, start=2):
            try:
                opened = int(raw["open_time"])
                if opened in seen:
                    raise ValueError(f"duplicate_open_time:{opened}:line={line_number}")
                alignment_offset = WEEK_ALIGNMENT_OFFSET_MS if timeframe == "1w" else 0
                if opened < 0 or (opened - alignment_offset) % interval:
                    raise ValueError(f"misaligned_open_time:{opened}:line={line_number}")
                seen.add(opened)
                values = {
                    name: float(raw[name])
                    for name in ("open", "high", "low", "close")
                }
                volume = float(raw.get("volume") or 0.0)
                if not all(math.isfinite(value) and value > 0 for value in values.values()):
                    raise ValueError("invalid_price")
                if values["low"] > min(values["open"], values["close"]):
                    raise ValueError("invalid_low")
                if values["high"] < max(values["open"], values["close"]):
                    raise ValueError("invalid_high")
                if values["high"] < values["low"]:
                    raise ValueError("invalid_high_low_range")
                if not math.isfinite(volume) or volume < 0:
                    raise ValueError("invalid_volume")
                row: dict[str, Any] = {
                    "timestamp": opened,
                    "close_time": opened + interval,
                    **values,
                    "volume": volume,
                }
            except (TypeError, ValueError) as exc:
                if str(exc).startswith("duplicate_open_time"):
                    raise
                raise ValueError(f"invalid_archive_row:{path}:line={line_number}:{exc}") from exc
            rows.append(row)
    if not rows:
        raise ValueError(f"empty_archive:{path}")
    rows.sort(key=lambda item: item["timestamp"])
    gaps: list[dict[str, int]] = []
    for left, right in pairwise(rows):
        delta = right["timestamp"] - left["timestamp"]
        if delta > interval:
            gaps.append({
                "after_open_time": left["timestamp"],
                "before_open_time": right["timestamp"],
                "missing_bars": delta // interval - 1,
                "non_integral_interval": int(delta % interval != 0),
            })
    coverage = {
        "path": str(path),
        "bar_count": len(rows),
        "first_open_time_ms": rows[0]["timestamp"],
        "last_open_time_ms": rows[-1]["timestamp"],
        "gap_count": len(gaps),
        "gap_samples": gaps[:20],
    }
    return rows, coverage


def replay_archives(
    archive_dir: Path,
    *,
    symbols: tuple[str, ...] = DEFAULT_SYMBOLS,
    timeframes: tuple[str, ...] = DEFAULT_TIMEFRAMES,
    decision_time: str | None = None,
    allow_gaps: bool = False,
) -> dict[str, Any]:
    """Build a complete symbol/timeframe report or fail rather than hide holes."""
    if not symbols or not timeframes:
        raise ValueError("symbols_and_timeframes_must_not_be_empty")
    report: dict[str, Any] = {
        "schema_version": 1,
        "purpose": "research_only_tu_indicator_reconstruction",
        "is_official_tu_formula": False,
        "exchange": "BingX USDT-M perpetual swaps",
        "decision_time_utc": decision_time,
        "results": {},
    }
    for symbol in symbols:
        for timeframe in timeframes:
            filename = f"{symbol.replace('-', '')}_{timeframe}.csv"
            candles, coverage = load_archive_csv(archive_dir / filename, timeframe)
            if coverage["gap_count"] and not allow_gaps:
                raise ValueError(
                    f"archive_has_gaps:{symbol}:{timeframe}:"
                    f"count={coverage['gap_count']}; use --allow-gaps only for explicit research"
                )
            result = analyse(
                candles,
                symbol=symbol,
                timeframe=timeframe,
                decision_time=decision_time,
            )
            report["results"][f"{symbol}:{timeframe}"] = {
                "coverage": coverage,
                **result,
            }
    report["result_count"] = len(report["results"])
    report["indicator_rows_per_result"] = 27
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, default=Path("data/bingx_usdm"))
    parser.add_argument("--output", type=Path, default=Path("data/bingx_usdm/tu_indicator_replay.json"))
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--timeframes", default=",".join(DEFAULT_TIMEFRAMES))
    parser.add_argument("--decision-time", default=None, help="UTC ISO timestamp or epoch seconds/ms")
    parser.add_argument("--allow-gaps", action="store_true", help="explicitly permit incomplete historical coverage")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    report = replay_archives(
        args.archive_dir,
        symbols=tuple(item.strip().upper() for item in args.symbols.split(",") if item.strip()),
        timeframes=tuple(item.strip() for item in args.timeframes.split(",") if item.strip()),
        decision_time=args.decision_time,
        allow_gaps=args.allow_gaps,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(args.output),
        "result_count": report["result_count"],
        "indicator_rows": report["result_count"] * 27,
        "official_tu_parity_verified": False,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
