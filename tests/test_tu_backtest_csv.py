from __future__ import annotations

import pytest
from astra_bot.research.tu_backtest_csv import (
    load_bingx_15m_csv,
    load_funding_csv,
    load_signal_csv,
)


def test_load_bingx_archive_maps_native_15m_timestamps(tmp_path):
    path = tmp_path / "BTCUSDT_15m.csv"
    path.write_text(
        "open_time,open_time_utc,open,high,low,close\n"
        "1000,1970-01-01T00:00:01Z,10,11,9,10.5\n"
        "901000,1970-01-01T00:15:01Z,10.5,12,10,11\n",
        encoding="utf-8",
    )
    candles = load_bingx_15m_csv(path)
    assert candles[0]["open_time_ms"] == 1000
    assert candles[0]["close_time_ms"] == 901000
    assert candles[1]["open_time_ms"] == 901000


def test_load_bingx_archive_rejects_gaps(tmp_path):
    path = tmp_path / "BTCUSDT_15m.csv"
    path.write_text(
        "open_time,open,high,low,close\n"
        "1000,10,11,9,10.5\n"
        "1801000,10.5,12,10,11\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="candle_gap_or_overlap"):
        load_bingx_15m_csv(path)


def test_load_bingx_archive_rejects_impossible_ohlc(tmp_path):
    path = tmp_path / "BTCUSDT_15m.csv"
    path.write_text(
        "open_time,open,high,low,close\\n"
        "1000,10,9,8,10.5\\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid_candle_ohlc"):
        load_bingx_15m_csv(path)


def test_load_signal_csv_requires_explicit_boolean_values(tmp_path):
    path = tmp_path / "signals.csv"
    path.write_text(
        "symbol,available_at_ms,side,status_calibrated,entry_eligible\n"
        "BTC-USDT,1000,long,true,false\n",
        encoding="utf-8",
    )
    signals = load_signal_csv(path, "BTCUSDT")
    assert signals == [
        {
            "available_at_ms": 1000,
            "side": "long",
            "status_calibrated": True,
            "entry_eligible": False,
        }
    ]
    path.write_text(
        "symbol,available_at_ms,side,status_calibrated,entry_eligible\n"
        "BTC-USDT,1000,long,yes,no\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid_signal_boolean"):
        load_signal_csv(path, "BTCUSDT")


def test_load_funding_filters_symbol_and_normalizes_name(tmp_path):
    path = tmp_path / "funding.csv"
    path.write_text(
        "symbol,funding_time_ms,funding_rate\n"
        "BTC-USDT,1000,0.0001\n"
        "ETH-USDT,2000,-0.0002\n",
        encoding="utf-8",
    )
    assert load_funding_csv(path, "BTCUSDT") == [
        {"funding_time_ms": 1000, "funding_rate": 0.0001}
    ]
