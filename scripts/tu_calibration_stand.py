#!/usr/bin/env python3
"""Compare a manually captured TU panel with ASTRA's BingX reconstruction.

Research-only CLI. Reads one manual snapshot file (CSV or JSON typed by the
owner from the TU interface), fetches the required BingX USDT-M candles from
the decision anchor, and writes a comparison report. It creates no orders,
touches no trading state, and cannot mark calibration as complete.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import aiohttp
from astra_bot.research.tu_calibration_stand import (
    ALIGNMENT_ANCHORED,
    load_manual_snapshot,
    run_calibration,
)
from astra_bot.research.tu_indicator_reconstruction import analyse
from astra_bot.research.tu_replay import (
    TIMEFRAME_MS,
    fetch_bingx_klines,
    kline_rows_to_candles,
)

logger = logging.getLogger("tu_calibration_stand")

DEFAULT_CANDLE_COUNT = 1100
MIN_CANDLE_COUNT = 30


async def build_analysis(
    session: aiohttp.ClientSession,
    *,
    symbol: str,
    timeframe: str,
    bars: int,
    decision_time_utc: str | None,
) -> dict[str, Any]:
    """Fetch BingX candles and run the reconstruction at the anchor time."""
    rows = await fetch_bingx_klines(session, symbol=symbol, interval=timeframe, bars=bars)
    candles = kline_rows_to_candles(rows, timeframe=timeframe, closed_only=True)
    return analyse(
        candles,
        symbol=symbol,
        timeframe=timeframe,
        decision_time=decision_time_utc,
    )


def _print_report(report: dict[str, Any]) -> None:
    alignment = report["alignment"]
    print(f"symbol={report['symbol']} timeframe={report['timeframe']}")
    print(
        f"alignment: mode={alignment['anchor_mode']} verified={alignment['verified']}"
    )
    if alignment["anchor_mode"] == ALIGNMENT_ANCHORED:
        print(f"  anchored to TU close time {alignment['decision_anchor_utc']}")
    else:
        print("  TU candle-close time unknown -> synchronization UNCONFIRMED")
    for group, result in report["groups"].items():
        print(
            f"{group}: rows={result['matched_rows']}/{result['expected_rows']} "
            f"status_match_rate={result.get('status_match_rate')}"
        )
    totals = report["totals"]
    print(
        f"totals: numeric_comparable={totals['numeric_comparable']} "
        f"mean_abs_error={totals.get('mean_absolute_error')} "
        f"mean_abs_percent_error={totals.get('mean_absolute_percent_error')} "
        f"status_match_rate={totals.get('status_match_rate')}"
    )
    print("calibration_changed=False entry_eligible=False")


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--snapshot", required=True, help="manual TU snapshot CSV/JSON path"
    )
    parser.add_argument(
        "--bars",
        type=int,
        default=DEFAULT_CANDLE_COUNT,
        help=(
            "BingX candles to fetch (1100 covers EMA200 full warmup; "
            "fewer bars leave long lookbacks as InsufficientData)"
        ),
    )
    parser.add_argument(
        "--out",
        default="research_output/tu_calibration",
        help="directory for the JSON report",
    )
    args = parser.parse_args()

    snapshot_path = Path(args.snapshot)
    observed = load_manual_snapshot(snapshot_path)
    symbol = observed["symbol"]
    timeframe = observed["timeframe"]
    if timeframe not in TIMEFRAME_MS:
        parser.error(f"unsupported timeframe for BingX klines: {timeframe}")
    if args.bars < MIN_CANDLE_COUNT:
        parser.error(f"--bars must be at least {MIN_CANDLE_COUNT}")

    # Never fabricate a TU close time: anchor only to what the capture states.
    decision_anchor = observed.get("last_closed_candle_time_utc") or observed.get(
        "observed_time_utc"
    )
    async with aiohttp.ClientSession() as session:
        analysis = await build_analysis(
            session,
            symbol=symbol,
            timeframe=timeframe,
            bars=args.bars,
            decision_time_utc=decision_anchor,
        )

    report = run_calibration(analysis, observed)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"calibration_{symbol}_{timeframe}_{snapshot_path.stem}.json"
    out_path.write_text(
        json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    _print_report(report)
    print(f"report written: {out_path}")
    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    raise SystemExit(asyncio.run(main()))
