#!/usr/bin/env python3
"""Replay ASTRA's TU-style indicator reconstruction on BingX history.

Research-only CLI. Fetches historical BingX USDT-M candles and writes one
per-bar indicator history CSV per symbol/timeframe. This is an indicator
replay on exchange data, NOT a Traders Union backtest: no historical TU
values are fetched or invented, and no trading state is touched.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import aiohttp
from astra_bot.research.tu_replay import (
    REPLAY_SYMBOLS,
    REPLAY_TIMEFRAMES,
    build_replay_history,
    fetch_bingx_klines,
    kline_rows_to_candles,
    replay_manifest,
)

logger = logging.getLogger("tu_replay_history")

DEFAULT_BARS = 1100
DEFAULT_OUT = "research_output/tu_replay"


async def replay_one(
    session: aiohttp.ClientSession,
    *,
    symbol: str,
    timeframe: str,
    bars: int,
    out_dir: Path,
) -> dict[str, Any]:
    rows = await fetch_bingx_klines(
        session, symbol=symbol, interval=timeframe, bars=bars
    )
    candles = kline_rows_to_candles(rows, timeframe=timeframe, closed_only=True)
    history = build_replay_history(candles)
    manifest = replay_manifest(symbol=symbol, timeframe=timeframe, history=history)
    target_dir = out_dir / symbol
    target_dir.mkdir(parents=True, exist_ok=True)
    csv_path = target_dir / f"{timeframe}.csv"
    history.to_csv(csv_path, index=False)
    manifest["csv_path"] = str(csv_path)
    return manifest


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--symbols",
        default=",".join(REPLAY_SYMBOLS),
        help="comma-separated BingX USDT-M symbols",
    )
    parser.add_argument(
        "--timeframes",
        default=",".join(REPLAY_TIMEFRAMES),
        help="comma-separated timeframes (5m,15m,30m,1h,4h,1d,1w)",
    )
    parser.add_argument(
        "--bars",
        type=int,
        default=DEFAULT_BARS,
        help="closed candles per symbol/timeframe (EMA200 full warmup needs 1000)",
    )
    parser.add_argument("--out", default=DEFAULT_OUT, help="output directory")
    args = parser.parse_args()

    symbols = tuple(
        part.strip().upper() for part in args.symbols.split(",") if part.strip()
    )
    timeframes = tuple(
        part.strip().lower() for part in args.timeframes.split(",") if part.strip()
    )
    invalid = [tf for tf in timeframes if tf not in REPLAY_TIMEFRAMES]
    if invalid:
        parser.error(f"unsupported timeframes: {invalid}")
    if args.bars < 30:
        parser.error("--bars must be at least 30")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifests: list[dict[str, Any]] = []
    failures: list[str] = []
    timeout = aiohttp.ClientTimeout(total=60, connect=10, sock_read=30)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for symbol in symbols:
            for timeframe in timeframes:
                try:
                    manifest = await replay_one(
                        session,
                        symbol=symbol,
                        timeframe=timeframe,
                        bars=args.bars,
                        out_dir=out_dir,
                    )
                    manifests.append(manifest)
                    logger.info(
                        "replayed %s %s: %s bars -> %s",
                        symbol,
                        timeframe,
                        manifest["bar_count"],
                        manifest["csv_path"],
                    )
                except Exception as exc:  # per-run isolation: keep going
                    message = f"{symbol} {timeframe}: {type(exc).__name__}: {exc}"[:400]
                    failures.append(message)
                    logger.error("replay failed %s", message)

    summary = {
        "label": "bingx_indicator_replay_not_a_tu_backtest",
        "is_tu_backtest": False,
        "status_calibrated": False,
        "entry_eligible": False,
        "requested_symbols": list(symbols),
        "requested_timeframes": list(timeframes),
        "bars_per_run": args.bars,
        "runs": manifests,
        "failures": failures,
        "note": (
            "per-bar reconstruction of ASTRA's own formulas; "
            "TU formula equivalence requires manual snapshot calibration"
        ),
    }
    summary_path = out_dir / "replay_summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"replay runs: {len(manifests)} ok, {len(failures)} failed; "
        f"summary: {summary_path}"
    )
    return 0 if manifests and not failures else (1 if not manifests else 2)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    raise SystemExit(asyncio.run(main()))
