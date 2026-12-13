from __future__ import annotations

import asyncio
from pathlib import Path

from astra_bot.decision.tu_signal_consensus import TimeframeVotes, VoteCounts
from scripts import poll_tu_signals


def _votes() -> dict[str, TimeframeVotes]:
    timeframe = TimeframeVotes(
        moving_averages=VoteCounts(buy=8, neutral=2, sell=1),
        indicators=VoteCounts(buy=7, neutral=2, sell=1),
    )
    return {"30m": timeframe, "1h": timeframe}


def test_poller_marks_capture_time_as_unaligned_not_provider_bar_time(
    tmp_path: Path, monkeypatch
) -> None:
    journal = tmp_path / "journal.jsonl"
    latest_path = tmp_path / "latest.json"
    state_path = tmp_path / "state.json"
    health_path = tmp_path / "health.json"
    events: list[dict] = []
    saved: dict[str, dict] = {}

    async def fake_poll(symbols: tuple[str, ...]):
        assert symbols == ("BTC-USDT",)
        return {"BTC-USDT": _votes()}, {}

    monkeypatch.setattr(poll_tu_signals, "poll_tu_universe", fake_poll)
    monkeypatch.setattr(poll_tu_signals, "_utc_now", lambda: "2026-12-07T10:00:00+00:00")
    monkeypatch.setattr(poll_tu_signals, "_load_state", lambda path=state_path: {})
    monkeypatch.setattr(poll_tu_signals, "_append_events", lambda value, path=journal: events.extend(value))

    def save(path: Path, payload: dict) -> None:
        saved[path.name] = payload

    monkeypatch.setattr(poll_tu_signals, "_save_json", save)
    monkeypatch.setattr(poll_tu_signals, "JOURNAL_PATH", journal)
    monkeypatch.setattr(poll_tu_signals, "LATEST_PATH", latest_path)
    monkeypatch.setattr(poll_tu_signals, "STATE_PATH", state_path)
    monkeypatch.setattr(poll_tu_signals, "HEALTH_PATH", health_path)

    result = asyncio.run(poll_tu_signals.poll_once(("BTC-USDT",)))

    assert result["successful_symbols"] == ["BTC-USDT"]
    assert len(events) == 1
    assert events[0]["capture_time_utc"] == "2026-12-07T10:00:00+00:00"
    assert events[0]["provider_bar_close_time_utc"] is None
    assert events[0]["alignment_verified"] is False
    latest = saved["latest.json"]["snapshots"]["BTC-USDT"]
    assert latest["capture_time_utc"] == "2026-12-07T10:00:00+00:00"
    assert latest["provider_bar_close_time_utc"] is None
    assert latest["alignment_verified"] is False
