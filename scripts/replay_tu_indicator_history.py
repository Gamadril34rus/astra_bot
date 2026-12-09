#!/usr/bin/env python3
"""Generate vectorized per-candle indicator history from archived BingX candles."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from astra_bot.research.tu_indicator_history import (
    calculate_indicator_history,
    history_metadata,
)
from scripts.replay_tu_indicator_archive import (
    DEFAULT_SYMBOLS,
    load_archive_csv,
)


def replay_history(
    archive_dir: Path,
    output_dir: Path,
    *,
    symbols: tuple[str, ...] = DEFAULT_SYMBOLS,
    timeframes: tuple[str, ...] = ("15m", "30m", "1h", "4h", "1d"),
    decision_time: str | None = None,
) -> dict[str, Any]:
    if not symbols or not timeframes:
        raise ValueError("symbols_and_timeframes_must_not_be_empty")
    report: dict[str, Any] = {
        "schema_version": 1,
        "purpose": "historical_indicator_replay_research_only",
        "exchange": "BingX USDT-M perpetual swaps",
        "calculation": "single-pass vectorized causal series; one row per closed candle",
        "provider_parity_verified": False,
        "status_calibrated": False,
        "entry_eligible": False,
        "results": {},
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    for symbol in symbols:
        for timeframe in timeframes:
            filename = f"{symbol.replace('-', '')}_{timeframe}.csv"
            source_path = archive_dir / filename
            source_sha256 = hashlib.sha256(source_path.read_bytes()).hexdigest()
            candles, coverage = load_archive_csv(source_path, timeframe)
            if coverage["gap_count"]:
                raise ValueError(
                    f"archive_has_gaps:{symbol}:{timeframe}:"
                    f"count={coverage['gap_count']}"
                )
            history = calculate_indicator_history(
                candles,
                decision_time=decision_time,
            )
            output_path = output_dir / f"{symbol.replace('-', '')}_{timeframe}_indicator_history.csv.gz"
            history.to_csv(output_path, index=False, compression="gzip")
            digest = hashlib.sha256(output_path.read_bytes()).hexdigest()
            report["results"][f"{symbol}:{timeframe}"] = {
                "source_path": str(source_path),
                "source_sha256": source_sha256,
                "source_coverage": coverage,
                **history_metadata(history),
                "output_path": str(output_path),
                "output_sha256": digest,
                "tu_status_calibrated": False,
                "entry_eligible": False,
            }
    report["result_count"] = len(report["results"])
    report["total_historical_bars"] = sum(
        item["bar_count"] for item in report["results"].values()
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, default=Path("data/bingx_usdm"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/bingx_usdm/indicator_history"))
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--timeframes", default="15m,30m,1h,4h,1d")
    parser.add_argument("--decision-time", default=None)
    parser.add_argument("--manifest", type=Path, default=Path("data/bingx_usdm/indicator_history_manifest.json"))
    args = parser.parse_args()
    report = replay_history(
        args.archive_dir,
        args.output_dir,
        symbols=tuple(item.strip().upper() for item in args.symbols.split(",") if item.strip()),
        timeframes=tuple(item.strip() for item in args.timeframes.split(",") if item.strip()),
        decision_time=args.decision_time,
    )
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "manifest": str(args.manifest),
        "result_count": report["result_count"],
        "total_historical_bars": report["total_historical_bars"],
        "provider_parity_verified": False,
        "entry_eligible": False,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
