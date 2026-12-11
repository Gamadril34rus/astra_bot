from __future__ import annotations

import json
from datetime import UTC, datetime

from astra_bot.decision.tu_signal_consensus import TimeframeVotes, VoteCounts
from scripts import poll_tu_signals


def _votes():
    return TimeframeVotes(
        moving_averages=VoteCounts(buy=8, neutral=1, sell=3),
        indicators=VoteCounts(buy=9, neutral=1, sell=3),
    )


def test_poll_once_writes_atomic_api_snapshot_with_capture_timestamp(tmp_path, monkeypatch):
    captured = datetime.now(UTC).isoformat(timespec="seconds")
    monkeypatch.setattr(
        poll_tu_signals,
        "poll_tu_api_universe",
        lambda symbols: _resolved(({
            "BTC-USDT": {
                "ticker_id": 149,
                "capture_time_utc": captured,
                "timeframes": {"30m": _votes(), "1h": _votes()},
            }
        }, {})),
    )
    monkeypatch.setattr(poll_tu_signals, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(poll_tu_signals, "JOURNAL_PATH", tmp_path / "journal.jsonl")
    monkeypatch.setattr(poll_tu_signals, "HEALTH_PATH", tmp_path / "health.json")
    monkeypatch.setattr(poll_tu_signals, "LATEST_PATH", tmp_path / "latest.json")

    result = poll_tu_signals.asyncio.run(poll_tu_signals.poll_once(("BTC-USDT",)))
    latest = json.loads((tmp_path / "latest.json").read_text())
    snapshot = latest["snapshots"]["BTC-USDT"]

    assert result["successful_symbols"] == ["BTC-USDT"]
    assert snapshot["fetched_at"] == captured
    assert snapshot["capture_time_utc"] == captured
    assert snapshot["provider_bar_close_time_utc"] is None
    assert snapshot["alignment_verified"] is False
    assert snapshot["ticker_id"] == 149


async def _resolved(value):
    return value
