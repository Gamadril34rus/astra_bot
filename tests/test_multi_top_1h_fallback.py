"""multi-top: try 2–3 tops; 4h primary + 1h fallback (owner continuation dumps)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from astra_bot.decision.live_arm_feed import scan_symbol
from astra_bot.strategies.zeus_multi_top_breakdown import detect_multi_top_breakdown


def _series_two_flat_tops():
    """OHLC lists: two flat swing highs then first close under neckline."""
    h, l, c = [], [], []
    for _ in range(20):
        h.append(100.5)
        l.append(99.5)
        c.append(100.0)
    # top1 peak
    h += [101, 105.0, 103]
    l += [99.5, 100.5, 100]
    c += [100.5, 104, 101]
    # trough
    h += [101, 99, 99.5]
    l += [98, 96.5, 97]
    c += [98.5, 97, 98]
    # top2 near top1
    h += [101, 104.8, 103]
    l += [97.5, 100, 99.5]
    c += [100.5, 103.5, 100]
    # pre-break above neck
    h.append(100)
    l.append(96.8)
    c.append(97.5)
    # break
    h.append(97)
    l.append(94)
    c.append(94.5)
    return h, l, c


def _candles_from_hlc(h, l, c, step_ms=3_600_000):
    bars = []
    ts0 = 1_700_000_000_000
    for i, (hi, lo, cl) in enumerate(zip(h, l, c, strict=True)):
        bars.append(
            SimpleNamespace(
                open=cl,
                high=hi,
                low=lo,
                close=cl,
                open_time=ts0 + i * step_ms,
            )
        )
    return bars


def test_detect_prefers_2_when_3rd_not_flat():
    h, l, c = _series_two_flat_tops()
    sig = detect_multi_top_breakdown(h, l, c, min_tops=2, max_tops=3, radius=2)
    assert sig is not None
    assert sig.side == "short"
    assert sig.n_tops == 2


@pytest.mark.asyncio
async def test_scan_1h_fallback_when_4h_silent(monkeypatch):
    monkeypatch.setenv("ZEUS_MULTI_TOP_1H_FALLBACK", "1")
    h, l, c = _series_two_flat_tops()
    bars_1h = _candles_from_hlc(h, l, c, step_ms=3_600_000)
    # Last candle is still forming; the confirmed break is the previous bar.
    forming = SimpleNamespace(
        open=96.1, high=96.2, low=95.8, close=96.0,
        open_time=bars_1h[-1].open_time + 3_600_000,
    )
    bars_1h.append(forming)
    # flat 4h — no breakdown
    flat_4h = [
        SimpleNamespace(open=100, high=101, low=99, close=100, open_time=1_700_000_000_000 + i * 14_400_000)
        for i in range(40)
    ]

    async def fake_candles(client, symbol, *, timeframe="4h", limit=120):
        if timeframe == "4h":
            return flat_4h
        if timeframe == "1h":
            return bars_1h
        return []

    class Silent:
        async def evaluate(self, symbol, series, current_price=None):
            return None

    monkeypatch.setattr("astra_bot.decision.live_arm_feed.fetch_candles", fake_candles)
    monkeypatch.setattr("astra_bot.decision.live_arm_feed._channel_strategy", lambda: Silent())
    row = await scan_symbol(MagicMock(), "BTC-USDT", strategy=Silent())
    assert row is not None
    assert row["strategy"] == "zeus_multi_top_breakdown"
    assert row["side"] == "short"
    assert row.get("tf") == "1h"
    assert row.get("n_tops", 0) >= 2
    assert row["retest_ts"] == bars_1h[-2].open_time
    assert row["entry"] == pytest.approx(96.0)


@pytest.mark.asyncio
async def test_scan_prefers_4h_when_present(monkeypatch):
    h, l, c = _series_two_flat_tops()
    bars = _candles_from_hlc(h, l, c, step_ms=14_400_000)
    forming = SimpleNamespace(
        open=96.1, high=96.2, low=95.8, close=96.0,
        open_time=bars[-1].open_time + 14_400_000,
    )
    bars.append(forming)

    breakout_close_ms = bars[-2].open_time + 14_400_000
    first_1h_open = breakout_close_ms - 31 * 3_600_000
    bars_1h = [
        SimpleNamespace(
            open=98.0 - 1.8 * i / 31,
            high=98.5 - 1.8 * i / 31,
            low=97.5 - 1.8 * i / 31,
            close=98.0 - 1.8 * i / 31,
            open_time=first_1h_open + i * 3_600_000,
        )
        for i in range(32)
    ]
    bars_1h[-1] = SimpleNamespace(
        open=96.3, high=96.6, low=95.8, close=96.2,
        open_time=breakout_close_ms,
    )
    forming_1h = SimpleNamespace(
        open=96.2, high=96.4, low=95.9, close=96.1,
        open_time=breakout_close_ms + 3_600_000,
    )
    bars_1h.append(forming_1h)

    async def fake_candles(client, symbol, *, timeframe="4h", limit=120):
        return bars if timeframe == "4h" else bars_1h

    class Silent:
        async def evaluate(self, symbol, series, current_price=None):
            return None

    monkeypatch.setattr("astra_bot.decision.live_arm_feed.fetch_candles", fake_candles)
    monkeypatch.setattr("astra_bot.decision.live_arm_feed._channel_strategy", lambda: Silent())
    row = await scan_symbol(MagicMock(), "BTC-USDT", strategy=Silent())
    assert row is not None
    assert row.get("tf") == "4h"
    assert row.get("confirmation_tf") == "1h"
    assert row["confirmation_ts"] == breakout_close_ms
    assert row["retest_ts"] == bars[-2].open_time
    assert row["entry"] == pytest.approx(96.0)



@pytest.mark.asyncio
async def test_intrabar_break_without_closed_break_is_not_a_signal(monkeypatch):
    h, l, c = _series_two_flat_tops()
    # Keep the pre-break candle closed; the only break is in the forming bar.
    h, l, c = h[:-1], l[:-1], c[:-1]
    closed_bars = _candles_from_hlc(h, l, c, step_ms=3_600_000)
    forming_break = SimpleNamespace(
        open=97.0, high=97.0, low=94.0, close=94.5,
        open_time=closed_bars[-1].open_time + 3_600_000,
    )
    bars = [*closed_bars, forming_break]

    async def fake_candles(client, symbol, *, timeframe="4h", limit=120):
        return bars

    class Silent:
        async def evaluate(self, symbol, series, current_price=None):
            return None

    monkeypatch.setattr("astra_bot.decision.live_arm_feed.fetch_candles", fake_candles)
    monkeypatch.setattr("astra_bot.decision.live_arm_feed._channel_strategy", lambda: Silent())
    row = await scan_symbol(MagicMock(), "BTC-USDT", strategy=Silent())
    assert row is None



@pytest.mark.asyncio
async def test_channel_evaluate_receives_closed_bars_and_live_price(monkeypatch):
    bars = [
        SimpleNamespace(
            open=100.0, high=101.0, low=99.0, close=100.0,
            open_time=1_700_000_000_000 + i * 14_400_000,
        )
        for i in range(40)
    ]
    bars[-1].close = 100.25
    observed = []

    class Probe:
        async def evaluate(self, symbol, series, current_price=None):
            observed.append((len(series), current_price))
            return SimpleNamespace(
                symbol=symbol,
                direction=SimpleNamespace(value="short"),
                entry_price=100.25,
                stop_loss=101.0,
                take_profit=98.75,
                confidence=0.55,
            )

        def diagnose(self, series, current_price=None):
            return {"would_signal": False}

    async def fake_candles(client, symbol, *, timeframe="4h", limit=120):
        return bars

    monkeypatch.setattr("astra_bot.decision.live_arm_feed.fetch_candles", fake_candles)
    monkeypatch.setattr("astra_bot.decision.live_arm_feed._channel_strategy", lambda: Probe())
    row = await scan_symbol(MagicMock(), "BTC-USDT", strategy=Probe())
    assert row is not None
    assert row["strategy"] == "zeus_channel_boundary"
    assert row["retest_ts"] == bars[-2].open_time
    assert row["signal_id"] == (
        f"zeus_channel_boundary|BTC-USDT|short|{bars[-2].open_time}"
    )
    assert row["entry"] == pytest.approx(100.25)
    assert observed == [(39, 100.25)]



@pytest.mark.asyncio
async def test_confirmed_break_reclaimed_before_execution_is_rejected(monkeypatch):
    h, l, c = _series_two_flat_tops()
    closed_bars = _candles_from_hlc(h, l, c, step_ms=3_600_000)
    # Confirmed candle did close below the neckline, but live price reclaimed it.
    forming_reclaim = SimpleNamespace(
        open=96.8, high=97.0, low=96.5, close=96.8,
        open_time=closed_bars[-1].open_time + 3_600_000,
    )
    bars = [*closed_bars, forming_reclaim]

    async def fake_candles(client, symbol, *, timeframe="4h", limit=120):
        return bars

    class Silent:
        async def evaluate(self, symbol, series, current_price=None):
            return None

        def diagnose(self, series, current_price=None):
            return {"would_signal": False}

    monkeypatch.setattr("astra_bot.decision.live_arm_feed.fetch_candles", fake_candles)
    monkeypatch.setattr("astra_bot.decision.live_arm_feed._channel_strategy", lambda: Silent())
    row = await scan_symbol(MagicMock(), "BTC-USDT", strategy=Silent())
    assert row is None


@pytest.mark.asyncio
async def test_silent_scan_logs_channel_reject_and_fallback_reason(
    monkeypatch, caplog,
):
    import logging

    bars_4h = [
        SimpleNamespace(
            open=100.0, high=101.0, low=99.0, close=100.0,
            open_time=1_700_000_000_000 + i * 14_400_000,
        )
        for i in range(40)
    ]
    bars_1h = [
        SimpleNamespace(
            open=100.0, high=101.0, low=99.0, close=100.0,
            open_time=1_700_000_000_000 + i * 3_600_000,
        )
        for i in range(40)
    ]

    async def fake_candles(client, symbol, *, timeframe="4h", limit=120):
        return bars_4h if timeframe == "4h" else bars_1h

    class Silent:
        async def evaluate(self, symbol, series, current_price=None):
            return None

        def diagnose(self, series, current_price=None):
            return {
                "stage": "pattern",
                "reject_reason": "few_touches",
                "has_channel": False,
                "htf_bias": "down",
                "touch_hi": 1,
                "touch_lo": 2,
                "would_signal": False,
            }

    monkeypatch.setattr(
        "astra_bot.decision.live_arm_feed.fetch_candles", fake_candles
    )
    monkeypatch.setattr(
        "astra_bot.decision.live_arm_feed._channel_strategy", lambda: Silent()
    )
    monkeypatch.setattr(
        "astra_bot.decision.live_arm_feed.detect_breakdown_from_ohlc",
        lambda *args, **kwargs: None,
    )
    caplog.set_level(logging.INFO, logger="astra_bot.decision.live_arm_feed")

    row = await scan_symbol(MagicMock(), "BTC-USDT", strategy=Silent())

    assert row is None
    assert "arm feed channel diagnostic" in caplog.text
    assert "reject=few_touches" in caplog.text
    assert "arm feed fallback diagnostic" in caplog.text
    assert "multi_top_4h=none multi_top_1h=none" in caplog.text



@pytest.mark.asyncio
async def test_4h_setup_without_first_retest_does_not_fall_back_to_1h(monkeypatch):
    monkeypatch.setenv("ZEUS_MULTI_TOP_1H_FALLBACK", "1")
    h, l, close = _series_two_flat_tops()
    bars_4h = _candles_from_hlc(h, l, close, step_ms=14_400_000)
    forming_4h = SimpleNamespace(
        open=96.1, high=96.2, low=95.8, close=96.0,
        open_time=bars_4h[-1].open_time + 14_400_000,
    )
    bars_4h.append(forming_4h)
    breakout_close_ms = bars_4h[-2].open_time + 14_400_000

    bars_1h = _candles_from_hlc(h, l, close, step_ms=3_600_000)
    shift = breakout_close_ms - bars_1h[-1].open_time - 3_600_000
    for bar in bars_1h:
        bar.open_time += shift
    # The 1h structure itself has broken down, but the first post-4h-close
    # candle continues lower instead of retesting the neckline.
    continuation = SimpleNamespace(
        open=94.5, high=95.0, low=92.5, close=93.0,
        open_time=breakout_close_ms,
    )
    forming_1h = SimpleNamespace(
        open=93.0, high=93.4, low=92.7, close=93.1,
        open_time=breakout_close_ms + 3_600_000,
    )
    bars_1h.extend([continuation, forming_1h])

    async def fake_candles(client, symbol, *, timeframe="4h", limit=120):
        return bars_4h if timeframe == "4h" else bars_1h

    class Silent:
        async def evaluate(self, symbol, series, current_price=None):
            return None

        def diagnose(self, series, current_price=None):
            return {"would_signal": False}

    monkeypatch.setattr("astra_bot.decision.live_arm_feed.fetch_candles", fake_candles)
    monkeypatch.setattr("astra_bot.decision.live_arm_feed._channel_strategy", lambda: Silent())

    row = await scan_symbol(MagicMock(), "BTC-USDT", strategy=Silent())
    assert row is None
