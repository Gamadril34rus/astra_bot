import importlib.util
from decimal import Decimal
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "archive_bingx_usdm_funding.py"
spec = importlib.util.spec_from_file_location("funding_archive", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_parse_event_normalizes_timestamp_and_rate():
    row = module.parse_event({"symbol": "BTC-USDT", "fundingTime": 1760000000000,
                              "fundingRate": "0.0001"}, "BTC-USDT")
    assert row["funding_time_ms"] == 1760000000000
    assert row["funding_rate"] == "0.0001"
    assert row["funding_time_utc"].endswith("Z")


def test_parse_event_rejects_nonfinite_rate():
    try:
        module.parse_event({"fundingTime": 1760000000000, "fundingRate": "NaN"}, "BTC-USDT")
    except ValueError:
        pass
    else:
        raise AssertionError("NaN funding must be rejected")


def test_atomic_csv_roundtrip_and_schema(tmp_path):
    row = {"symbol": "BTC-USDT", "funding_time_ms": 1760000000000,
           "funding_time_utc": "2025-10-09T08:53:20Z", "funding_rate": "0.0001"}
    path = tmp_path / "funding.csv"
    module.atomic_csv(path, [row])
    loaded = module.read_csv(path)
    assert loaded[("BTC-USDT", 1760000000000)]["funding_rate"] == "0.0001"


def test_conflicting_existing_duplicate_is_rejected(tmp_path):
    path = tmp_path / "funding.csv"
    path.write_text("symbol,funding_time_ms,funding_time_utc,funding_rate\nBTC-USDT,1,x,0.1\nBTC-USDT,1,x,0.2\n")
    try:
        module.read_csv(path)
    except ValueError as exc:
        assert "Conflicting duplicate" in str(exc)
    else:
        raise AssertionError("conflicting duplicate must fail")


def test_decimal_rates_compare_numerically():
    assert Decimal("0.000100") == Decimal("0.0001")


def test_load_symbol_retries_null_wide_window_as_seven_day_chunks(monkeypatch):
    calls = []

    def fake_request(symbol, start, end):
        calls.append((start, end))
        if end - start + 1 > 7 * 24 * 60 * 60 * 1000:
            return None
        return []

    monkeypatch.setattr(module, "request_window", fake_request)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)
    start = 1_760_000_000_000
    rows, windows = module.load_symbol(
        "BTC-USDT", start, start + 14 * 24 * 60 * 60 * 1000 - 1
    )
    assert rows == []
    assert windows == 3
    assert len(calls) == 3
    assert all(end - begin + 1 <= 7 * 24 * 60 * 60 * 1000 for begin, end in calls[1:])


def test_funding_gap_stats_uses_four_hour_hype_cadence():
    interval = 4 * 60 * 60 * 1000
    start = 1_760_000_000_000
    stats = module.funding_gap_stats(
        "HYPE-USDT",
        [start + 2 * interval, start, start + interval],
    )
    assert stats["expected_interval_ms"] == interval
    assert stats["gaps_over_expected_interval"] == 0
    assert stats["gaps_over_8h"] == 0
    assert stats["records"] == 3


def test_funding_gap_stats_flags_missing_hype_settlement():
    interval = 4 * 60 * 60 * 1000
    start = 1_760_000_000_000
    stats = module.funding_gap_stats(
        "HYPE-USDT",
        [start, start + 2 * interval],
    )
    assert stats["gaps_over_expected_interval"] == 1
    assert stats["max_gap_over_expected_interval_ms"] == 2 * interval
    # Keep the old 8h field for existing manifest consumers.
    assert stats["gaps_over_8h"] == 0


def test_eight_hour_symbols_keep_eight_hour_funding_cadence():
    interval = 8 * 60 * 60 * 1000
    start = 1_760_000_000_000
    stats = module.funding_gap_stats(
        "BTC-USDT",
        [start, start + 2 * interval],
    )
    assert stats["expected_interval_ms"] == interval
    assert stats["gaps_over_expected_interval"] == 1
