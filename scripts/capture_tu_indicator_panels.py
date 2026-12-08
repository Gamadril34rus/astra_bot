#!/usr/bin/env python3
"""Capture current public TU detailed panels for research; never creates trades."""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from astra_bot.decision.tu_signal_source import TU_SLUGS, poll_tu_indicator_panels


async def capture_once(symbols: tuple[str, ...]) -> dict[str, Any]:
    fetched_at = datetime.now(UTC).isoformat(timespec="milliseconds")
    snapshots, errors = await poll_tu_indicator_panels(symbols)
    return {
        "schema_version": 1,
        "source": "Traders Union public signals pages",
        "fetched_at_utc": fetched_at,
        "requested_symbols": list(symbols),
        "successful_symbols": sorted(snapshots),
        "errors": errors,
        "snapshots": snapshots,
        "provider_bar_alignment_verified": False,
        "status_calibrated": False,
        "entry_eligible": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default=",".join(TU_SLUGS))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/tu_panel_captures/latest.json"),
    )
    args = parser.parse_args()
    symbols = tuple(
        part.strip().upper() for part in args.symbols.split(",") if part.strip()
    )
    if not symbols:
        parser.error("--symbols must contain at least one symbol")
    result = asyncio.run(capture_once(symbols))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "output": str(args.output),
        "successful_symbols": result["successful_symbols"],
        "errors": result["errors"],
        "entry_eligible": False,
    }, ensure_ascii=False))
    return 0 if len(result["successful_symbols"]) == len(symbols) else 1


if __name__ == "__main__":
    raise SystemExit(main())
