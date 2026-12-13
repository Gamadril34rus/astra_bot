#!/usr/bin/env python3
"""Append-only historical OHLCV archive for BingX USDT-M perpetual contracts."""
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path
from typing import Any

from astra_bot.adapters.bingx.client import BINGX_API_BASE, BingXClient
from astra_bot.utils.retry import is_exchange_endpoint_cooldown_error

LOGGER = logging.getLogger("bingx_candle_archive")
ARCHIVE_DIR = Path("data/bingx_usdm")
MANIFEST_PATH = ARCHIVE_DIR / "manifest.json"
SYMBOLS = ("BTC-USDT", "ETH-USDT", "SOL-USDT", "HYPE-USDT", "INJ-USDT")
# Contract launch timestamps (UTC ms) carried by the verified BingX seed manifest.
# Empty pages are skippable only strictly before these timestamps; API retention
# limits after launch must fail closed instead of being mislabeled as pre-listing.
CONTRACT_LAUNCH_TIME_MS = {
    "BTC-USDT": 1_586_275_200_000,
    "ETH-USDT": 1_586_275_200_000,
    "SOL-USDT": 1_635_955_200_000,
    "HYPE-USDT": 1_734_607_800_000,
    "INJ-USDT": 1_664_208_000_000,
}
DEFAULT_TIMEFRAMES = ("5m", "15m", "30m", "1h", "4h", "1d", "1w")
TIMEFRAME_MS = {
    "1m": 60_000,
    "5m": 5 * 60_000,
    "15m": 15 * 60_000,
    "30m": 30 * 60_000,
    "1h": 60 * 60_000,
    "4h": 4 * 60 * 60_000,
    "1d": 24 * 60 * 60_000,
    "1w": 7 * 24 * 60 * 60_000,
}
PAGE_SIZE = 1000  # BingX production responses were capped at 1000 rows for 1440-row requests.
COOLDOWN_DELAYS = (300.0, 300.0, 300.0)
# 5m must be fetched natively from BingX for the 1h-structure/5m-entry
# research variant; it cannot be reconstructed from 15m candles.
DAILY_REQUIRED_TIMEFRAMES = ("5m",)
CSV_FIELDS = (
    "open_time",
    "open_time_utc",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "quote_volume",
    "trades_count",
    "taker_buy_volume",
    "taker_buy_quote_volume",
)
PRICE_FIELDS = ("open", "high", "low", "close", "volume", "quote_volume")
OPTIONAL_VOLUME_FIELDS = ("taker_buy_volume", "taker_buy_quote_volume")


async def _call_with_cooldown(
    operation: Callable[[], Awaitable[Any]], *, label: str
) -> Any:
    """Retry BingX HTTP-200 code 100410 only after the endpoint cooldown."""
    for attempt, delay in enumerate((*COOLDOWN_DELAYS, None), start=1):
        try:
            return await operation()
        except Exception as exc:
            if (
                delay is None
                or not is_exchange_endpoint_cooldown_error(exc)
            ):
                raise
            LOGGER.warning(
                "%s returned BingX 100410; retry %d/4 in %.0fs",
                label,
                attempt + 1,
                delay,
            )
            await asyncio.sleep(delay)
    raise RuntimeError(f"{label}: BingX cooldown retries exhausted")


def _iso_ms(value: int) -> str:
    return datetime.fromtimestamp(value / 1000, tz=UTC).isoformat()


def _decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"invalid decimal value: {value!r}") from exc


def _row_from_candle(candle: Any) -> dict[str, str]:
    return {
        "open_time": str(int(candle.open_time)),
        "open_time_utc": _iso_ms(int(candle.open_time)),
        "open": str(candle.open),
        "high": str(candle.high),
        "low": str(candle.low),
        "close": str(candle.close),
        "volume": str(candle.volume),
        "quote_volume": str(candle.quote_volume),
        "trades_count": str(int(candle.trades_count or 0)),
        "taker_buy_volume": (
            str(candle.taker_buy_volume)
            if getattr(candle, "taker_buy_volume", None) is not None else ""
        ),
        "taker_buy_quote_volume": (
            str(candle.taker_buy_quote_volume)
            if getattr(candle, "taker_buy_quote_volume", None) is not None else ""
        ),
    }


def _read_rows(path: Path) -> dict[int, dict[str, str]]:
    if not path.exists():
        return {}
    rows: dict[int, dict[str, str]] = {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            open_time = int(row["open_time"])
            if open_time in rows:
                raise ValueError(f"duplicate open_time in archive {path}: {open_time}")
            rows[open_time] = {key: str(row.get(key, "")) for key in CSV_FIELDS}
    return rows


def _same_bar(left: dict[str, str], right: dict[str, str]) -> bool:
    if int(left["open_time"]) != int(right["open_time"]):
        return False
    if not all(_decimal(left[key]) == _decimal(right[key]) for key in PRICE_FIELDS):
        return False
    # Older archives predate taker-buy fields. Blank optional values mean
    # unknown, so a verified re-fetch may enrich them without changing OHLCV.
    return all(
        not left.get(key) or not right.get(key) or _decimal(left[key]) == _decimal(right[key])
        for key in OPTIONAL_VOLUME_FIELDS
    )


def _merge_rows(
    existing: dict[int, dict[str, str]],
    incoming: dict[int, dict[str, str]],
    *,
    conflicts: list[dict[str, Any]] | None = None,
) -> dict[int, dict[str, str]]:
    """Merge by candle open time; conflicting history is preserved and surfaced.

    Without a conflict sink, retain the strict legacy behavior (raise). The
    archive runner supplies a sink so one revised historical bar cannot abort
    collection for every remaining symbol/timeframe.
    """
    merged = dict(existing)
    for open_time, row in incoming.items():
        previous = merged.get(open_time)
        if previous is not None:
            if not _same_bar(previous, row):
                conflict = {
                    "open_time": open_time,
                    "existing": dict(previous),
                    "incoming": dict(row),
                }
                if conflicts is None:
                    raise ValueError(
                        f"immutable candle conflict at open_time={open_time}: "
                        f"existing={previous!r} incoming={row!r}"
                    )
                conflicts.append(conflict)
                continue
            enriched = dict(previous)
            for field in OPTIONAL_VOLUME_FIELDS:
                if not enriched.get(field) and row.get(field):
                    enriched[field] = row[field]
            merged[open_time] = enriched
            continue
        merged[open_time] = row
    return dict(sorted(merged.items()))


def _append_conflicts(
    path: Path, conflicts: list[dict[str, Any]]
) -> int:
    """Append unique immutable-bar discrepancies to an audit JSONL sidecar."""
    if not conflicts:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    known: set[str] = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
                known.add(str(item.get("conflict_id") or ""))
            except (json.JSONDecodeError, AttributeError):
                continue
    added = 0
    with path.open("a", encoding="utf-8") as handle:
        for conflict in conflicts:
            payload = {
                **conflict,
                "detected_at_utc": datetime.now(tz=UTC).isoformat(),
            }
            identity = json.dumps(
                [conflict["open_time"], conflict["existing"], conflict["incoming"]],
                sort_keys=True,
                separators=(",", ":"),
            )
            conflict_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()
            if conflict_id in known:
                continue
            payload["conflict_id"] = conflict_id
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
            known.add(conflict_id)
            added += 1
    return added


def _write_rows(path: Path, rows: dict[int, dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
            writer.writeheader()
            writer.writerows(rows[key] for key in sorted(rows))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _coverage(rows: dict[int, dict[str, str]], interval_ms: int) -> dict[str, Any]:
    if not rows:
        return {
            "bar_count": 0,
            "first_open_time": None,
            "last_open_time": None,
            "gap_count": 0,
            "gap_samples": [],
        }
    times = sorted(rows)
    gaps = [
        {"after": left, "before": right, "missing_bars": (right - left) // interval_ms - 1}
        for left, right in pairwise(times)
        if right - left > interval_ms
    ]
    return {
        "bar_count": len(times),
        "first_open_time": times[0],
        "first_open_time_utc": _iso_ms(times[0]),
        "last_open_time": times[-1],
        "last_open_time_utc": _iso_ms(times[-1]),
        "gap_count": len(gaps),
        "gap_samples": gaps[:20],
    }


def _archive_path(symbol: str, timeframe: str) -> Path:
    return ARCHIVE_DIR / f"{symbol.replace('-', '')}_{timeframe}.csv"


def _requires_strict_5m_rebuild(
    timeframe: str,
    archive_exists: bool,
    previous_coverage: dict[str, Any] | None,
) -> bool:
    """Rebuild legacy native 5m files that predate verified listing metadata."""
    if timeframe != "5m" or not archive_exists:
        return False
    coverage = previous_coverage or {}
    return not (
        coverage.get("contract_launch_time_ms")
        and coverage.get("first_listed_open_time_ms")
    )


async def _find_first_available_candle_open_time(
    client: BingXClient,
    *,
    symbol: str,
    timeframe: str,
    lower_bound_ms: int,
    upper_bound_ms: int,
) -> tuple[int, int]:
    """Discover the earliest contiguous provider candle using exact-time probes.

    BingX may retain less history for a native interval than the contract age.
    Probe exact candle timestamps with limit=1, binary-search the first available
    timestamp, and verify its immediate predecessor is unavailable. The regular
    downloader then validates every candle from that boundary forward.
    """
    interval_ms = TIMEFRAME_MS[timeframe]
    first_index = (lower_bound_ms + interval_ms - 1) // interval_ms
    last_index = upper_bound_ms // interval_ms
    if first_index > last_index:
        raise RuntimeError(
            f"no closed {timeframe} candle range for {symbol}: "
            f"lower_bound_ms={lower_bound_ms} upper_bound_ms={upper_bound_ms}"
        )

    probes = 0

    async def has_exact_candle(index: int) -> bool:
        nonlocal probes
        opened = index * interval_ms
        page = await _call_with_cooldown(
            lambda: client.fetch_kline_page(
                symbol,
                timeframe,
                start_time_ms=opened,
                end_time_ms=opened + interval_ms - 1,
                limit=1,
            ),
            label=f"BingX {symbol} {timeframe} history probe {opened}",
        )
        probes += 1
        return any(int(candle.open_time) == opened for candle in page)

    # The upper endpoint must be available; otherwise this is not evidence of
    # a historical-retention boundary but a current provider/data failure.
    if not await has_exact_candle(last_index):
        raise RuntimeError(
            f"no recent accessible BingX {timeframe} candle for {symbol}; "
            f"first_listed_open_ms={lower_bound_ms} "
            f"last_probe_open_ms={last_index * interval_ms}"
        )

    low, high = first_index, last_index
    while low < high:
        middle = (low + high) // 2
        if await has_exact_candle(middle):
            high = middle
        else:
            low = middle + 1

    first_available_ms = low * interval_ms
    if not await has_exact_candle(low):
        raise RuntimeError(
            f"BingX {timeframe} history boundary probe was unstable for {symbol}: "
            f"first_candidate_open_ms={first_available_ms}"
        )
    if low > first_index and await has_exact_candle(low - 1):
        raise RuntimeError(
            f"BingX {timeframe} history boundary is not monotonic for {symbol}: "
            f"candidate_open_ms={first_available_ms}"
        )
    return first_available_ms, probes


async def _download_pair(
    client: BingXClient,
    *,
    symbol: str,
    timeframe: str,
    mode: str,
    start_ms: int,
    now_ms: int,
    refresh_optional_fields: bool = False,
    force_rebuild: bool = False,
) -> tuple[dict[str, Any], int]:
    """Fetch deterministic forward pages and preserve/enrich immutable candle rows."""
    interval_ms = TIMEFRAME_MS[timeframe]
    path = _archive_path(symbol, timeframe)
    existing = _read_rows(path)
    new_archive = not existing or force_rebuild

    # A timeframe added to an existing daily archive has no prior CSV yet.
    # Seed only that new symbol/timeframe from the configured start date while
    # preserving strict incremental checks for every already archived series.
    if mode == "initial" or new_archive:
        floor_ms = start_ms
    elif refresh_optional_fields and existing:
        # Re-fetch the full archived window to backfill newly supported fields.
        floor_ms = min(existing)
    elif existing:
        overlap_floor = max(existing) - 3 * interval_ms
        floor_ms = max(min(existing), overlap_floor)
    else:
        floor_ms = start_ms

    alignment_offset = 4 * 24 * 60 * 60 * 1000 if timeframe == "1w" else 0
    contract_launch_ms = CONTRACT_LAUNCH_TIME_MS[symbol]
    first_listed_open_ms = (
        (
            (contract_launch_ms - alignment_offset + interval_ms - 1)
            // interval_ms
        )
        * interval_ms
        + alignment_offset
    )
    cursor_start = (
        ((floor_ms - alignment_offset + interval_ms - 1) // interval_ms)
        * interval_ms
        + alignment_offset
    )
    prelisting_bars_skipped = 0
    allow_prelisting_pages = mode == "initial" or new_archive
    if allow_prelisting_pages and cursor_start < first_listed_open_ms:
        # Contract listing metadata is authoritative; do not spend hundreds of
        # empty API calls walking through years in which the contract did not exist.
        prelisting_bars_skipped = (
            first_listed_open_ms - cursor_start
        ) // interval_ms
        cursor_start = first_listed_open_ms
    last_closed_open = (
        ((now_ms - alignment_offset) // interval_ms) * interval_ms
        + alignment_offset
        - interval_ms
    )
    provider_history_start_ms = None
    provider_history_bars_skipped = 0
    provider_history_discovery_probes = 0
    if timeframe == "5m" and new_archive and cursor_start <= last_closed_open:
        # Contract listing age is not the same as API retention. Discover the
        # native 5m history boundary instead of treating old empty pages as gaps
        # or silently fabricating/synthesizing candles.
        (
            provider_history_start_ms,
            provider_history_discovery_probes,
        ) = await _find_first_available_candle_open_time(
            client,
            symbol=symbol,
            timeframe=timeframe,
            lower_bound_ms=cursor_start,
            upper_bound_ms=last_closed_open,
        )
        provider_history_bars_skipped = (
            provider_history_start_ms - cursor_start
        ) // interval_ms
        cursor_start = provider_history_start_ms
    incoming: dict[int, dict[str, str]] = {}
    pages = 0
    prelisting_empty_pages = 0

    while cursor_start <= last_closed_open:
        page_last_open = min(
            cursor_start + (PAGE_SIZE - 1) * interval_ms,
            last_closed_open,
        )
        page = await _call_with_cooldown(
            lambda cursor_start=cursor_start, page_last_open=page_last_open: (
                client.fetch_kline_page(
                    symbol,
                    timeframe,
                    start_time_ms=cursor_start,
                    end_time_ms=page_last_open + interval_ms - 1,
                    limit=PAGE_SIZE,
                )
            ),
            label=f"BingX {symbol} {timeframe} {cursor_start}",
        )
        pages += 1
        expected_times = list(range(cursor_start, page_last_open + 1, interval_ms))
        actual_times = sorted(
            int(candle.open_time)
            for candle in page
            if cursor_start <= int(candle.open_time) <= page_last_open
            and int(candle.open_time) + interval_ms <= now_ms
        )
        if actual_times != expected_times:
            # Only timestamps before the verified contract launch may be
            # classified as pre-listing. Empty pages after launch indicate
            # unavailable/incomplete provider history and must fail closed.
            prelisting_prefix = [
                opened for opened in expected_times if opened < first_listed_open_ms
            ]
            expected_listed = [
                opened for opened in expected_times if opened >= first_listed_open_ms
            ]
            if (
                allow_prelisting_pages
                and not incoming
                and not actual_times
                and not expected_listed
            ):
                prelisting_empty_pages += 1
                prelisting_bars_skipped += len(prelisting_prefix)
                cursor_start = page_last_open + interval_ms
                continue
            if (
                allow_prelisting_pages
                and not incoming
                and actual_times == expected_listed
                and prelisting_prefix
            ):
                prelisting_bars_skipped += len(prelisting_prefix)
            else:
                missing = sorted(set(expected_times) - set(actual_times))
                duplicates = len(actual_times) != len(set(actual_times))
                raise RuntimeError(
                    f"incomplete BingX candle range for {symbol} {timeframe}: "
                    f"start={cursor_start} end={page_last_open} "
                    f"expected={len(expected_times)} actual={len(actual_times)} "
                    f"missing_sample={missing[:5]} duplicates={duplicates} "
                    f"first_listed_open_ms={first_listed_open_ms}"
                )

        for candle in page:
            open_time = int(candle.open_time)
            if open_time not in expected_times:
                continue
            row = _row_from_candle(candle)
            previous = incoming.get(open_time)
            if previous is not None and not _same_bar(previous, row):
                raise ValueError(
                    f"conflicting duplicate within BingX page at {symbol} "
                    f"{timeframe} open_time={open_time}"
                )
            incoming[open_time] = row

        cursor_start = page_last_open + interval_ms

    if not incoming:
        raise RuntimeError(
            f"BingX returned no closed candles for {symbol} {timeframe} mode={mode}"
        )

    conflicts: list[dict[str, Any]] = []
    merged = _merge_rows(existing, incoming, conflicts=conflicts)
    if merged:
        _write_rows(path, merged)
    conflict_path = path.parent / "conflicts" / f"{symbol.replace('-', '')}_{timeframe}.jsonl"
    conflicts_recorded = _append_conflicts(conflict_path, conflicts)
    coverage = _coverage(merged, interval_ms)
    coverage.update(
        {
            "symbol": symbol,
            "timeframe": timeframe,
            "source": "BingX USDT-M perpetual swap public klines",
            "mode": mode,
            "new_bars": len(set(merged) - set(existing)),
            "verified_overlap_bars": len(set(incoming) & set(existing)),
            "immutable_conflicts_detected": len(conflicts),
            "immutable_conflicts_newly_recorded": conflicts_recorded,
            "pages_requested": pages,
            "contract_launch_time_ms": contract_launch_ms,
            "first_listed_open_time_ms": first_listed_open_ms,
            "prelisting_empty_pages": prelisting_empty_pages,
            "prelisting_bars_skipped": prelisting_bars_skipped,
            "provider_history_start_time_ms": provider_history_start_ms,
            "provider_history_start_time_utc": (
                _iso_ms(provider_history_start_ms)
                if provider_history_start_ms is not None else None
            ),
            "provider_history_bars_skipped": provider_history_bars_skipped,
            "provider_history_discovery_probes": provider_history_discovery_probes,
            "optional_fields_refresh": refresh_optional_fields,
            "forced_full_rebuild": force_rebuild,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    )
    return coverage, len(incoming)


async def run(args: argparse.Namespace) -> dict[str, Any]:
    if args.mode == "daily" and not MANIFEST_PATH.is_file():
        raise RuntimeError(
            "missing initial archive manifest; "
            "run workflow_dispatch with mode=initial first"
        )

    start_date = date.fromisoformat(args.start_date)
    start_ms = int(datetime.combine(start_date, time.min, tzinfo=UTC).timestamp() * 1000)
    now_ms = int(datetime.now(tz=UTC).timestamp() * 1000)
    client = BingXClient(
        {
            "base_url": BINGX_API_BASE,
            "rate_limit_qps": float(os.environ.get("BINGX_ARCHIVE_QPS", "0.2")),
            "contract_type": "linear",
        }
    )
    await client.initialize()
    results: dict[str, Any] = {}
    previous_manifest = (
        json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        if MANIFEST_PATH.is_file()
        else {}
    )
    previous_archives = previous_manifest.get("archives", {})
    try:
        for symbol in args.symbols:
            for timeframe in args.timeframes:
                archive_path = _archive_path(symbol, timeframe)
                previous_coverage = previous_archives.get(f"{symbol}:{timeframe}", {})
                force_rebuild = args.mode == "daily" and _requires_strict_5m_rebuild(
                    timeframe,
                    archive_path.is_file(),
                    previous_coverage,
                )
                LOGGER.info(
                    "archive %s %s mode=%s force_rebuild=%s",
                    symbol,
                    timeframe,
                    args.mode,
                    force_rebuild,
                )
                report, _ = await _download_pair(
                    client,
                    symbol=symbol,
                    timeframe=timeframe,
                    mode=args.mode,
                    start_ms=start_ms,
                    now_ms=now_ms,
                    refresh_optional_fields=args.refresh_optional_fields,
                    force_rebuild=force_rebuild,
                )
                results[f"{symbol}:{timeframe}"] = report
    finally:
        await client.close()

    manifest = {
        "schema_version": 1,
        "exchange": "BingX",
        "market": "USDT-M perpetual swaps",
        "source_endpoint": "/openApi/swap/v3/quote/klines",
        "generated_at": datetime.now(tz=UTC).isoformat(),
        "requested_history_start_utc": _iso_ms(start_ms),
        "downloaded_through_utc": _iso_ms(now_ms),
        "mode": args.mode,
        "symbols": list(args.symbols),
        "timeframes": list(args.timeframes),
        "interval_ms": TIMEFRAME_MS,
        "archives": results,
    }
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest




def _resolve_timeframes(
    requested: str | None,
    mode: str,
    manifest_path: Path = MANIFEST_PATH,
) -> tuple[str, ...]:
    if requested:
        return tuple(item.strip() for item in requested.split(",") if item.strip())
    if mode == "daily" and manifest_path.exists():
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        configured = tuple(previous.get("timeframes") or DEFAULT_TIMEFRAMES)
        # Keep the existing archive coverage and add required native research
        # intervals introduced after the initial backfill. Preserve order and
        # avoid duplicate API requests.
        return tuple(dict.fromkeys((*configured, *DAILY_REQUIRED_TIMEFRAMES)))
    return DEFAULT_TIMEFRAMES


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("initial", "daily"), default="daily")
    parser.add_argument("--start-date", default="2021-01-01")
    parser.add_argument("--symbols", default=",".join(SYMBOLS))
    parser.add_argument("--timeframes")
    parser.add_argument(
        "--refresh-optional-fields",
        action="store_true",
        help="re-fetch every covered candle to enrich new optional fields such as taker-buy volume",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.symbols = tuple(item.strip().upper() for item in args.symbols.split(",") if item.strip())
    args.timeframes = _resolve_timeframes(
        args.timeframes, args.mode, MANIFEST_PATH
    )
    unknown = sorted(set(args.timeframes) - set(TIMEFRAME_MS))
    if unknown:
        raise SystemExit(f"unsupported archive timeframes: {', '.join(unknown)}")
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    manifest = asyncio.run(run(args))
    LOGGER.info(
        "archive complete: pairs=%s bars=%s",
        len(manifest["archives"]),
        sum(item["bar_count"] for item in manifest["archives"].values()),
    )


if __name__ == "__main__":
    main()
