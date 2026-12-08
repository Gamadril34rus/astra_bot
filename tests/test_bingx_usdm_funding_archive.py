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
