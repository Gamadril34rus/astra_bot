"""Read-only Traders Union technical-vote page adapter.

The page renders its technical-analysis widget in JavaScript. A headless
browser selects the visible 30m/1h controls and reads the published MA and
technical-indicator tables. Capture timestamps are not provider candle times;
no orders or exchange calls are made here.
"""
from __future__ import annotations

import asyncio
import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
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

    markers = payload.get("timeframe_markers")
    if (
        not isinstance(markers, (list, tuple))
        or len(markers) != 1
        or markers[0] != expected_timeframe
    ):
        raise ValueError("TU widget timeframe marker does not match selection")

    ma = parse_vote_counts(
        {
            "buy": payload.get("ma_buy"),
            "neutral": payload.get("ma_neutral"),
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
    ma_refresh = str(payload.get("ma_refresh_time") or "").strip()
    indicator_refresh = str(payload.get("indicator_refresh_time") or "").strip()
    if not ma_refresh or not indicator_refresh:
        raise ValueError("TU aggregate refresh timestamps are incomplete")
    if ma_refresh.casefold() != indicator_refresh.casefold():
        raise ValueError("TU aggregate blocks have mismatched refresh timestamps")
    return TimeframeVotes(moving_averages=ma, indicators=indicators)


TECHNICAL_ROW_NAMES = {
    "ultimate oscillator": "UltimateOscillator",
    "ichimoku": "Ichimoku",
    "williams %r": "Williams%R",
    "cci": "CCI",
    "awesome oscillator": "AwesomeOscillator",
    "adx": "ADX",
    "hma": "HMA",
    "stochastic rsi": "StochRSI",
    "macd": "MACD",
    "bull bear power": "BullBearPower",
    "rsi": "RSI",
    "ppo": "PPO",
    "momentum": "Momentum",
}
VALID_ROW_STATUSES = {"Buy", "Sell", "Neutral", "Overbought", "Oversold"}


def _parse_panel_number(value: Any, *, field: str) -> float:
    try:
        number = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid_TU_numeric_value:{field}:{value!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"non_finite_TU_numeric_value:{field}:{value!r}")
    return number


def _parse_panel_status(value: Any, *, field: str) -> str:
    status = str(value or "").strip().title()
    if status not in VALID_ROW_STATUSES:
        raise ValueError(f"invalid_TU_row_status:{field}:{value!r}")
    return status


def _canonical_technical_name(label: str) -> str | None:
    base = re.sub(r"\s*\([^)]*\)\s*$", "", label).strip().lower()
    return TECHNICAL_ROW_NAMES.get(base)


def parse_dom_indicator_panel(
    payload: Mapping[str, Any],
    *,
    symbol: str,
    expected_timeframe: str,
    capture_time_utc: str | None = None,
    source_url: str | None = None,
) -> dict[str, Any]:
    """Normalize the detailed 12-MA + 13-indicator TU table from the live DOM."""
    votes = parse_dom_counts(payload, expected_timeframe=expected_timeframe)
    raw_ma_rows = payload.get("moving_averages")
    raw_indicator_rows = payload.get("technical_indicators")
    if not isinstance(raw_ma_rows, (list, tuple)) or len(raw_ma_rows) != 6:
        raise ValueError("TU moving-average table must contain six periods")
    if not isinstance(raw_indicator_rows, (list, tuple)) or len(raw_indicator_rows) != 13:
        raise ValueError("TU technical-indicator table must contain thirteen rows")

    moving_averages: list[dict[str, Any]] = []
    seen_ma: set[str] = set()
    for raw in raw_ma_rows:
        if not isinstance(raw, Mapping):
            raise ValueError("invalid_TU_MA_row")
        label = str(raw.get("name") or "").strip().upper()
        match = re.fullmatch(r"MA(5|10|20|50|100|200)", label)
        if not match:
            raise ValueError(f"unknown_TU_MA_label:{label!r}")
        period = int(match.group(1))
        for method, value_key, status_key, prefix in (
            ("Simple", "simple_value", "simple_status", "SMA"),
            ("Exponential", "exponential_value", "exponential_status", "EMA"),
        ):
            name = f"{prefix}{period}"
            if name in seen_ma:
                raise ValueError(f"duplicate_TU_MA_row:{name}")
            seen_ma.add(name)
            moving_averages.append({
                "name": name,
                "source_label": label,
                "method": method,
                "period": period,
                "value": _parse_panel_number(raw.get(value_key), field=name),
                "status": _parse_panel_status(raw.get(status_key), field=name),
            })
    if len(seen_ma) != 12:
        raise ValueError("TU moving-average table does not cover all twelve rows")

    technical_indicators: list[dict[str, Any]] = []
    seen_labels: set[str] = set()
    seen_canonical: set[str] = set()
    for raw in raw_indicator_rows:
        if not isinstance(raw, Mapping):
            raise ValueError("invalid_TU_technical_row")
        label = str(raw.get("name") or "").strip()
        if not label or label in seen_labels:
            raise ValueError(f"duplicate_or_empty_TU_technical_label:{label!r}")
        seen_labels.add(label)
        canonical = _canonical_technical_name(label)
        if canonical is not None:
            if canonical in seen_canonical:
                raise ValueError(f"duplicate_TU_technical_row:{canonical}")
            seen_canonical.add(canonical)
        technical_indicators.append({
            "name": canonical,
            "source_label": label,
            "value": _parse_panel_number(raw.get("value"), field=label),
            "status": _parse_panel_status(raw.get("status"), field=label),
        })

    if len(technical_indicators) != 13:
        raise ValueError("TU technical panel row count mismatch")
    unknown_labels = [
        row["source_label"] for row in technical_indicators if row["name"] is None
    ]
    if unknown_labels or seen_canonical != set(TECHNICAL_ROW_NAMES.values()):
        raise ValueError(f"unknown_or_missing_TU_technical_rows:{unknown_labels!r}")
    # Forecast text is ancillary page commentary, not part of the 25-row
    # indicator panel or the aggregate vote counts. Preserve it when present,
    # but do not discard otherwise complete indicator evidence when absent.
    forecast = str(payload.get("forecast") or "").strip() or None
    return {
        "source": "Traders Union public technical-analysis panel",
        "symbol": str(symbol).upper(),
        "timeframe": expected_timeframe,
        "source_url": source_url or page_url(symbol),
        "capture_time_utc": capture_time_utc or datetime.now(UTC).isoformat(timespec="milliseconds"),
        "provider_bar_close_time_utc": None,
        "alignment_verified": False,
        "active_label": TIMEFRAME_LABELS[expected_timeframe],
        "forecast": forecast,
        "forecast_available": forecast is not None,
        "moving_average_votes": votes.moving_averages.to_dict(),
        "technical_indicator_votes": votes.indicators.to_dict(),
        "provider_refresh_time": {
            "moving_averages": payload.get("ma_refresh_time"),
            "technical_indicators": payload.get("indicator_refresh_time"),
        },
        "moving_averages": moving_averages,
        "technical_indicators": technical_indicators,
        "status_calibrated": False,
        "entry_eligible": False,
    }


async def _select_timeframe(page: Any, timeframe: str) -> None:
    label = TIMEFRAME_LABELS[timeframe]
    controls = page.locator("#technical-analysis-detailed .timeframe-control > div")
    button = controls.filter(has_text=label)
    if await button.count() != 1:
        raise RuntimeError(f"TU timeframe control not unique: {label}")

    # If the requested interval is already active, its current table is the
    # page's initial state; no refresh should be expected from clicking it.
    active_label = await page.locator(
        "#technical-analysis-detailed .timeframe-control > div.active"
    ).last.inner_text()
    if active_label.strip().upper() == label:
        return

    # Capture the table contents before changing intervals. The active button
    # can switch before the asynchronous provider data has finished rendering,
    # so checking the button alone can silently pair 30m with stale 1h values.
    before_tables = await page.locator(
        "#technical-analysis-detailed table.ta-wg-table-2, "
        "#technical-analysis-detailed table.ta-wg-table"
    ).all_text_contents()
    if not before_tables:
        raise RuntimeError("TU indicator tables missing before timeframe switch")

    await button.click()
    await page.wait_for_function(
        """(label) => Array.from(document.querySelectorAll(
            '#technical-analysis-detailed .timeframe-control > div'
        )).some((el) => el.classList.contains('active')
            && el.lastElementChild?.textContent.trim().toUpperCase() === label)""",
        arg=label,
        timeout=8000,
    )
    await page.wait_for_function(
        """(before) => {
          const tables = Array.from(document.querySelectorAll(
            '#technical-analysis-detailed table.ta-wg-table-2, '
            + '#technical-analysis-detailed table.ta-wg-table'
          )).map((table) => table.innerText);
          return tables.length > 0 && JSON.stringify(tables) !== JSON.stringify(before);
        }""",
        arg=before_tables,
        timeout=8000,
    )
    # Let the DOM finish painting after the provider's table content changes.
    await page.wait_for_timeout(250)


async def _read_selected_timeframe(page: Any, timeframe: str) -> TimeframeVotes:
    await _select_timeframe(page, timeframe)
    payload = await page.evaluate(
        """() => {
          const root = document.querySelector('#technical-analysis-detailed');
          if (!root) throw new Error('technical-analysis-detailed missing');
          const active = root.querySelector('.timeframe-control > div.active');
          const activeTooltip = active?.querySelector('[data-tooltip]')?.getAttribute('data-tooltip') || '';
          const timeframe = activeTooltip.toLowerCase() === '30 min' ? '30m'
            : activeTooltip.toLowerCase() === '1 hour' ? '1h' : '';
          const readCounts = (title) => {
            const section = Array.from(root.querySelectorAll('.ta-wg-tables__item'))
              .find((item) => item.querySelector('.ta-wg-tables__item-title')
                ?.textContent.trim().toLowerCase() === title.toLowerCase());
            if (!section) throw new Error('missing TU table section: ' + title);
            const counts = {buy: null, neutral: null, sell: null};
            let refresh = null;
            for (const line of section.querySelectorAll('.ta-wg-tables__item-info > div')) {
              const spans = Array.from(line.querySelectorAll('span'));
              const key = (spans[0]?.textContent || '').trim().replace(/:$/, '').toLowerCase();
              if (key === 'buy' || key === 'neutral' || key === 'sell') {
                const raw = line.querySelector('b')?.textContent.trim() || '';
                if (!/^\\d+$/.test(raw)) throw new Error('invalid TU count: ' + key + '=' + raw);
                counts[key] = Number(raw);
              } else if (key === 'real-time data') {
                refresh = spans[1]?.textContent.trim() || null;
              }
            }
            if (Object.values(counts).some((value) => value === null)) {
              throw new Error('incomplete TU counts: ' + title);
            }
            return {counts, refresh};
          };
          const ma = readCounts('Moving Averages');
          const indicators = readCounts('Technical Indicators');
          return {
            active_label: active?.lastElementChild?.textContent.trim().toUpperCase() || '',
            timeframe_markers: timeframe ? [timeframe] : [],
            ma_buy: ma.counts.buy, ma_neutral: ma.counts.neutral, ma_sell: ma.counts.sell,
            indicator_buy: indicators.counts.buy,
            indicator_neutral: indicators.counts.neutral,
            indicator_sell: indicators.counts.sell,
            ma_refresh_time: ma.refresh,
            indicator_refresh_time: indicators.refresh
          };
        }"""
    )
    return parse_dom_counts(payload, expected_timeframe=timeframe)


async def _read_selected_indicator_panel(
    page: Any, symbol: str, timeframe: str
) -> dict[str, Any]:
    await _select_timeframe(page, timeframe)
    payload = await page.evaluate(
        """() => {
          const root = document.querySelector('#technical-analysis-detailed');
          if (!root) throw new Error('technical-analysis-detailed missing');
          const active = root.querySelector('.timeframe-control > div.active');
          const activeTooltip = active?.querySelector('[data-tooltip]')?.getAttribute('data-tooltip') || '';
          const timeframe = activeTooltip.toLowerCase() === '30 min' ? '30m'
            : activeTooltip.toLowerCase() === '1 hour' ? '1h' : '';
          const readCounts = (title) => {
            const section = Array.from(root.querySelectorAll('.ta-wg-tables__item'))
              .find((item) => item.querySelector('.ta-wg-tables__item-title')
                ?.textContent.trim().toLowerCase() === title.toLowerCase());
            if (!section) throw new Error('missing TU table section: ' + title);
            const counts = {buy: null, neutral: null, sell: null};
            let refresh = null;
            for (const line of section.querySelectorAll('.ta-wg-tables__item-info > div')) {
              const spans = Array.from(line.querySelectorAll('span'));
              const key = (spans[0]?.textContent || '').trim().replace(/:$/, '').toLowerCase();
              if (key === 'buy' || key === 'neutral' || key === 'sell') {
                const raw = line.querySelector('b')?.textContent.trim() || '';
                if (!/^\\d+$/.test(raw)) throw new Error('invalid TU count: ' + key + '=' + raw);
                counts[key] = Number(raw);
              } else if (key === 'real-time data') {
                refresh = spans[1]?.textContent.trim() || null;
              }
            }
            if (Object.values(counts).some((value) => value === null)) {
              throw new Error('incomplete TU counts: ' + title);
            }
            return {counts, refresh};
          };
          const ma = readCounts('Moving Averages');
          const indicators = readCounts('Technical Indicators');
          const maTable = root.querySelector('table.ta-wg-table-2');
          if (!maTable) throw new Error('TU moving-average table missing');
          const moving_averages = Array.from(maTable.querySelectorAll('tr'))
            .map((tr) => Array.from(tr.querySelectorAll('td')))
            .filter((cells) => cells.length === 5)
            .map((cells) => ({
              name: cells[0].textContent.trim(),
              simple_value: cells[1].querySelector('span')?.textContent.trim() || '',
              simple_status: cells[2].querySelector('b')?.textContent.trim() || '',
              exponential_value: cells[3].querySelector('span')?.textContent.trim() || '',
              exponential_status: cells[4].querySelector('b')?.textContent.trim() || ''
            }));
          const indicatorTable = Array.from(root.querySelectorAll('table.ta-wg-table'))
            .find((table) => !table.classList.contains('ta-wg-table-2'));
          if (!indicatorTable) throw new Error('TU technical-indicator table missing');
          const technical_indicators = Array.from(indicatorTable.querySelectorAll('tr'))
            .map((tr) => Array.from(tr.querySelectorAll('td')))
            .filter((cells) => cells.length === 3)
            .map((cells) => ({
              name: cells[0].textContent.trim(),
              value: cells[1].querySelector('span')?.textContent.trim() || '',
              status: cells[2].querySelector('b')?.textContent.trim() || ''
            }));
          return {
            active_label: active?.lastElementChild?.textContent.trim().toUpperCase() || '',
            timeframe_markers: timeframe ? [timeframe] : [],
            ma_buy: ma.counts.buy, ma_neutral: ma.counts.neutral, ma_sell: ma.counts.sell,
            indicator_buy: indicators.counts.buy,
            indicator_neutral: indicators.counts.neutral,
            indicator_sell: indicators.counts.sell,
            ma_refresh_time: ma.refresh,
            indicator_refresh_time: indicators.refresh,
            forecast: root.querySelector('.ta-wg__summary-body')?.textContent.trim() || '',
            moving_averages,
            technical_indicators
          };
        }"""
    )
    return parse_dom_indicator_panel(
        payload,
        symbol=symbol,
        expected_timeframe=timeframe,
        capture_time_utc=datetime.now(UTC).isoformat(timespec="milliseconds"),
        source_url=page_url(symbol),
    )


async def fetch_symbol_votes(page: Any, symbol: str) -> dict[str, TimeframeVotes]:
    """Fetch 30m and 1h aggregate votes for one supported TU symbol."""
    url = page_url(symbol)
    await page.goto(url, wait_until="domcontentloaded", timeout=20000)
    await page.locator("#technical-analysis-detailed").wait_for(
        state="visible", timeout=12000
    )
    await page.locator("#technical-analysis-detailed .timeframe-control > div").first.wait_for(
        state="visible", timeout=8000
    )
    snapshots: dict[str, TimeframeVotes] = {}
    for timeframe in TIMEFRAMES:
        snapshots[timeframe] = await _read_selected_timeframe(page, timeframe)
    return snapshots


async def fetch_symbol_indicator_panels(
    page: Any, symbol: str
) -> dict[str, dict[str, Any]]:
    """Fetch the full 12+13 TU technical panel for both 30m and 1h."""
    url = page_url(symbol)
    await page.goto(url, wait_until="domcontentloaded", timeout=20000)
    await page.locator("#technical-analysis-detailed").wait_for(
        state="visible", timeout=12000
    )
    await page.locator("#technical-analysis-detailed .timeframe-control > div").first.wait_for(
        state="visible", timeout=8000
    )
    return {
        timeframe: await _read_selected_indicator_panel(page, symbol, timeframe)
        for timeframe in TIMEFRAMES
    }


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


async def _poll_symbol_indicator_panels(
    context: Any, symbol: str
) -> tuple[str, dict[str, dict[str, Any]] | None, str | None]:
    normalized = str(symbol).upper()
    page = await context.new_page()
    page.set_default_timeout(10000)
    try:
        snapshot = await asyncio.wait_for(
            fetch_symbol_indicator_panels(page, normalized),
            timeout=55,
        )
        return normalized, snapshot, None
    except Exception as exc:
        diagnostic = ""
        try:
            title = await page.title()
            body = await page.locator("body").inner_text(timeout=2000)
            diagnostic = (
                f" | page_title={str(title)[:100]!r}"
                f" | page_url={str(page.url)[:180]!r}"
                f" | body={' '.join(str(body).split())[:350]!r}"
            )
        except Exception as diagnostic_exc:
            diagnostic = f" | page_diagnostic={type(diagnostic_exc).__name__}"
        return normalized, None, f"{type(exc).__name__}: {exc}{diagnostic}"[:900]
    finally:
        await page.close()


async def poll_tu_indicator_panels(
    symbols: tuple[str, ...] | list[str] | None = None,
) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, str]]:
    """Capture full public TU MA/technical tables for the supported five symbols.

    Capture timestamps are local fetch times, not provider candle-close times.
    The returned panels always declare alignment_verified=false and
    entry_eligible=false; this collector is evidence capture only.
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError(
            "TU panel capture requires the optional Playwright dependency"
        ) from exc

    requested = tuple(symbols or TU_SLUGS)
    unsupported = [symbol for symbol in requested if str(symbol).upper() not in TU_SLUGS]
    if unsupported:
        raise ValueError(f"unsupported TU symbols: {unsupported}")

    results: dict[str, dict[str, dict[str, Any]]] = {}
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
                *(_poll_symbol_indicator_panels(context, symbol) for symbol in requested)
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
