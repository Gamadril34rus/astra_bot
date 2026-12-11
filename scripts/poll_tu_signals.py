#!/usr/bin/env python3
"""Poll Traders Union 30m/1h technical votes and persist changed snapshots.

This script is read-only with respect to exchanges: it does not create,
modify, or cancel orders. It is designed to run on the existing 10-minute
external clock; unchanged snapshots are not re-emitted as new signals.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from astra_bot.decision.tu_signal_consensus import (
    evaluate_consensus,
    snapshot_fingerprint,
)
from astra_bot.decision.tu_public_api import TU_API_SYMBOLS, api_url, poll_tu_api_universe

STATE_PATH = Path("models/tu_signal_state.json")
JOURNAL_PATH = Path("models/tu_signal_journal.jsonl")
HEALTH_PATH = Path("models/tu_signal_poll_status.json")
LATEST_PATH = Path("models/tu_signal_latest.json")
logger = logging.getLogger("tu_signal_poll")


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _load_state(path: Path | None = None) -> dict[str, Any]:
    path = path or STATE_PATH
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _save_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    temp.replace(path)


def _append_events(events: list[dict[str, Any]], path: Path | None = None) -> None:
    path = path or JOURNAL_PATH
    if not events:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")


async def poll_once(symbols: tuple[str, ...]) -> dict[str, Any]:
    fetched_at = _utc_now()
    snapshots, errors = await poll_tu_api_universe(symbols)
    state = _load_state()
    events: list[dict[str, Any]] = []
    updated = 0
    unchanged = 0

    for symbol, source_snapshot in snapshots.items():
        timeframes = source_snapshot["timeframes"]
        captured_at = str(source_snapshot["capture_time_utc"])
        fingerprint = snapshot_fingerprint(symbol, timeframes)
        prior = state.get(symbol) if isinstance(state.get(symbol), dict) else {}
        prior_fingerprint = prior.get("fingerprint")
        decision = evaluate_consensus(timeframes)
        if fingerprint != prior_fingerprint:
            events.append(
                {
                    "event": "tu_signal_snapshot",
                    "symbol": symbol,
                    "source_url": api_url(symbol),
                    "fetched_at": captured_at,
                    "capture_time_utc": captured_at,
                    "provider_bar_close_time_utc": None,
                    "alignment_verified": False,
                    "ticker_id": source_snapshot["ticker_id"],
                    "fingerprint": fingerprint,
                    "timeframes": {
                        tf: votes.to_dict() for tf, votes in timeframes.items()
                    },
                    "consensus": decision.to_dict(),
                }
            )
            updated += 1
        else:
            unchanged += 1
        state[symbol] = {
            "fingerprint": fingerprint,
            "last_poll_at": captured_at,
            "last_change_at": (
                captured_at if fingerprint != prior_fingerprint
                else prior.get("last_change_at")
            ),
            "last_error": None,
        }

    for symbol, error in errors.items():
        prior = state.get(symbol) if isinstance(state.get(symbol), dict) else {}
        if prior.get("last_error") != error:
            events.append(
                {
                    "event": "tu_source_error",
                    "symbol": symbol,
                    "source_url": api_url(symbol),
                    "fetched_at": fetched_at,
                    "error": error,
                }
            )
        state[symbol] = {
            **prior,
            "last_poll_at": fetched_at,
            "last_error": error,
        }

    health = {
        "fetched_at": fetched_at,
        "requested_symbols": list(symbols),
        "successful_symbols": sorted(snapshots),
        "errors": errors,
        "changed_snapshots": updated,
        "unchanged_snapshots": unchanged,
    }
    latest = {
        "fetched_at": fetched_at,
        "snapshots": {
            symbol: {
                "source_url": api_url(symbol),
                "capture_time_utc": source_snapshot["capture_time_utc"],
                "fetched_at": source_snapshot["capture_time_utc"],
                "provider_bar_close_time_utc": None,
                "alignment_verified": False,
                "ticker_id": source_snapshot["ticker_id"],
                "fingerprint": snapshot_fingerprint(
                    symbol, source_snapshot["timeframes"]
                ),
                "timeframes": {
                    tf: votes.to_dict()
                    for tf, votes in source_snapshot["timeframes"].items()
                },
                "consensus": evaluate_consensus(
                    source_snapshot["timeframes"]
                ).to_dict(),
            }
            for symbol, source_snapshot in snapshots.items()
        },
        "errors": errors,
    }
    _append_events(events)
    _save_json(STATE_PATH, state)
    _save_json(HEALTH_PATH, health)
    _save_json(LATEST_PATH, latest)
    logger.info(
        "TU API poll complete: ok=%d errors=%d changed=%d unchanged=%d",
        len(snapshots), len(errors), updated, unchanged,
    )
    return health


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--symbols",
        default=",".join(TU_API_SYMBOLS),
        help="comma-separated BingX symbols (default: current five-symbol feed)",
    )
    args = parser.parse_args()
    symbols = tuple(
        part.strip().upper() for part in args.symbols.split(",") if part.strip()
    )
    if not symbols:
        parser.error("--symbols must contain at least one symbol")
    try:
        result = asyncio.run(poll_once(symbols))
    except Exception:
        logger.exception("TU poll failed")
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["successful_symbols"] else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(main())
