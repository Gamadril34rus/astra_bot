#!/usr/bin/env python3
"""Append-only BingX USDT-M funding archive; Python standard library only."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path
from typing import Any

API = "https://open-api.bingx.com/openApi/swap/v2/quote/fundingRate"
SYMBOLS = ("BTC-USDT", "ETH-USDT", "SOL-USDT", "HYPE-USDT", "INJ-USDT")
FIELDS = ("symbol", "funding_time_ms", "funding_time_utc", "funding_rate")
WINDOW_MS = 30 * 24 * 60 * 60 * 1000
OVERLAP_MS = 2 * 24 * 60 * 60 * 1000
FUNDING_INTERVAL_MS = {
    "BTC-USDT": 8 * 60 * 60 * 1000,
    "ETH-USDT": 8 * 60 * 60 * 1000,
    "SOL-USDT": 8 * 60 * 60 * 1000,
    "HYPE-USDT": 4 * 60 * 60 * 1000,
    "INJ-USDT": 8 * 60 * 60 * 1000,
}
GAP_TOLERANCE_MS = 60_000
LOG = logging.getLogger("bingx_funding_archive")


def utc_text(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat().replace("+00:00", "Z")


def parse_event(item: dict[str, Any], symbol: str) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError(f"Bad event: {item!r}")
    raw_time = item.get("fundingTime", item.get("funding_time", item.get("time")))
    raw_rate = item.get("fundingRate", item.get("funding_rate", item.get("rate")))
    if raw_time is None or raw_rate is None:
        raise ValueError(f"Missing timestamp/rate: {item!r}")
    timestamp = int(raw_time)
    if timestamp <= 0:
        raise ValueError(f"Invalid timestamp: {timestamp}")
    try:
        rate = Decimal(str(raw_rate))
    except InvalidOperation as exc:
        raise ValueError(f"Invalid rate: {raw_rate!r}") from exc
    if not rate.is_finite():
        raise ValueError(f"Non-finite rate: {raw_rate!r}")
    returned_symbol = item.get("symbol")
    if returned_symbol and returned_symbol.upper() != symbol:
        raise ValueError(f"Symbol mismatch: {returned_symbol}")
    return {
        "symbol": symbol,
        "funding_time_ms": timestamp,
        "funding_time_utc": utc_text(timestamp),
        "funding_rate": format(rate, "f"),
    }


def diagnose_null_window(symbol: str, start: int, end: int) -> dict[str, Any]:
    """Probe BingX parameter variants after a successful-but-null historical response."""
    probes: dict[str, Any] = {}
    variants = {
        "start_only": {"symbol": symbol, "startTime": start, "limit": 10},
        "start_end_1day": {
            "symbol": symbol,
            "startTime": start,
            "endTime": min(start + 24 * 60 * 60 * 1000 - 1, end),
            "limit": 10,
        },
        "end_only": {"symbol": symbol, "endTime": end, "limit": 10},
        "latest": {"symbol": symbol, "limit": 10},
    }
    for name, params in variants.items():
        query = urllib.parse.urlencode(params)
        request = urllib.request.Request(
            f"{API}?{query}",
            headers={"User-Agent": "ASTRA-BingX-Funding-Archive/1.0"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode())
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, dict):
                data = data.get("data", data.get("list", data.get("rows")))
            timestamps = []
            if isinstance(data, list):
                for row in data:
                    if isinstance(row, dict):
                        raw_timestamp = row.get(
                            "fundingTime", row.get("funding_time", row.get("time"))
                        )
                        try:
                            timestamps.append(int(raw_timestamp))
                        except (TypeError, ValueError):
                            pass
            probes[name] = {
                "code": payload.get("code") if isinstance(payload, dict) else None,
                "msg": payload.get("msg") if isinstance(payload, dict) else None,
                "data_type": type(data).__name__,
                "records": len(data) if isinstance(data, list) else None,
                "min_funding_time": min(timestamps) if timestamps else None,
                "max_funding_time": max(timestamps) if timestamps else None,
                "sample": data[:2] if isinstance(data, list) else None,
            }
        except Exception as exc:
            probes[name] = {"error": str(exc)}
        time.sleep(1.2)
    LOG.warning(
        "%s: null-window diagnostic [%s,%s]: %s",
        symbol,
        utc_text(start),
        utc_text(end),
        json.dumps(probes, sort_keys=True),
    )
    return probes


def request_window(symbol: str, start: int, end: int) -> list[dict[str, Any]] | None:
    query = urllib.parse.urlencode(
        {"symbol": symbol, "startTime": start, "endTime": end, "limit": 1000}
    )
    request = urllib.request.Request(
        f"{API}?{query}",
        headers={"User-Agent": "ASTRA-BingX-Funding-Archive/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"BingX request failed for {symbol} [{start},{end}]: {exc}"
        ) from exc
    if not isinstance(payload, dict) or str(payload.get("code")) != "0":
        raise RuntimeError(f"BingX API error: {payload!r}")
    data = payload.get("data")
    if isinstance(data, dict):
        data = data.get("data", data.get("list", data.get("rows")))
    # BingX may return code=0/data=null for a wide historical interval.
    # None is distinct from []: caller retries the interval in smaller chunks.
    if data is None and not payload.get("msg"):
        return None
    if not isinstance(data, list):
        raise RuntimeError(f"Unexpected response shape: {payload!r}")
    if len(data) >= 1000:
        raise RuntimeError(
            f"{symbol}: API returned 1000 rows for a 30-day window; "
            "refusing possible truncation"
        )
    return [
        parse_event(row, symbol)
        for row in data
        if start
        <= int(row.get("fundingTime", row.get("funding_time", row.get("time", 0))))
        <= end
    ]


def read_csv(path: Path) -> dict[tuple[str, int], dict[str, Any]]:
    output: dict[tuple[str, int], dict[str, Any]] = {}
    if not path.exists():
        return output
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"Unexpected CSV schema: {reader.fieldnames}")
        for row in reader:
            key = (row["symbol"], int(row["funding_time_ms"]))
            if (
                key in output
                and Decimal(output[key]["funding_rate"]) != Decimal(row["funding_rate"])
            ):
                raise ValueError(f"Conflicting duplicate: {key}")
            output[key] = row
    return output


def atomic_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_path = tempfile.mkstemp(
        prefix=path.name, suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(file_descriptor, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)


def load_symbol(symbol: str, start: int, end: int) -> tuple[list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    windows = 0
    cursor = start
    while cursor <= end:
        stop = min(cursor + WINDOW_MS - 1, end)
        chunk = request_window(symbol, cursor, stop)
        windows += 1
        if chunk is None:
            LOG.warning(
                "%s: BingX returned data=null for %s..%s; retrying as 7-day windows",
                symbol,
                utc_text(cursor),
                utc_text(stop),
            )
            subcursor = cursor
            while subcursor <= stop:
                substop = min(subcursor + 7 * 24 * 60 * 60 * 1000 - 1, stop)
                subrows = request_window(symbol, subcursor, substop)
                windows += 1
                if subrows is None:
                    diagnostics = diagnose_null_window(symbol, subcursor, substop)
                    raise RuntimeError(
                        f"{symbol}: BingX returned data=null even for 7-day interval "
                        f"[{subcursor},{substop}]; "
                        f"parameter probes={json.dumps(diagnostics, sort_keys=True)}"
                    )
                rows.extend(subrows)
                subcursor = substop + 1
                if subcursor <= stop:
                    time.sleep(1.2)
        else:
            rows.extend(chunk)
        cursor = stop + 1
        if cursor <= end:
            time.sleep(1.2)
    return rows, windows


def funding_gap_stats(symbol: str, timestamps: list[int]) -> dict[str, Any]:
    """Report gaps against both the legacy 8h threshold and symbol cadence."""
    intervals = [right - left for left, right in pairwise(sorted(timestamps))]
    legacy_gaps = [
        interval for interval in intervals
        if interval > 8 * 60 * 60 * 1000 + GAP_TOLERANCE_MS
    ]
    expected_interval = FUNDING_INTERVAL_MS[symbol]
    expected_gaps = [
        interval for interval in intervals
        if interval > expected_interval + GAP_TOLERANCE_MS
    ]
    return {
        "records": len(timestamps),
        "first_timestamp_ms": timestamps[0] if timestamps else None,
        "last_timestamp_ms": timestamps[-1] if timestamps else None,
        "first_timestamp_utc": utc_text(timestamps[0]) if timestamps else None,
        "last_timestamp_utc": utc_text(timestamps[-1]) if timestamps else None,
        "expected_interval_ms": expected_interval,
        "gaps_over_expected_interval": len(expected_gaps),
        "max_gap_over_expected_interval_ms": max(expected_gaps, default=0),
        "gaps_over_8h": len(legacy_gaps),
        "max_gap_ms": max(legacy_gaps, default=0),
        "status": "available" if timestamps else "no_data",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("initial", "daily"), default="daily")
    parser.add_argument("--start-date", default="2025-11-20")
    parser.add_argument("--end-date")
    parser.add_argument(
        "--archive-dir",
        type=Path,
        default=Path("data/bingx_usdm/funding"),
    )
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    end_date = (
        date.fromisoformat(args.end_date)
        if args.end_date
        else datetime.now(UTC).date()
    )
    end = int(
        datetime.combine(
            end_date + timedelta(days=1),
            datetime.min.time(),
            UTC,
        ).timestamp()
        * 1000
    ) - 1
    now = int(datetime.now(UTC).timestamp() * 1000)
    end = min(end, now)
    args.archive_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.archive_dir / "funding_rates.csv"
    manifest_path = args.archive_dir / "manifest.json"
    existing = read_csv(csv_path)
    if args.mode == "initial" or not existing:
        start = int(
            datetime.combine(
                date.fromisoformat(args.start_date),
                datetime.min.time(),
                UTC,
            ).timestamp()
            * 1000
        )
    else:
        start = max(0, max(timestamp for _, timestamp in existing) - OVERLAP_MS)
    if start > end:
        raise SystemExit("Start date is after end date")

    fetched: list[dict[str, Any]] = []
    windows = 0
    for symbol in SYMBOLS:
        rows, requested_windows = load_symbol(symbol, start, end)
        fetched.extend(rows)
        windows += requested_windows
        LOG.info("%s: fetched %d records", symbol, len(rows))

    added = 0
    duplicates = 0
    conflicts = []
    for row in fetched:
        key = (row["symbol"], row["funding_time_ms"])
        old = existing.get(key)
        if old is None:
            existing[key] = row
            added += 1
        elif Decimal(old["funding_rate"]) == Decimal(row["funding_rate"]):
            duplicates += 1
        else:
            conflicts.append(
                {
                    "key": key,
                    "stored": old["funding_rate"],
                    "received": row["funding_rate"],
                }
            )
    if conflicts:
        conflict_path = args.archive_dir / "funding_conflicts.json"
        conflict_path.write_text(
            json.dumps(conflicts, indent=2),
            encoding="utf-8",
        )
        raise RuntimeError(f"{len(conflicts)} conflicting settlements; CSV not changed")

    ordered = sorted(
        existing.values(),
        key=lambda row: (row["symbol"], int(row["funding_time_ms"])),
    )
    atomic_csv(csv_path, ordered)
    stats = {}
    for symbol in SYMBOLS:
        timestamps = sorted(
            int(row["funding_time_ms"])
            for row in ordered
            if row["symbol"] == symbol
        )
        stats[symbol] = funding_gap_stats(symbol, timestamps)

    manifest = {
        "schema_version": 1,
        "exchange": "BingX",
        "market": "USDT-M perpetual swaps",
        "endpoint": API,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "mode": args.mode,
        "requested_start_ms": start,
        "requested_end_ms": end,
        "symbols": stats,
        "run": {
            "windows_requested": windows,
            "fetched_records": len(fetched),
            "new_records": added,
            "overlap_duplicates": duplicates,
            "conflicts": 0,
            "csv_sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
        },
    }
    temporary_manifest = manifest_path.with_suffix(".json.tmp")
    temporary_manifest.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary_manifest, manifest_path)
    LOG.info(
        "Updated archive: +%d records, %d overlap duplicates",
        added,
        duplicates,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
