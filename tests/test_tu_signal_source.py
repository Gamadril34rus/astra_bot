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
)


def payload(**overrides):
    result = {
        "active_label": "30 MIN",
        "timeframe_markers": ["30m", "30m", "30m"],
        "ma_buy": "0",
        "ma_neutral": 0,
        "ma_sell": "12",
        "indicator_buy": "1",
        "indicator_neutral": "5",
        "indicator_sell": "19",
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
            timeframe_markers=["1h", "1h", "1h"],
            ma_buy=3,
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
