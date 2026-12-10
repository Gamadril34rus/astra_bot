import asyncio
import sys
import types

import pytest
from astra_bot.decision import tu_signal_source as source
from astra_bot.decision.tu_signal_consensus import VoteCounts
from astra_bot.decision.tu_signal_source import (
    TU_SLUGS,
    page_url,
    parse_dom_counts,
    parse_dom_indicator_panel,
)


def payload(**overrides):
    result = {
        "active_label": "30 MIN",
        "timeframe_markers": ["30m"],
        "ma_buy": "0",
        "ma_neutral": 0,
        "ma_sell": "12",
        "indicator_buy": "1",
        "indicator_neutral": "5",
        "indicator_sell": "19",
        "ma_refresh_time": "06:47",
        "indicator_refresh_time": "06:47",
    }
    result.update(overrides)
    return result


def test_tu_page_slugs_cover_five_live_feed_symbols():
    assert set(TU_SLUGS) == {
        "BTC-USDT", "ETH-USDT", "SOL-USDT", "HYPE-USDT", "INJ-USDT"
    }
    assert page_url("BTC-USDT").endswith("/btc-usd/signals/")
    assert page_url("ETH-USDT").endswith("/ethusd/signals/")
    assert page_url("SOL-USDT").endswith("/solana/signals/")
    assert page_url("HYPE-USDT").endswith("/hype-usd/signals/")
    assert page_url("INJ-USDT").endswith("/inj-usd/signals/")


def test_parse_dom_counts_preserves_ma_and_indicator_buckets():
    parsed = parse_dom_counts(payload(), expected_timeframe="30m")
    assert parsed.moving_averages == VoteCounts(buy=0, neutral=0, sell=12)
    assert parsed.indicators == VoteCounts(buy=1, neutral=5, sell=19)
    assert parsed.combined == VoteCounts(buy=1, neutral=5, sell=31)


def test_parse_dom_counts_accepts_one_hour():
    parsed = parse_dom_counts(
        payload(
            active_label="1 HOUR",
            timeframe_markers=["1h"],
            ma_buy=3,
            ma_neutral=0,
            ma_sell=9,
            indicator_buy=6,
            indicator_neutral=5,
            indicator_sell=14,
        ),
        expected_timeframe="1h",
    )
    assert parsed.combined == VoteCounts(buy=9, neutral=5, sell=23)


@pytest.mark.parametrize(
    ("raw", "timeframe"),
    [
        (payload(active_label="1 HOUR"), "30m"),
        (payload(timeframe_markers=["1h"]), "30m"),
        (payload(indicator_sell="bad"), "30m"),
        (payload(ma_buy=-1), "30m"),
    ],
)
def test_dom_parser_fails_closed_on_bad_or_mismatched_data(raw, timeframe):
    with pytest.raises(ValueError):
        parse_dom_counts(raw, expected_timeframe=timeframe)


@pytest.mark.parametrize(
    "markers",
    [
        ["30m", "30m"],
        ["30m", "1h"],
        ["1h", "30m"],
        [],
    ],
)
def test_dom_parser_rejects_ambiguous_timeframe_markers(markers):
    with pytest.raises(ValueError, match="timeframe marker"):
        parse_dom_counts(payload(timeframe_markers=markers), expected_timeframe="30m")


def test_dom_parser_rejects_missing_ma_neutral_bucket():
    raw = payload()
    raw.pop("ma_neutral")
    with pytest.raises(ValueError, match="invalid normalized vote-count payload"):
        parse_dom_counts(raw, expected_timeframe="30m")


@pytest.mark.parametrize(
    ("ma_refresh", "indicator_refresh"),
    [
        (None, "06:47"),
        ("06:47", None),
        ("", "06:47"),
        ("06:47", "06:48"),
        ("06:47", "06:47 UTC"),
    ],
)
def test_dom_parser_rejects_missing_or_mismatched_refresh_times(
    ma_refresh, indicator_refresh
):
    with pytest.raises(ValueError, match="refresh timestamps"):
        parse_dom_counts(
            payload(
                ma_refresh_time=ma_refresh,
                indicator_refresh_time=indicator_refresh,
            ),
            expected_timeframe="30m",
        )


def test_dom_parser_accepts_matching_refresh_times_with_whitespace():
    parsed = parse_dom_counts(
        payload(
            ma_refresh_time=" 06:47 ",
            indicator_refresh_time="06:47",
        ),
        expected_timeframe="30m",
    )
    assert parsed.moving_averages.sell == 12


def test_unknown_symbol_is_rejected():
    with pytest.raises(ValueError):
        page_url("DOGE-USDT")


@pytest.mark.asyncio
async def test_poll_tu_universe_runs_symbol_pages_concurrently(monkeypatch):
    active = 0
    max_active = 0

    async def fake_fetch(_page, symbol):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return {"30m": symbol, "1h": symbol}

    class Page:
        def set_default_timeout(self, _timeout):
            pass

        async def close(self):
            pass

    class Context:
        def __init__(self):
            self.route_handler = None

        async def new_page(self):
            return Page()

        async def route(self, _pattern, handler):
            self.route_handler = handler

        async def close(self):
            pass

    context = Context()

    class Browser:
        async def new_context(self, **_kwargs):
            return context

        async def close(self):
            pass

    browser = Browser()

    class Chromium:
        async def launch(self, **_kwargs):
            return browser

    class Playwright:
        chromium = Chromium()

    class Manager:
        async def __aenter__(self):
            return Playwright()

        async def __aexit__(self, *_args):
            return False

    package = types.ModuleType("playwright")
    package.__path__ = []
    api = types.ModuleType("playwright.async_api")
    api.async_playwright = lambda: Manager()
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.async_api", api)
    monkeypatch.setattr(source, "fetch_symbol_votes", fake_fetch)

    snapshots, errors = await source.poll_tu_universe()

    assert set(snapshots) == set(TU_SLUGS)
    assert errors == {}
    assert max_active == len(TU_SLUGS)
    assert context.route_handler is not None


@pytest.mark.asyncio
async def test_symbol_failure_includes_page_diagnostics(monkeypatch):
    class Body:
        async def inner_text(self, timeout=None):
            return "Access denied. Verify you are human."

    class Page:
        url = "https://tradersunion.com/currencies/forecast/btc-usd/signals/"

        def set_default_timeout(self, _timeout):
            pass

        async def title(self):
            return "Security check"

        def locator(self, _selector):
            return Body()

        async def close(self):
            pass

    class Context:
        async def new_page(self):
            return Page()

    async def fail_fetch(_page, _symbol):
        raise TimeoutError("widget root not visible")

    monkeypatch.setattr(source, "fetch_symbol_votes", fail_fetch)
    symbol, snapshot, error = await source._poll_symbol(Context(), "BTC-USDT")

    assert symbol == "BTC-USDT"
    assert snapshot is None
    assert "page_title='Security check'" in error
    assert "Access denied" in error


def _panel_payload():
    technical_names = [
        "Ultimate Oscillator(7,14,28)", "Ichimoku(52)", "Williams %R(14)",
        "CCI(20)", "Awesome Oscillator(5,34)", "ADX(14)", "HMA(5,9)",
        "Stochastic RSI(14)", "MACD(12,26)", "Bull Bear Power(13)",
        "RSI(14)", "PPO(12,26,9)", "Momentum(20)",
    ]
    return {
        "active_label": "1 HOUR",
        "timeframe_markers": ["1h"],
        "ma_buy": 8,
        "ma_neutral": 2,
        "ma_sell": 2,
        "indicator_buy": 6,
        "indicator_neutral": 5,
        "indicator_sell": 2,
        "forecast": "Buy",
        "ma_refresh_time": "06:47",
        "indicator_refresh_time": "06:47",
        "moving_averages": [
            {
                "name": f"MA{period}",
                "simple_value": str(100 + period / 100),
                "simple_status": "Buy",
                "exponential_value": str(100 + period / 200),
                "exponential_status": "Sell" if period == 200 else "Buy",
            }
            for period in (5, 10, 20, 50, 100, 200)
        ],
        "technical_indicators": [
            {
                "name": name,
                "value": "57.84",
                "status": "Neutral",
            }
            for name in technical_names
        ],
    }


def test_parse_dom_indicator_panel_normalizes_all_25_provider_rows():
    parsed = parse_dom_indicator_panel(
        _panel_payload(),
        symbol="BTC-USDT",
        expected_timeframe="1h",
        capture_time_utc="2026-12-08T06:47:00Z",
    )
    assert parsed["symbol"] == "BTC-USDT"
    assert parsed["timeframe"] == "1h"
    assert parsed["forecast"] == "Buy"
    assert parsed["provider_refresh_time"] == {
        "moving_averages": "06:47",
        "technical_indicators": "06:47",
    }
    assert len(parsed["moving_averages"]) == 12
    assert len(parsed["technical_indicators"]) == 13
    assert parsed["moving_averages"][0]["name"] == "SMA5"
    assert parsed["moving_averages"][-1]["name"] == "EMA200"
    assert parsed["moving_averages"][-1]["status"] == "Sell"
    assert parsed["technical_indicators"][0]["name"] == "UltimateOscillator"
    assert parsed["technical_indicators"][6]["name"] == "HMA"
    assert parsed["technical_indicators"][9]["name"] == "BullBearPower"
    assert parsed["provider_bar_close_time_utc"] is None
    assert parsed["alignment_verified"] is False
    assert parsed["status_calibrated"] is False
    assert parsed["entry_eligible"] is False


def test_parse_dom_indicator_panel_keeps_rows_when_forecast_is_absent():
    raw = _panel_payload()
    raw.pop("forecast")

    parsed = parse_dom_indicator_panel(
        raw,
        symbol="BTC-USDT",
        expected_timeframe="1h",
    )

    assert len(parsed["moving_averages"]) == 12
    assert len(parsed["technical_indicators"]) == 13
    assert parsed["forecast"] is None
    assert parsed["forecast_available"] is False
    assert parsed["status_calibrated"] is False
    assert parsed["entry_eligible"] is False


def test_parse_dom_indicator_panel_rejects_missing_or_invalid_rows():
    raw = _panel_payload()
    raw["technical_indicators"] = raw["technical_indicators"][:-1]
    with pytest.raises(ValueError, match="thirteen rows"):
        parse_dom_indicator_panel(
            raw,
            symbol="BTC-USDT",
            expected_timeframe="1h",
        )

    raw = _panel_payload()
    raw["technical_indicators"][0]["value"] = "NaN"
    with pytest.raises(ValueError, match="non_finite_TU_numeric_value"):
        parse_dom_indicator_panel(
            raw,
            symbol="BTC-USDT",
            expected_timeframe="1h",
        )


def test_parse_dom_indicator_panel_rejects_duplicate_ma_or_technical_names():
    raw = _panel_payload()
    raw["moving_averages"][1]["name"] = "MA5"
    with pytest.raises(ValueError, match="duplicate_TU_MA_row"):
        parse_dom_indicator_panel(
            raw,
            symbol="BTC-USDT",
            expected_timeframe="1h",
        )

    raw = _panel_payload()
    raw["technical_indicators"][1]["name"] = raw["technical_indicators"][0]["name"]
    with pytest.raises(ValueError, match="duplicate_or_empty_TU_technical_label"):
        parse_dom_indicator_panel(
            raw,
            symbol="BTC-USDT",
            expected_timeframe="1h",
        )


def test_parse_dom_indicator_panel_fails_closed_on_unknown_provider_row():
    raw = _panel_payload()
    raw["technical_indicators"][0]["name"] = "New TU Indicator(14)"
    with pytest.raises(ValueError, match="unknown_or_missing_TU_technical_rows"):
        parse_dom_indicator_panel(
            raw,
            symbol="BTC-USDT",
            expected_timeframe="1h",
        )
