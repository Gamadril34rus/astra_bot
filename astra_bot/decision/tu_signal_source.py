"""Read-only Traders Union technical-vote page adapter.

The page renders its technical-analysis widget in JavaScript. We use a
headless browser to click the visible 30m/1h controls and read the widget's
data-* count elements. No orders or exchange calls are made here.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from astra_bot.decision.tu_signal_consensus import (
    TIMEFRAMES,
    TimeframeVotes,
    parse_vote_counts,
)

TU_SLUGS: dict[str, str] = {
    "BTC-USDT": "btc-usd",
    "ETH-USDT": "ethusd",
    "SOL-USDT": "solana",
    "HYPE-USDT": "hype-usd",
    "INJ-USDT": "inj-usd",
}
TIMEFRAME_LABELS = {"30m": "30 MIN", "1h": "1 HOUR"}
TU_SIGNALS_URL = "https://tradersunion.com/currencies/forecast/{slug}/signals/"


def page_url(symbol: str) -> str:
    normalized = str(symbol).upper()
    try:
        slug = TU_SLUGS[normalized]
    except KeyError as exc:
        raise ValueError(f"unsupported TU symbol: {normalized}") from exc
    return TU_SIGNALS_URL.format(slug=slug)


def parse_dom_counts(
    payload: Mapping[str, Any],
    *,
    expected_timeframe: str,
) -> TimeframeVotes:
    """Parse one selected timeframe from normalized browser DOM values."""
    if expected_timeframe not in TIMEFRAMES:
        raise ValueError(f"unsupported timeframe: {expected_timeframe}")
    expected_label = TIMEFRAME_LABELS[expected_timeframe]
    if str(payload.get("active_label") or "").strip().upper() != expected_label:
        raise ValueError("TU timeframe control did not select the requested interval")

    markers = payload.get("timeframe_markers") or []
    if not isinstance(markers, (list, tuple)) or expected_timeframe not in markers:
        raise ValueError("TU widget timeframe marker does not match selection")

    ma = parse_vote_counts(
        {
            "buy": payload.get("ma_buy"),
            "neutral": payload.get("ma_neutral", 0),
            "sell": payload.get("ma_sell"),
        }
    )
    indicators = parse_vote_counts(
        {
            "buy": payload.get("indicator_buy"),
            "neutral": payload.get("indicator_neutral"),
            "sell": payload.get("indicator_sell"),
        }
    )
    return TimeframeVotes(moving_averages=ma, indicators=indicators)


async def _read_selected_timeframe(page: Any, timeframe: str) -> TimeframeVotes:
    label = TIMEFRAME_LABELS[timeframe]
    controls = page.locator("#technical-analysis-detailed .timeframe-control .tf-btn")
    button = controls.filter(has_text=label)
    if await button.count() != 1:
        raise RuntimeError(f"TU timeframe control not unique: {label}")
    await button.click()
    await page.wait_for_function(
        """(label) => Array.from(document.querySelectorAll(
            '#technical-analysis-detailed .timeframe-control .tf-btn'
        )).some((el) => el.classList.contains('active')
            && el.textContent.trim().toUpperCase() === label)""",
        arg=label,
        timeout=8000,
    )
    await page.wait_for_timeout(250)

    payload = await page.evaluate(
        """() => {
          const root = document.querySelector('#technical-analysis-detailed');
          if (!root) throw new Error('technical-analysis-detailed missing');
          const read = (selector, required = true) => {
            const nodes = root.querySelectorAll(selector);
            if (!nodes.length && !required) return 0;
            if (nodes.length !== 1) {
              throw new Error('expected one ' + selector + ', found ' + nodes.length);
            }
            const raw = nodes[0].textContent.trim();
            if (!/^\\d+$/.test(raw)) {
              throw new Error('non-integer ' + selector + ': ' + raw);
            }
            return Number(raw);
          };
          const active = document.querySelector(
            '#technical-analysis-detailed .timeframe-control .tf-btn.active'
          );
          return {
            active_label: active ? active.textContent.trim() : '',
            timeframe_markers: Array.from(
              root.querySelectorAll('b[data-timeframe]')
            ).map((node) => node.getAttribute('data-timeframe')),
            ma_buy: read('b[data-ma-buy-count]'),
            ma_neutral: read('b[data-ma-neutral-count]', false),
            ma_sell: read('b[data-ma-sell-count]'),
            indicator_buy: read('b[data-buy-count]'),
            indicator_neutral: read('b[data-neutral-count]'),
            indicator_sell: read('b[data-sell-count]')
          };
        }"""
    )
    return parse_dom_counts(payload, expected_timeframe=timeframe)


async def fetch_symbol_votes(page: Any, symbol: str) -> dict[str, TimeframeVotes]:
    """Fetch 30m and 1h votes for one supported TU symbol."""
    url = page_url(symbol)
    await page.goto(url, wait_until="domcontentloaded", timeout=20000)
    await page.locator("#technical-analysis-detailed").wait_for(
        state="visible", timeout=12000
    )
    await page.locator("#technical-analysis-detailed .timeframe-control .tf-btn").first.wait_for(
        state="visible", timeout=8000
    )
    snapshots: dict[str, TimeframeVotes] = {}
    for timeframe in TIMEFRAMES:
        snapshots[timeframe] = await _read_selected_timeframe(page, timeframe)
    return snapshots


async def _poll_symbol(context: Any, symbol: str) -> tuple[str, dict[str, TimeframeVotes] | None, str | None]:
    """Poll one symbol in its own page so symbols can load concurrently."""
    normalized = str(symbol).upper()
    page = await context.new_page()
    page.set_default_timeout(10000)
    try:
        snapshot = await asyncio.wait_for(
            fetch_symbol_votes(page, normalized),
            timeout=55,
        )
        return normalized, snapshot, None
    except Exception as exc:
        diagnostic = ""
        try:
            title = await page.title()
            body = await page.locator("body").inner_text(timeout=2000)
            compact_body = " ".join(str(body).split())[:350]
            diagnostic = (
                f" | page_title={str(title)[:100]!r}"
                f" | page_url={str(page.url)[:180]!r}"
                f" | body={compact_body!r}"
            )
        except Exception as diagnostic_exc:
            diagnostic = f" | page_diagnostic={type(diagnostic_exc).__name__}"
        return (
            normalized,
            None,
            f"{type(exc).__name__}: {exc}{diagnostic}"[:900],
        )
    finally:
        await page.close()


async def poll_tu_universe(
    symbols: tuple[str, ...] | list[str] | None = None,
) -> tuple[dict[str, dict[str, TimeframeVotes]], dict[str, str]]:
    """Poll supported symbols concurrently with per-symbol failure isolation.

    Parallel pages avoid spending the 90-second workflow budget serially
    waiting for five independently rendered TU pages. Nonessential heavy
    assets are blocked; scripts and styles remain available to render the
    technical-analysis widget.
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError(
            "TU polling requires the optional Playwright dependency"
        ) from exc

    requested = tuple(symbols or TU_SLUGS)
    unsupported = [s for s in requested if str(s).upper() not in TU_SLUGS]
    if unsupported:
        raise ValueError(f"unsupported TU symbols: {unsupported}")

    results: dict[str, dict[str, TimeframeVotes]] = {}
    errors: dict[str, str] = {}
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        context = await browser.new_context(locale="en-US", timezone_id="UTC")
        try:
            async def block_heavy_assets(route: Any) -> None:
                if route.request.resource_type in {"image", "font", "media"}:
                    await route.abort()
                else:
                    await route.continue_()

            await context.route("**/*", block_heavy_assets)
            polled = await asyncio.gather(
                *(_poll_symbol(context, symbol) for symbol in requested)
            )
            for symbol, snapshot, error in polled:
                if snapshot is not None:
                    results[symbol] = snapshot
                elif error is not None:
                    errors[symbol] = error
        finally:
            await context.close()
            await browser.close()
    return results, errors
