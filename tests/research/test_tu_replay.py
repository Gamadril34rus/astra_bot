from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from astra_bot.research.tu_replay import (
    REPLAY_SYMBOLS,
    REPLAY_TIMEFRAMES,
    TIMEFRAME_MS,
    build_replay_history,
    fetch_bingx_klines,
    kline_rows_to_candles,
    replay_manifest,
)


def make_kline_rows(
    count: int = 60, *, step_ms: int, start_ms: int = 1_767_225_600_000
) -> list[dict[str, Any]]:
    rows = []
    price = 100.0
    for index in range(count):
        price *= 1.001
        rows.append({
            "time": start_ms + index * step_ms,
            "open": f"{price * 0.999:.4f}",
            "high": f"{price * 1.002:.4f}",
            "low": f"{price * 0.998:.4f}",
            "close": f"{price:.4f}",
            "volume": f"{10.0 + index:.2f}",
        })
    return rows


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]):
        self._payload = payload
        self.status = 200

    async def text(self) -> str:
        return str(self._payload)

    async def json(self, content_type: Any = None) -> dict[str, Any]:
        return self._payload


class _FakeGet:
    def __init__(self, payload: dict[str, Any]):
        self._payload = payload

    async def __aenter__(self) -> _FakeResponse:
        return _FakeResponse(self._payload)

    async def __aexit__(self, *args: Any) -> None:
        return None


class _FakeSession:
    """Serves one kline page, then reports an empty page on the next call."""

    def __init__(self, rows: list[dict[str, Any]]):
        self._rows = rows
        self.calls: list[dict[str, Any]] = []

    def get(self, _url: Any, *, params: dict[str, Any]) -> _FakeGet:
        self.calls.append(dict(params))
        if "endTime" not in params:
            return _FakeGet({"code": 0, "msg": "", "data": self._rows})
        return _FakeGet({"code": 0, "msg": "", "data": []})


def test_replay_inventory_matches_tu_scope() -> None:
    assert REPLAY_SYMBOLS == ("BTC-USDT", "ETH-USDT", "SOL-USDT", "HYPE-USDT", "INJ-USDT")
    assert REPLAY_TIMEFRAMES == ("5m", "15m", "30m", "1h", "4h", "1d", "1w")
    assert set(REPLAY_TIMEFRAMES) == set(TIMEFRAME_MS)


def test_kline_rows_to_candles_closes_and_deduplicates() -> None:
    rows = make_kline_rows(30, step_ms=TIMEFRAME_MS["15m"])
    duplicated = [*rows, rows[-1]]
    candles = kline_rows_to_candles(duplicated, timeframe="15m")
    assert len(candles) == 30
    assert candles[0]["timestamp"] + TIMEFRAME_MS["15m"] == candles[1]["timestamp"]
    assert candles[-1]["close_time"] == candles[-1]["timestamp"] + TIMEFRAME_MS["15m"]
    assert candles[0]["volume"] == 10.0


def test_kline_rows_to_candles_rejects_gaps() -> None:
    rows = make_kline_rows(30, step_ms=TIMEFRAME_MS["1h"])
    rows[10]["time"] += TIMEFRAME_MS["1h"]
    with pytest.raises(ValueError, match="kline_gap_detected"):
        kline_rows_to_candles(rows, timeframe="1h")


def test_kline_rows_to_candles_closed_only_drops_forming_bar() -> None:
    step_ms = TIMEFRAME_MS["5m"]
    now_ms = int(time.time() * 1000)
    forming_open = now_ms // step_ms * step_ms
    # Six bars: the last one opens exactly at the current forming bucket.
    rows = make_kline_rows(6, step_ms=step_ms, start_ms=forming_open - 5 * step_ms)
    assert rows[-1]["time"] == forming_open
    candles = kline_rows_to_candles(rows, timeframe="5m", closed_only=True)
    assert len(candles) == 5
    assert candles[-1]["timestamp"] == forming_open - step_ms


def test_fetch_bingx_klines_paginates_backwards_and_stops_on_empty() -> None:
    rows = make_kline_rows(120, step_ms=TIMEFRAME_MS["1h"])
    session = _FakeSession(rows)
    # Ask for more bars than the single fake page holds: the second page comes
    # back empty, so the fetcher must stop and return the 120 available bars.
    fetched = asyncio.run(
        fetch_bingx_klines(session, symbol="BTC-USDT", interval="1h", bars=150)
    )
    assert len(fetched) == 120
    assert fetched == sorted(fetched, key=lambda row: row["time"])
    assert len(session.calls) == 2
    assert session.calls[0].get("endTime") is None
    assert session.calls[1]["endTime"] == rows[0]["time"] - 1


def test_fetch_bingx_klines_rejects_bad_api_payload() -> None:
    class _ErrorSession:
        def get(self, _url: Any, *, params: dict[str, Any]) -> _FakeGet:
            return _FakeGet({"code": 100410, "msg": "cooldown", "data": None})

    with pytest.raises(RuntimeError, match="bingx_klines_api_error"):
        asyncio.run(
            fetch_bingx_klines(_ErrorSession(), symbol="BTC-USDT", interval="1h", bars=10)
        )


def test_build_replay_history_matches_per_bar_columns() -> None:
    rows = make_kline_rows(80, step_ms=TIMEFRAME_MS["30m"])
    candles = kline_rows_to_candles(rows, timeframe="30m")
    history = build_replay_history(candles)
    assert len(history) == 80
    assert sum(column.startswith("value__") for column in history.columns) == 27
    assert sum(column.startswith("status__") for column in history.columns) == 27
    assert sum(column.startswith("tu_status__") for column in history.columns) == 13


def test_replay_manifest_never_claims_tu_backtest() -> None:
    rows = make_kline_rows(40, step_ms=TIMEFRAME_MS["1h"])
    candles = kline_rows_to_candles(rows, timeframe="1h")
    history = build_replay_history(candles)
    manifest = replay_manifest(symbol="BTC-USDT", timeframe="1h", history=history)
    assert manifest["is_tu_backtest"] is False
    assert manifest["status_calibrated"] is False
    assert manifest["entry_eligible"] is False
    assert manifest["label"] == "bingx_indicator_replay_not_a_tu_backtest"
    assert manifest["bar_count"] == 40


def test_replay_history_is_causal_last_row_stable_when_future_grows() -> None:
    rows = make_kline_rows(60, step_ms=TIMEFRAME_MS["1h"])
    base = build_replay_history(kline_rows_to_candles(rows, timeframe="1h"))
    extra = [*rows, {
        "time": rows[-1]["time"] + TIMEFRAME_MS["1h"],
        "open": "101.0", "high": "102.0", "low": "100.0",
        "close": "101.5", "volume": "1.0",
    }]
    grown = build_replay_history(kline_rows_to_candles(extra, timeframe="1h"))
    assert len(grown) == len(base) + 1
    assert base["value__RSI"].iloc[-1] == pytest.approx(
        grown["value__RSI"].iloc[-2], rel=1e-12
    )
