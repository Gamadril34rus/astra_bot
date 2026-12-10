from __future__ import annotations

from datetime import datetime, timezone

import pytest
from astra_bot.decision.tu_demo_feed import _iso_timestamp


def test_iso_timestamp_accepts_utc_z_and_explicit_offset():
    assert _iso_timestamp("2026-12-10T00:00:00Z") == datetime(
        2026, 12, 10, tzinfo=timezone.utc
    ).timestamp()
    assert _iso_timestamp("2026-12-10T03:00:00+03:00") == datetime(
        2026, 12, 10, tzinfo=timezone.utc
    ).timestamp()


@pytest.mark.parametrize(
    "value",
    [
        "2026-12-10T00:00:00",
        "2026-12-10 00:00:00",
        "",
        "not-a-timestamp",
        None,
    ],
)
def test_iso_timestamp_rejects_naive_or_invalid_values(value):
    assert _iso_timestamp(value) is None


def test_snapshot_capture_time_reads_poller_schema_and_legacy_schema():
    from astra_bot.decision.tu_demo_feed import _snapshot_capture_time

    expected = datetime(2026, 12, 10, tzinfo=timezone.utc).timestamp()
    assert _snapshot_capture_time({"capture_time_utc": "2026-12-10T00:00:00Z"}) == expected
    assert _snapshot_capture_time({"fetched_at": "2026-12-10T00:00:00Z"}) == expected


def test_candidate_rejects_unaligned_tu_snapshot():
    from astra_bot.decision.tu_demo_feed import build_tu_candidate

    snapshot = {
        "capture_time_utc": "2026-12-10T00:00:00Z",
        "provider_bar_close_time_utc": None,
        "alignment_verified": False,
        "timeframes": {},
        "fingerprint": "0123456789abcdef0123456789abcdef",
    }
    assert build_tu_candidate("BTC-USDT", snapshot, [], now=1796860800.0) is None


def test_candidate_rejects_missing_alignment_evidence():
    from astra_bot.decision.tu_demo_feed import build_tu_candidate

    snapshot = {
        "fetched_at": "2026-12-10T00:00:00Z",
        "timeframes": {},
        "fingerprint": "0123456789abcdef0123456789abcdef",
    }
    assert build_tu_candidate("BTC-USDT", snapshot, [], now=1796860800.0) is None
