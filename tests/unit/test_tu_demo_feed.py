import json
from datetime import UTC, datetime

from astra_bot.decision.tu_demo_feed import build_tu_candidate, produce_tu_pending


def _votes(buy=8, neutral=1, sell=1):
    return {
        "moving_averages": {"buy": buy, "neutral": neutral, "sell": sell},
        "indicators": {"buy": buy, "neutral": neutral, "sell": sell},
        "combined": {"buy": buy * 2, "neutral": neutral * 2, "sell": sell * 2},
    }


def _candles(now: float, *, count: int = 20):
    rows = []
    # The final row simulates a forming candle; the API may omit this row.
    # Keep its open_time at `now`, so the preceding closed candle closes now.
    first = now - (count - 1) * 900
    for index in range(count):
        price = 100.0 + index * 0.01
        rows.append({
            "open_time": int((first + index * 900) * 1000),
            "open": price,
            "high": price + 1.0,
            "low": price - 1.0,
            "close": price + 0.1,
        })
    return rows


def _snapshot(now: float, *, side: str = "long"):
    stamp = datetime.fromtimestamp(now, UTC).isoformat()
    if side == "long":
        thirty = _votes(8, 1, 1)
        hourly = _votes(7, 1, 2)
    else:
        thirty = _votes(1, 1, 8)
        hourly = _votes(2, 1, 7)
    return {
        "fetched_at": stamp,
        "capture_time_utc": stamp,
        "fingerprint": "a" * 64,
        "timeframes": {"30m": thirty, "1h": hourly},
    }


def test_builds_long_candidate_from_fresh_consensus_and_bingx_candles():
    now = 1_800_000_000.0
    row = build_tu_candidate("BTC-USDT", _snapshot(now), _candles(now), now=now)
    assert row is not None
    assert row["strategy"] == "tu_technical_consensus"
    assert row["side"] == "long"
    assert row["entry"] < row["tp"]
    assert row["stop"] < row["entry"]
    assert row["confidence"] >= 0.62
    assert row["signal_id"].startswith("TU|BTC-USDT|long|")


def test_builds_short_candidate_from_fresh_consensus_and_bingx_candles():
    now = 1_800_000_000.0
    row = build_tu_candidate("ETH-USDT", _snapshot(now, side="short"), _candles(now), now=now)
    assert row is not None
    assert row["side"] == "short"
    assert row["tp"] < row["entry"] < row["stop"]


def test_rejects_stale_or_missing_tu_snapshot():
    now = 1_800_000_000.0
    stale = _snapshot(now - 16 * 60)
    assert build_tu_candidate("BTC-USDT", stale, _candles(now), now=now) is None
    assert build_tu_candidate("BTC-USDT", {}, _candles(now), now=now) is None


def test_rejects_conflicting_or_weak_timeframe_votes():
    now = 1_800_000_000.0
    snapshot = _snapshot(now)
    snapshot["timeframes"]["1h"] = _votes(1, 1, 8)
    assert build_tu_candidate("BTC-USDT", snapshot, _candles(now), now=now) is None

    weak = _snapshot(now)
    weak["timeframes"]["30m"] = _votes(6, 3, 1)
    weak["timeframes"]["1h"] = _votes(6, 3, 1)
    assert build_tu_candidate("BTC-USDT", weak, _candles(now), now=now) is None


def test_accepts_latest_closed_candle_when_forming_bar_is_omitted():
    now = 1_800_000_000.0
    rows = _candles(now)[:-1]
    row = build_tu_candidate("BTC-USDT", _snapshot(now), rows, now=now)

    assert row is not None
    assert row["retest_ts"] == int((now - 15 * 60) * 1000)
    assert row["entry"] == rows[-1]["close"]


def test_rejects_stale_or_insufficient_market_candles():
    now = 1_800_000_000.0
    rows = _candles(now)
    assert build_tu_candidate("BTC-USDT", _snapshot(now), rows[-15:], now=now) is None
    stale = [dict(row) for row in rows]
    stale[-2]["open_time"] = int((now - 3600) * 1000)
    assert build_tu_candidate("BTC-USDT", _snapshot(now), stale, now=now) is None


def test_fingerprint_makes_signal_id_idempotent_for_same_vote_snapshot():
    now = 1_800_000_000.0
    first = build_tu_candidate("BTC-USDT", _snapshot(now), _candles(now), now=now)
    second = build_tu_candidate("BTC-USDT", _snapshot(now), _candles(now), now=now)
    assert first is not None and second is not None
    assert first["signal_id"] == second["signal_id"]


def test_entry_uses_last_confirmed_close_not_forming_candle():
    now = 1_800_000_000.0
    candles = _candles(now)
    candles[-1]["close"] = 999.0
    row = build_tu_candidate("BTC-USDT", _snapshot(now), candles, now=now)
    assert row is not None
    assert row["entry"] == candles[-2]["close"]


def test_snapshot_capture_time_is_accepted_without_legacy_fetched_at():
    now = 1_800_000_000.0
    snapshot = _snapshot(now)
    snapshot.pop("fetched_at")
    row = build_tu_candidate("BTC-USDT", snapshot, _candles(now), now=now)
    assert row is not None


def test_produce_tu_pending_emits_candidate_from_latest_snapshot(tmp_path, monkeypatch):
    now = 1_800_000_000.0
    latest_path = tmp_path / "latest.json"
    latest_path.write_text(
        json.dumps({"snapshots": {"BTC-USDT": _snapshot(now)}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("TU_DEMO_ENABLED", "1")
    monkeypatch.setenv("ZEUS_VST", "1")
    monkeypatch.setenv("ZEUS_MAINNET", "0")

    class FakeClient:
        calls = []

        async def get_candles(self, symbol, timeframe, *, limit):
            self.calls.append((symbol, timeframe, limit))
            return _candles(now)

    client = FakeClient()
    import asyncio

    rows = asyncio.run(
        produce_tu_pending(
            client, symbols=("BTC-USDT",), latest_path=latest_path, now=now
        )
    )

    assert len(rows) == 1
    assert rows[0]["strategy"] == "tu_technical_consensus"
    assert client.calls == [("BTC-USDT", "15m", 80)]


def test_produce_tu_pending_fails_closed_outside_vst_or_on_mainnet(tmp_path, monkeypatch):
    latest_path = tmp_path / "latest.json"
    latest_path.write_text(json.dumps({"snapshots": {}}), encoding="utf-8")

    class NoMarketAccessClient:
        async def get_candles(self, *args, **kwargs):
            raise AssertionError("disabled TU feed must not request market candles")

    monkeypatch.setenv("TU_DEMO_ENABLED", "1")
    monkeypatch.setenv("ZEUS_VST", "0")
    monkeypatch.setenv("ZEUS_MAINNET", "0")
    import asyncio

    assert asyncio.run(
        produce_tu_pending(NoMarketAccessClient(), latest_path=latest_path)
    ) == []

    monkeypatch.setenv("ZEUS_VST", "1")
    monkeypatch.setenv("ZEUS_MAINNET", "1")
    assert asyncio.run(
        produce_tu_pending(NoMarketAccessClient(), latest_path=latest_path)
    ) == []
