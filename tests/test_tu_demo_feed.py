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
