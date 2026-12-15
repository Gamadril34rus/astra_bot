#!/usr/bin/env python3
"""regen_bingx_manifest.py — единый манифест архива data/bingx_usdm.

Archive-скрипт перезаписывает manifest.json результатами последнего прогона;
при поэтапной загрузке (разные старты по символам/ТФ из-за пределов глубины
API и листингов) единый манифест собирается этой утилитой из фактических
CSV: покрытие, бары, первый/последний бар, гэпы сетки, дубликаты.
"""
from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path

ARCHIVE_DIR = Path("data/bingx_usdm")
TF_MS = {
    "5m": 5 * 60_000, "15m": 15 * 60_000, "30m": 30 * 60_000, "1h": 60 * 60_000,
    "4h": 4 * 60 * 60_000, "1d": 24 * 60 * 60_000,
}


def scan_pair(path: Path, timeframe: str) -> dict:
    opens: list[int] = []
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            opens.append(int(row["open_time"]))
    opens.sort()
    step = TF_MS[timeframe]
    gaps = []
    for prev, cur in zip(opens, opens[1:]):
        if cur - prev > step:
            gaps.append({
                "after_open_utc": datetime.fromtimestamp(prev / 1000, tz=UTC).isoformat(),
                "until_open_utc": datetime.fromtimestamp(cur / 1000, tz=UTC).isoformat(),
                "missing_bars": (cur - prev) // step - 1,
            })
    return {
        "bar_count": len(opens),
        "first_open_utc": datetime.fromtimestamp(opens[0] / 1000, tz=UTC).isoformat()
        if opens else None,
        "last_open_utc": datetime.fromtimestamp(opens[-1] / 1000, tz=UTC).isoformat()
        if opens else None,
        "duplicates": len(opens) - len(set(opens)),
        "grid_gaps": len(gaps),
        "gap_details": gaps[:10],
    }


def main() -> int:
    archives: dict[str, dict] = {}
    symbols, timeframes = set(), set()
    for path in sorted(ARCHIVE_DIR.glob("*.csv")):
        stem = path.stem  # BTCUSDT_30m
        _symbol, timeframe = stem.rsplit("_", 1)
        if timeframe not in TF_MS:
            continue
        symbol = _symbol[:3] + "-USDT" if not _symbol.endswith("USDT") else _symbol
        symbol = _symbol.replace("USDT", "-USDT")
        key = f"{symbol}:{timeframe}"
        archives[key] = scan_pair(path, timeframe)
        symbols.add(symbol)
        timeframes.add(timeframe)
        print(f"{key}: {archives[key]['bar_count']} баров, "
              f"гэпов {archives[key]['grid_gaps']}, "
              f"{archives[key]['first_open_utc'][:10]} .. {archives[key]['last_open_utc'][:10]}")
    manifest = {
        "schema_version": 1,
        "exchange": "BingX",
        "market": "USDT-M perpetual swaps",
        "source_endpoint": "/openApi/swap/v2/quote/klines (archive build) "
                           "+ /openApi/swap/v3/quote/klines (client default)",
        "generated_at": datetime.now(tz=UTC).isoformat(),
        "regenerated_by": "scripts/regen_bingx_manifest.py",
        "symbols": sorted(symbols),
        "timeframes": sorted(timeframes, key=lambda t: TF_MS[t]),
        "interval_ms": TF_MS,
        "archives": archives,
        "notes": [
            "История ограничена глубиной публичного API BingX (по интервалам): "
            "1h ~ с 2024-05, 30m ~ с 2025-03, 15m ~ с 2026-10, 5m ~ с 2026-11, "
            "4h/1d глубже; фактическое покрытие — в каждом archives[*].",
            "Гэпы сетки — реальные пропуски биржи (обслуживание/листинг); "
            "искусственных свечей нет.",
            "Только закрытые свечи; незакрытый хвост исключён.",
        ],
    }
    (ARCHIVE_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"манифест: {len(archives)} пар -> {ARCHIVE_DIR / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
