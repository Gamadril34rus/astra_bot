#!/usr/bin/env python3
"""Capture current public TU detailed panels for research; never creates trades."""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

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


def write_capture(
    result: dict[str, Any],
    output: Path,
    *,
    journal: Path | None = None,
) -> None:
    """Atomically refresh latest.json and append every capture to JSONL."""
    encoded = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\\n"
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(encoded, encoding="utf-8")
    temporary.replace(output)
    if journal is not None:
        journal.parent.mkdir(parents=True, exist_ok=True)
        with journal.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(result, ensure_ascii=False, sort_keys=True) + "\\n")
            handle.flush()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default=",".join(TU_SLUGS))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/tu_panel_captures/latest.json"),
    )
    parser.add_argument(
        "--journal",
        type=Path,
        default=Path("data/tu_panel_captures/panel_snapshots.jsonl"),
        help="append-only history of every successful or partial capture",
    )
    parser.add_argument(
        "--no-journal",
        action="store_true",
        help="do not append the capture to the JSONL journal",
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
        "journal": str(journal) if journal is not None else None,
    }, ensure_ascii=False))
    return 0 if result["successful_symbols"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
