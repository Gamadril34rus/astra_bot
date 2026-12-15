"""Read-only adapter for Traders Union's public technical-analysis informer API.

Uses the same public JSON endpoint as the TU technical-analysis page. No browser
automation, access-control bypass, or exchange order operations are performed.
TU does not expose a provider candle-close timestamp in this payload, so none is
fabricated here.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import aiohttp

from astra_bot.decision.tu_signal_consensus import TimeframeVotes, parse_vote_counts

TU_API_URL = (
    "https://quotes.tradersunion.com/api/v3/informer/technical-analysis/"
    "detailed/?symbol={slug}"
)
TU_API_SYMBOLS: dict[str, tuple[str, int]] = {
    "BTC-USDT": ("btc-usd", 149),
    "ETH-USDT": ("eth-usd", 150),
    "SOL-USDT": ("solana", 201),
    "HYPE-USDT": ("hype-usd", 472),
    "INJ-USDT": ("inj-usd", 283),
}
TU_API_TIMEFRAMES = {"30m": "m30", "1h": "h1"}
EXPECTED_INDICATORS = {
    "bbp", "hma", "ppo", "stoch_rsi", "ultimate_oscillator", "cci",
    "ichimoku", "macd", "awesome_oscillator", "adx", "momentum", "rsi",
    "williams_r",
}
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15, connect=5, sock_read=10)
HEADERS = {
    "Accept": "application/json",
    "User-Agent": "ASTRA-BOT-TU-public-data/1.0 (+read-only technical analysis)",
}


def api_url(symbol: str) -> str:
    normalized = str(symbol).upper()
    try:
        slug, _ = TU_API_SYMBOLS[normalized]
    except KeyError as exc:
        raise ValueError(f"unsupported TU API symbol: {normalized}") from exc
    return TU_API_URL.format(slug=slug)


def _counts(value: Any, *, expected_total: int, label: str):
    if not isinstance(value, Mapping):
        raise ValueError(f"missing {label} aggregate")
    counts = parse_vote_counts(value)
    if counts.total != expected_total:
        raise ValueError(f"{label} total must be {expected_total}, got {counts.total}")
    return counts


def parse_api_payload(symbol: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    normalized = str(symbol).upper()
    try:
        _, expected_ticker_id = TU_API_SYMBOLS[normalized]
    except KeyError as exc:
        raise ValueError(f"unsupported TU API symbol: {normalized}") from exc
    if not isinstance(payload, Mapping) or payload.get("status") != "success":
        raise ValueError("TU API status is not success")
    if payload.get("code") != 200:
        raise ValueError(f"TU API code is not 200: {payload.get('code')!r}")
    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise ValueError("TU API data object missing")
    if data.get("ticker_id") != expected_ticker_id:
        raise ValueError(
            f"TU ticker_id mismatch for {normalized}: expected "
            f"{expected_ticker_id}, got {data.get('ticker_id')!r}"
        )
    timeframes: dict[str, TimeframeVotes] = {}
    expected_inventory = EXPECTED_INDICATORS | {"moving_average"}
    for timeframe, api_key in TU_API_TIMEFRAMES.items():
        row = data.get(api_key)
        if not isinstance(row, Mapping):
            raise ValueError(f"TU timeframe missing: {timeframe}")
        ma = _counts(row.get("ma"), expected_total=12, label=f"{timeframe}.ma")
        ta = _counts(row.get("ta"), expected_total=13, label=f"{timeframe}.ta")
        indicators = row.get("indicators")
        if not isinstance(indicators, list):
            raise ValueError(f"TU indicators inventory missing: {timeframe}")
        if len(indicators) != len(expected_inventory):
            raise ValueError(
                f"TU indicator inventory size mismatch {timeframe}: "
                f"expected={len(expected_inventory)}, got={len(indicators)}"
            )
        actual = {
            str(item.get("type")) for item in indicators if isinstance(item, Mapping)
        }
        if actual != expected_inventory:
            missing = sorted(expected_inventory - actual)
            extra = sorted(actual - expected_inventory)
            raise ValueError(
                f"TU indicator inventory mismatch {timeframe}: "
                f"missing={missing}, extra={extra}"
            )
        timeframes[timeframe] = TimeframeVotes(moving_averages=ma, indicators=ta)
    return {
        "symbol": normalized,
        "ticker_id": expected_ticker_id,
        "timeframes": timeframes,
        "provider_bar_close_time_utc": None,
        "alignment_verified": False,
    }


async def _fetch_one(
    session: aiohttp.ClientSession, symbol: str,
) -> tuple[str, dict[str, Any] | None, str | None]:
    normalized = str(symbol).upper()
    try:
        async with session.get(api_url(normalized), headers=HEADERS) as response:
            if response.status != 200:
                body = (await response.text())[:240]
                raise RuntimeError(f"TU API HTTP {response.status}: {body}")
            payload = await response.json(content_type=None)
        parsed = parse_api_payload(normalized, payload)
        parsed["capture_time_utc"] = datetime.now(UTC).isoformat(timespec="seconds")
        return normalized, parsed, None
    except Exception as exc:
        return normalized, None, f"{type(exc).__name__}: {exc}"[:900]


async def poll_tu_api_universe(
    symbols: tuple[str, ...] | list[str] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    requested = tuple(str(s).upper() for s in (symbols or TU_API_SYMBOLS))
    unsupported = [s for s in requested if s not in TU_API_SYMBOLS]
    if unsupported:
        raise ValueError(f"unsupported TU API symbols: {unsupported}")
    connector = aiohttp.TCPConnector(limit=max(1, len(requested)), ttl_dns_cache=300)
    async with aiohttp.ClientSession(
        timeout=REQUEST_TIMEOUT, connector=connector
    ) as session:
        results = await asyncio.gather(
            *(_fetch_one(session, symbol) for symbol in requested)
        )
    snapshots: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}
    for symbol, snapshot, error in results:
        if snapshot is not None:
            snapshots[symbol] = snapshot
        elif error is not None:
            errors[symbol] = error
    return snapshots, errors
