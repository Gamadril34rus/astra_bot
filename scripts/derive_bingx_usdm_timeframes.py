#!/usr/bin/env python3
"""Derive complete higher-timeframe bars from verified BingX USDT-M 15m candles.

Only 30m, 4h and 1d UTC buckets are supported. Partial buckets are omitted;
missing 15m constituents are never interpolated or synthesized.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import tempfile
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

BASE_INTERVAL_MS = 15 * 60 * 1000
TARGET_INTERVALS_MS = {
    "30m": 30 * 60 * 1000,
    "4h": 4 * 60 * 60 * 1000,
    "1d": 24 * 60 * 60 * 1000,
}
CSV_FIELDS = (
    "open_time", "open_time_utc", "open", "high", "low", "close",
    "volume", "quote_volume", "trades_count", "taker_buy_volume",
    "taker_buy_quote_volume",
)


def _decimal(value: Any, *, field: str, allow_blank: bool = False) -> Decimal | None:
    if value in (None, "") and allow_blank:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"invalid_{field}:{value!r}") from exc
    if not result.is_finite():
        raise ValueError(f"non_finite_{field}:{value!r}")
    return result


def read_15m_csv(path: Path) -> tuple[list[dict[str, str]], str]:
    if not path.is_file():
        raise FileNotFoundError(f"source_archive_missing:{path}")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        required = set(CSV_FIELDS) - {"taker_buy_volume", "taker_buy_quote_volume"}
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"source_missing_columns:{','.join(sorted(missing))}")
        rows = []
        for raw in reader:
            row = dict(raw)
            row.setdefault("taker_buy_volume", "")
            row.setdefault("taker_buy_quote_volume", "")
            rows.append(row)
    if not rows:
        raise ValueError(f"empty_source_archive:{path}")
    seen: set[int] = set()
    for row in rows:
        opened = int(row["open_time"])
        if opened < 0 or opened % BASE_INTERVAL_MS:
            raise ValueError(f"misaligned_15m_open_time:{opened}")
        if opened in seen:
            raise ValueError(f"duplicate_15m_open_time:{opened}")
        seen.add(opened)
        for field in ("open", "high", "low", "close", "volume", "quote_volume"):
            number = _decimal(row[field], field=field)
            if number is None:
                raise ValueError(f"invalid_source_{field}:{opened}")
            if field in ("open", "high", "low", "close") and number <= 0:
                raise ValueError(f"invalid_source_{field}:{opened}")
            if number < 0:
                raise ValueError(f"invalid_source_{field}:{opened}")
        if _decimal(row["high"], field="high") < max(
            _decimal(row[field], field=field) for field in ("open", "close", "low")
        ):
            raise ValueError(f"invalid_source_high:{opened}")
        if _decimal(row["low"], field="low") > min(
            _decimal(row[field], field=field) for field in ("open", "close", "high")
        ):
            raise ValueError(f"invalid_source_low:{opened}")
        trades = int(row["trades_count"] or 0)
        if trades < 0:
            raise ValueError(f"invalid_source_trades_count:{opened}")
        for field in ("taker_buy_volume", "taker_buy_quote_volume"):
            value = _decimal(row[field], field=field, allow_blank=True)
            if value is not None and value < 0:
                raise ValueError(f"invalid_source_{field}:{opened}")
    return sorted(rows, key=lambda row: int(row["open_time"])), digest


def derive_rows(
    source_rows: list[dict[str, str]], timeframe: str
) -> tuple[list[dict[str, str]], dict[str, int]]:
    if timeframe not in TARGET_INTERVALS_MS:
        raise ValueError(f"unsupported_derived_timeframe:{timeframe}")
    target_ms = TARGET_INTERVALS_MS[timeframe]
    expected_count = target_ms // BASE_INTERVAL_MS
    buckets: dict[int, list[dict[str, str]]] = defaultdict(list)
    for row in source_rows:
        opened = int(row["open_time"])
        buckets[(opened // target_ms) * target_ms].append(row)

    output: list[dict[str, str]] = []
    skipped = 0
    for bucket_open, rows in sorted(buckets.items()):
        rows.sort(key=lambda row: int(row["open_time"]))
        expected_times = list(range(bucket_open, bucket_open + target_ms, BASE_INTERVAL_MS))
        actual_times = [int(row["open_time"]) for row in rows]
        if len(rows) != expected_count or actual_times != expected_times:
            skipped += 1
            continue
        def total(field: str, bucket_rows: list[dict[str, str]] = rows) -> str:
            values = [
                _decimal(row[field], field=field, allow_blank=True)
                for row in bucket_rows
            ]
            if any(value is None for value in values):
                return ""
            return format(sum(values, Decimal(0)), "f")
        first, last = rows[0], rows[-1]
        output.append({
            "open_time": str(bucket_open),
            "open_time_utc": datetime.fromtimestamp(bucket_open / 1000, UTC).isoformat(),
            "open": first["open"],
            "high": format(max(_decimal(row["high"], field="high") for row in rows), "f"),
            "low": format(min(_decimal(row["low"], field="low") for row in rows), "f"),
            "close": last["close"],
            "volume": total("volume"),
            "quote_volume": total("quote_volume"),
            "trades_count": str(sum(int(row["trades_count"] or 0) for row in rows)),
            "taker_buy_volume": total("taker_buy_volume"),
            "taker_buy_quote_volume": total("taker_buy_quote_volume"),
        })
    return output, {
        "source_bar_count": len(source_rows),
        "derived_bar_count": len(output),
        "skipped_incomplete_bucket_count": skipped,
    }


def write_csv(path: Path, rows: list[dict[str, str]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_source_manifest(
    archive_dir: Path, symbol: str, source_sha256: str
) -> None:
    """Require the 15m CSV hash to match the BingX archive manifest."""
    manifest_path = archive_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"source_manifest_missing:{manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entry = (manifest.get("archives") or {}).get(f"{symbol}:15m")
    if not isinstance(entry, dict):
        raise ValueError(f"source_manifest_entry_missing:{symbol}:15m")
    expected = entry.get("sha256")
    if not isinstance(expected, str) or expected != source_sha256:
        raise ValueError(
            f"source_manifest_sha256_mismatch:{symbol}:15m:"
            f"expected={expected!r}:actual={source_sha256}"
        )


def derive_archive(
    archive_dir: Path,
    *,
    symbols: tuple[str, ...],
    timeframes: tuple[str, ...],
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "schema_version": 1,
        "exchange": "BingX",
        "market": "USDT-M perpetual swaps",
        "source_timeframe": "15m",
        "derivation": "UTC aligned OHLCV aggregation; complete constituent bars only",
        "results": {},
    }
    for symbol in symbols:
        source_path = archive_dir / f"{symbol.replace('-', '')}_15m.csv"
        source_rows, source_sha = read_15m_csv(source_path)
        verify_source_manifest(archive_dir, symbol, source_sha)
        for timeframe in timeframes:
            rows, stats = derive_rows(source_rows, timeframe)
            output_path = archive_dir / f"{symbol.replace('-', '')}_{timeframe}.csv"
            output_sha = write_csv(output_path, rows)
            report["results"][f"{symbol}:{timeframe}"] = {
                **stats,
                "source_path": str(source_path),
                "source_sha256": source_sha,
                "output_path": str(output_path),
                "output_sha256": output_sha,
                "first_open_time_ms": int(rows[0]["open_time"]) if rows else None,
                "last_open_time_ms": int(rows[-1]["open_time"]) if rows else None,
                "entry_eligible": False,
            }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, default=Path("data/bingx_usdm"))
    parser.add_argument("--symbols", default="BTC-USDT,ETH-USDT,SOL-USDT,HYPE-USDT,INJ-USDT")
    parser.add_argument("--timeframes", default="30m,4h,1d")
    args = parser.parse_args()
    report = derive_archive(
        args.archive_dir,
        symbols=tuple(item.strip().upper() for item in args.symbols.split(",") if item.strip()),
        timeframes=tuple(item.strip() for item in args.timeframes.split(",") if item.strip()),
    )
    manifest = args.archive_dir / "derived_timeframes_manifest.json"
    manifest.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"manifest": str(manifest), "results": report["results"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
