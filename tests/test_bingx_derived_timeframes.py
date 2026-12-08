from __future__ import annotations

import csv
from pathlib import Path

import pytest

from scripts.derive_bingx_usdm_timeframes import (
    BASE_INTERVAL_MS,
    derive_rows,
    read_15m_csv,
    verify_source_manifest,
    write_csv,
)


def source_row(opened: int, index: int) -> dict[str, str]:
    price = str(100 + index)
    return {
        "open_time": str(opened),
        "open_time_utc": "2026-01-01T00:00:00+00:00",
        "open": price,
        "high": str(102 + index),
        "low": str(99 + index),
        "close": str(101 + index),
        "volume": "2",
        "quote_volume": "200",
        "trades_count": "3",
        "taker_buy_volume": "1",
        "taker_buy_quote_volume": "100",
    }


def test_derive_30m_uses_exact_ohlcv_aggregation() -> None:
    rows, stats = derive_rows(
        [source_row(0, 0), source_row(BASE_INTERVAL_MS, 1)],
        "30m",
    )
    assert len(rows) == 1
    assert rows[0]["open_time"] == "0"
    assert rows[0]["open"] == "100"
    assert rows[0]["high"] == "103"
    assert rows[0]["low"] == "99"
    assert rows[0]["close"] == "102"
    assert rows[0]["volume"] == "4"
    assert rows[0]["quote_volume"] == "400"
    assert rows[0]["trades_count"] == "6"
    assert rows[0]["taker_buy_volume"] == "2"
    assert stats == {
        "source_bar_count": 2,
        "derived_bar_count": 1,
        "skipped_incomplete_bucket_count": 0,
    }


def test_derive_4h_drops_bucket_with_missing_constituent() -> None:
    rows = [source_row(index * BASE_INTERVAL_MS, index) for index in range(16)]
    del rows[7]
    derived, stats = derive_rows(rows, "4h")
    assert derived == []
    assert stats["skipped_incomplete_bucket_count"] == 1


def test_partial_edge_buckets_are_not_synthesized() -> None:
    derived, stats = derive_rows(
        [source_row(BASE_INTERVAL_MS, 0), source_row(2 * BASE_INTERVAL_MS, 1)],
        "30m",
    )
    assert derived == []
    assert stats["skipped_incomplete_bucket_count"] == 2


def test_optional_taker_volume_stays_unknown_if_any_constituent_is_blank() -> None:
    first = source_row(0, 0)
    second = source_row(BASE_INTERVAL_MS, 1)
    second["taker_buy_volume"] = ""
    derived, _ = derive_rows([first, second], "30m")
    assert derived[0]["taker_buy_volume"] == ""
    assert derived[0]["taker_buy_quote_volume"] == "200"


def test_read_15m_rejects_duplicate_timestamps(tmp_path: Path) -> None:
    path = tmp_path / "BTCUSDT_15m.csv"
    rows = [source_row(0, 0), source_row(0, 1)]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match="duplicate_15m_open_time"):
        read_15m_csv(path)


def test_write_csv_roundtrip_and_hash(tmp_path: Path) -> None:
    rows, _ = derive_rows(
        [source_row(0, 0), source_row(BASE_INTERVAL_MS, 1)],
        "30m",
    )
    path = tmp_path / "BTCUSDT_30m.csv"
    digest = write_csv(path, rows)
    assert len(digest) == 64
    with path.open("r", encoding="utf-8", newline="") as handle:
        loaded_rows = list(csv.DictReader(handle))
    assert loaded_rows == rows


def test_read_15m_accepts_legacy_archive_without_taker_buy_columns(tmp_path: Path) -> None:
    path = tmp_path / "BTCUSDT_15m.csv"
    row = source_row(0, 0)
    row.pop("taker_buy_volume")
    row.pop("taker_buy_quote_volume")
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    loaded, _ = read_15m_csv(path)
    assert loaded[0]["taker_buy_volume"] == ""
    assert loaded[0]["taker_buy_quote_volume"] == ""


def test_source_sha_must_match_archive_manifest(tmp_path: Path) -> None:
    manifest = {
        "archives": {
            "BTC-USDT:15m": {"sha256": "a" * 64},
        },
    }
    (tmp_path / "manifest.json").write_text(
        __import__("json").dumps(manifest),
        encoding="utf-8",
    )
    verify_source_manifest(tmp_path, "BTC-USDT", "a" * 64)
    with pytest.raises(ValueError, match="source_manifest_sha256_mismatch"):
        verify_source_manifest(tmp_path, "BTC-USDT", "b" * 64)
