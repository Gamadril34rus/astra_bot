"""Arm feed: ASTRA-Pulse detector -> models/zeus_arm_pending.jsonl.

Strategy = momentum_pulse (MTF momentum breakout, astra_flow v2 2026-12):
4h EMA21/55+ADX regime gate + 1h 12-bar breakout with RSI/volume confirm.
Retired from the live order path: zeus_channel_boundary + zeus_multi_top_breakdown
(their strategy modules stay in the repo for research/paper parity).

No orders - write pending only. ≤1 candidate per symbol per tick.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from astra_bot.decision.live_arm_wiring import PENDING_PATH
from astra_bot.strategies.momentum_pulse import (
    detect_pulse,
    pulse_signal_to_row,
    regime_4h,
)

logger = logging.getLogger(__name__)
ZONE_FILTER_JOURNAL_PATH = Path("models/zone_trade_filter.jsonl")
_ZONE_CACHE: dict[str, tuple[int, list[dict[str, float]]]] = {}
_ZONE_SHADOW_CACHE: dict[str, tuple[int, list[dict[str, float]]]] = {}
_ZONE_PROFILE_META: dict[str, dict[str, Any]] = {}

TIMEFRAME = "4h"
SIGNAL_TIMEFRAME = "1h"
CANDLE_LIMIT = 120
STRATEGY_NAME = "momentum_pulse"

# Universe v5 (owner word 18.12 "бот должен сканировать монеты и видеть
# прибыльные входы"): top-20 most-liquid crypto USDT-M perpetuals by 24h
# quote volume. v4 (eight majors) produced a 36h zero-signal drought on
# 17-18.12: majors sat in NEUTRAL chop while valid pulse setups existed
# only outside the feed (ENA/INIT/PEPE/LTC/NOT/NEAR). Same pulse quality
# gates (ADX20/RSI62-38), same risk ladder; breadth restores the ~2-4
# entries/day cadence the owner expects. Liquidity floor keeps BingX
# synthetics (NC*/XAUT) and sub-8M$/24h alts out of the live feed.
FEED_SYMBOLS = (
    "BTC-USDT",
    "ETH-USDT",
    "SOL-USDT",
    "BNB-USDT",
    "XRP-USDT",
    "DOGE-USDT",
    "LINK-USDT",
    "AVAX-USDT",
    "ZEC-USDT",
    "HYPE-USDT",
    "1000PEPE-USDT",
    "LTC-USDT",
    "ENA-USDT",
    "WLD-USDT",
    "NEAR-USDT",
    "TAO-USDT",
    "AAVE-USDT",
    "STRK-USDT",
    "SUI-USDT",
    "ADA-USDT",
)

# Retired channel config (paper_channel_config) now lives only in the
# zeus_channel_boundary module defaults + research history. The live feed
# no longer carries a channel strategy object; PULSE_* envs tune
# momentum_pulse thresholds (see astra_bot/strategies/momentum_pulse.py).


def feed_symbols() -> tuple[str, ...]:
    """Z AI 31.12: live scan universe = FEED_SYMBOLS + recent-listing extras
    from models/zeus_symbol_profiles.json, minus blocked symbols. Fail-safe to
    the static tuple when the profile store is unreadable."""
    try:
        from astra_bot.decision.symbol_profiles import is_blocked, universe_extras

        now = time.time()
        base = [s for s in FEED_SYMBOLS if not is_blocked(s, now=now)[0]]
        extras = [s for s in universe_extras(now=now) if s not in FEED_SYMBOLS]
        return tuple(base + extras)
    except Exception:
        return FEED_SYMBOLS


def make_signal_id(symbol: str, side: str, bar_ts: int, strategy: str = STRATEGY_NAME) -> str:
    return f"{strategy}|{symbol}|{side.lower()}|{int(bar_ts)}"


def _direction_str(sig: Any) -> str:
    d = getattr(sig, "direction", None)
    if d is None:
        return ""
    v = getattr(d, "value", None)
    if v is not None:
        return str(v).lower()
    s = str(d).lower()
    if "long" in s:
        return "long"
    if "short" in s:
        return "short"
    return s


def write_pending(rows: list[dict[str, Any]], path: Path = PENDING_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


async def fetch_candles(
    client: Any,
    symbol: str,
    *,
    timeframe: str = TIMEFRAME,
    limit: int = CANDLE_LIMIT,
) -> list:
    return await client.get_candles(symbol, timeframe, limit=limit)


def _candle_value(row: Any, key: str) -> float:
    aliases = {
        "open_time": ("open_time", "time", "timestamp", "ts"),
        "close": ("close", "close_price", "c"),
    }.get(key, (key,))
    for name in aliases:
        raw = row.get(name) if isinstance(row, dict) else getattr(row, name, None)
        if raw is not None:
            try:
                return float(raw)
            except (TypeError, ValueError):
                continue
    return 0.0


_ZONE_APPROACH_PATH = Path("models/zone_shadow_approach.json")

def _load_zone_approach_state(path: Path | None = None) -> dict[str, Any]:
    try:
        path = path or _ZONE_APPROACH_PATH
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}

def _save_zone_approach_state(state: dict[str, Any], path: Path | None = None) -> None:
    try:
        path = path or _ZONE_APPROACH_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, separators=(",", ":"))
    except Exception as exc:
        logger.warning("zone shadow approach state unavailable: %s", type(exc).__name__)

async def scan_zone_shadow(client: Any, symbols: list[str] | tuple[str, ...] = FEED_SYMBOLS) -> dict[str, dict[str, Any]]:
    """Observe zones and persist per-closed-4h-bar minimum approach distances."""
    try:
        from astra_bot.decision.zone_shadow import (
            build_volume_zones_with_fallback,
            is_enabled,
            zone_context,
        )
        if not is_enabled():
            for symbol in symbols:
                _ZONE_CACHE.pop(symbol, None)
                _ZONE_SHADOW_CACHE.pop(symbol, None)
                _ZONE_PROFILE_META.pop(symbol, None)
            return {}
    except Exception as exc:
        logger.warning("zone shadow unavailable: %s", type(exc).__name__)
        for symbol in symbols:
            _ZONE_CACHE.pop(symbol, None)
            _ZONE_SHADOW_CACHE.pop(symbol, None)
            _ZONE_PROFILE_META.pop(symbol, None)
        return {}
    from astra_bot.decision.live_arm_wiring import append_journal
    approach_state = _load_zone_approach_state()
    out: dict[str, dict[str, Any]] = {}
    for symbol in symbols:
        try:
            zone_candles = await fetch_candles(client, symbol, timeframe="4h", limit=600)
            if len(zone_candles) < 2:
                raise ValueError("not_enough_4h_candles")
            now_ms = int(time.time() * 1000)
            forming_bar_open_ts = now_ms // 14_400_000 * 14_400_000
            expected_closed_ts = forming_bar_open_ts - 14_400_000

            def _timestamp_ms(candle: Any) -> int:
                raw_ts = int(_candle_value(candle, "open_time") or 0)
                if raw_ts <= 0:
                    raise ValueError("4h_candle_missing_open_time")
                # BingX returns candle timestamps in milliseconds. Normalize
                # seconds too, for adapters that expose epoch seconds.
                return raw_ts * 1000 if raw_ts < 10_000_000_000 else raw_ts

            latest_ts = _timestamp_ms(zone_candles[-1])
            if latest_ts == forming_bar_open_ts:
                forming_candle_present = True
                closed = zone_candles[-2]
            elif latest_ts == expected_closed_ts:
                # The API is allowed to omit the currently forming candle.
                forming_candle_present = False
                closed = zone_candles[-1]
            else:
                raise ValueError("latest_4h_candle_stale_or_unexpected")

            closed_ts = _timestamp_ms(closed)
            if closed_ts != expected_closed_ts:
                raise ValueError("closed_4h_candle_stale_or_unexpected")
            closed_price = _candle_value(closed, "close")
            if closed_price <= 0:
                raise ValueError("closed_candle_missing_close")
            cached = _ZONE_CACHE.get(symbol)
            if cached is None or cached[0] != closed_ts:
                shadow_zones, shadow_meta = build_volume_zones_with_fallback(
                    list(zone_candles),
                    price=closed_price,
                    fallback_lookback=120,
                    forming_candle_present=forming_candle_present,
                )
                # Recent-window fallbacks are observational only until at least
                # 100 unique candidates have been measured. Keep the live filter
                # on its original full-window result (empty = fail-closed).
                if shadow_meta.get("source") == "recent_fallback":
                    filter_zones: list[dict[str, float]] = []
                    profile_meta = {
                        "source": "empty_full_window_shadow_only",
                        "lookback_bars": shadow_meta.get("full_lookback_bars"),
                        "shadow_source": "recent_fallback",
                        "shadow_lookback_bars": shadow_meta.get("lookback_bars"),
                        "shadow_only": True,
                    }
                else:
                    filter_zones = shadow_zones
                    profile_meta = {
                        "source": shadow_meta.get("source"),
                        "lookback_bars": shadow_meta.get("lookback_bars"),
                        "shadow_source": shadow_meta.get("source"),
                        "shadow_lookback_bars": shadow_meta.get("lookback_bars"),
                        "shadow_only": False,
                    }
                _ZONE_CACHE[symbol] = (closed_ts, filter_zones)
                _ZONE_SHADOW_CACHE[symbol] = (closed_ts, shadow_zones)
                _ZONE_PROFILE_META[symbol] = profile_meta
            else:
                filter_zones = cached[1]
                shadow_cached = _ZONE_SHADOW_CACHE.get(symbol)
                shadow_zones = (
                    shadow_cached[1]
                    if shadow_cached is not None and shadow_cached[0] == closed_ts
                    else filter_zones
                )
                profile_meta = _ZONE_PROFILE_META.get(
                    symbol, {"source": "cached", "lookback_bars": max(0, len(zone_candles) - 1)}
                )
            price_now = _candle_value(zone_candles[-1], "close") or closed_price
            context = zone_context(price_now, shadow_zones)
            context["profile_source"] = profile_meta.get("shadow_source") or profile_meta.get("source")
            context["profile_lookback_bars"] = profile_meta.get("shadow_lookback_bars") or profile_meta.get("lookback_bars")
            context["filter_profile_source"] = profile_meta.get("source")
            out[symbol] = context
            previous = approach_state.get(symbol)
            previous = previous if isinstance(previous, dict) else {}
            old_ts = previous.get("bar_ts")
            try:
                old_ts = int(old_ts) if old_ts is not None else None
            except (TypeError, ValueError, OverflowError):
                old_ts = None
            old_minima = previous.get("zones")
            old_minima = old_minima if isinstance(old_minima, dict) else {}
            if old_ts is not None and old_ts != closed_ts:
                summary_zones = []
                for center_key, minimum in old_minima.items():
                    try:
                        summary_zones.append({"center": float(center_key), "min_distance_pct": round(float(minimum), 4)})
                    except (TypeError, ValueError):
                        continue
                try:
                    append_journal({
                        "event": "zone_shadow_summary", "symbol": symbol, "bar_ts": old_ts,
                        "zones": summary_zones,
                        "profile_source": previous.get("profile_source"),
                        "profile_lookback_bars": previous.get("profile_lookback_bars"),
                        "ts": time.time(),
                    })
                except Exception as exc:
                    logger.warning("zone shadow summary journal failed %s: %s", symbol, type(exc).__name__)
                minima = {}
            elif old_ts is not None and old_ts == closed_ts:
                minima = dict(old_minima)
            else:
                minima = {}
            zone_rows = []
            if shadow_zones and price_now > 0:
                for zone in shadow_zones:
                    try:
                        center = float(zone["center"])
                        key = str(center)
                        distance = round(abs((center / price_now - 1.0) * 100.0), 4)
                        if key not in minima or distance < float(minima[key]):
                            minima[key] = distance
                        row = dict(zone)
                        row["min_distance_pct"] = round(float(minima[key]), 4)
                        zone_rows.append(row)
                    except (KeyError, TypeError, ValueError, ZeroDivisionError):
                        continue
            approach_state[symbol] = {
                "bar_ts": closed_ts, "zones": minima,
                "profile_source": profile_meta.get("shadow_source") or profile_meta.get("source"),
                "profile_lookback_bars": profile_meta.get("shadow_lookback_bars") or profile_meta.get("lookback_bars"),
                "filter_profile_source": profile_meta.get("source"),
            }
            _save_zone_approach_state(approach_state)
            try:
                append_journal({
                    "event": "zone_shadow", "symbol": symbol, "price": price_now,
                    "nearest_above": context.get("above"),
                    "nearest_below": context.get("below"),
                    "in_zone": context.get("in_zone"), "zones": zone_rows,
                    "profile_source": profile_meta.get("shadow_source") or profile_meta.get("source"),
                    "profile_lookback_bars": profile_meta.get("shadow_lookback_bars") or profile_meta.get("lookback_bars"),
                    "filter_profile_source": profile_meta.get("source"),
                    "bar_ts": closed_ts, "ts": time.time(),
                })
            except Exception as exc:
                logger.warning("zone shadow journal failed %s: %s", symbol, type(exc).__name__)
        except Exception as exc:
            # Never let a previous tick's profile authorize entries after this
            # symbol's current 4h refresh failed. The shared gate is fail-closed.
            _ZONE_CACHE.pop(symbol, None)
            _ZONE_SHADOW_CACHE.pop(symbol, None)
            _ZONE_PROFILE_META.pop(symbol, None)
            logger.warning("zone shadow failed %s: %s", symbol, type(exc).__name__)
            try:
                append_journal({"event": "zone_shadow_error", "symbol": symbol, "error": type(exc).__name__, "ts": time.time()})
            except Exception:
                pass
    return out


def _append_zone_trade_filter_event(event: dict[str, Any]) -> None:
    """Persist the compact, independently readable zone-gate audit stream."""
    path = ZONE_FILTER_JOURNAL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")


def _zone_trade_filter_decision(
    row: dict[str, Any], zones: list[dict[str, float]] | None,
) -> dict[str, Any]:
    """Veto a candidate only when a volume zone lies before its planned target."""
    import math

    side = str(row.get("side") or "").lower()
    try:
        entry = float(row["entry"])
        stop = float(row["stop"])
        target = float(row["tp"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"accepted": False, "state": "UNKNOWN", "reason": "invalid_candidate_prices"}
    if (
        side not in {"long", "short"}
        or not all(math.isfinite(v) and v > 0 for v in (entry, stop, target))
        or (side == "long" and not stop < entry < target)
        or (side == "short" and not target < entry < stop)
    ):
        return {"accepted": False, "state": "UNKNOWN", "reason": "invalid_candidate_geometry"}
    if zones is None:
        return {"accepted": False, "state": "UNKNOWN", "reason": "zones_unavailable"}

    valid: list[tuple[float, float]] = []
    for zone in zones:
        try:
            lower, upper = float(zone["lower"]), float(zone["upper"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return {"accepted": False, "state": "UNKNOWN", "reason": "invalid_zone_payload"}
        if not (math.isfinite(lower) and math.isfinite(upper) and 0 < lower <= upper):
            return {"accepted": False, "state": "UNKNOWN", "reason": "invalid_zone_payload"}
        valid.append((lower, upper))
    if not valid:
        return {"accepted": False, "state": "UNKNOWN", "reason": "empty_or_unusable_zone_profile"}

    # If entry is already inside a zone, its far edge is the first obstacle.
    if side == "long":
        edges = [
            lower if lower > entry else upper
            for lower, upper in valid
            if lower > entry or lower <= entry <= upper
        ]
        boundary = min(edges) if edges else None
        if boundary is None:
            return {"accepted": True, "state": "NO_OPPOSING_ZONE", "reason": "no_zone_ahead"}
        room_r = (boundary - entry) / abs(entry - stop)
        target_r = (target - entry) / abs(entry - stop)
        blocked = boundary <= target
    else:
        edges = [
            upper if upper < entry else lower
            for lower, upper in valid
            if upper < entry or lower <= entry <= upper
        ]
        boundary = max(edges) if edges else None
        if boundary is None:
            return {"accepted": True, "state": "NO_OPPOSING_ZONE", "reason": "no_zone_ahead"}
        room_r = (entry - boundary) / abs(entry - stop)
        target_r = (entry - target) / abs(entry - stop)
        blocked = boundary >= target

    return {
        "accepted": not blocked,
        "state": "ZONE_BEFORE_TARGET" if blocked else "TARGET_BEFORE_ZONE",
        "reason": "opposing_zone_intersects_reward_path" if blocked else "planned_target_precedes_zone",
        "boundary": boundary,
        "room_r": round(room_r, 6),
        "target_r": round(target_r, 6),
    }


def apply_zone_trade_filter(
    row: dict[str, Any], *, symbol: str, price: float,
) -> dict[str, Any] | None:
    """Apply the same current 4h zone profile to any entry source (pulse or TU)."""
    cached = _ZONE_CACHE.get(symbol)
    expected_bar_ts = int(cached[0]) if cached is not None else 0
    return _apply_zone_trade_filter(
        row, symbol=symbol, price=price, expected_bar_ts=expected_bar_ts,
    )


def _apply_zone_trade_filter(
    row: dict[str, Any], *, symbol: str, price: float, expected_bar_ts: int,
) -> dict[str, Any] | None:
    import os

    if str(os.environ.get("ZONE_TRADE_FILTER", "0")).strip().lower() not in {
        "1", "true", "yes", "on"
    }:
        return row
    cached = _ZONE_CACHE.get(symbol)
    if cached is None or int(cached[0]) != int(expected_bar_ts):
        decision = {
            "accepted": False, "state": "UNKNOWN",
            "reason": "zone_cache_missing_or_stale",
        }
    else:
        decision = _zone_trade_filter_decision(row, cached[1])
    event = {
        "event": "zone_trade_filter",
        "signal_id": row.get("signal_id"),
        "symbol": symbol,
        "side": row.get("side"),
        "strategy": row.get("strategy"),
        "accepted": decision["accepted"],
        "state": decision["state"],
        "reason": decision["reason"],
        "boundary": decision.get("boundary"),
        "room_r": decision.get("room_r"),
        "target_r": decision.get("target_r"),
        "entry": row.get("entry"),
        "stop": row.get("stop"),
        "target": row.get("tp"),
        "price": price,
        "zone_bar_ts": int(expected_bar_ts),
        "zone_profile_source": _ZONE_PROFILE_META.get(symbol, {}).get("source"),
        "zone_profile_lookback_bars": _ZONE_PROFILE_META.get(symbol, {}).get("lookback_bars"),
        "zone_shadow_source": _ZONE_PROFILE_META.get(symbol, {}).get("shadow_source"),
        "ts": time.time(),
    }
    shadow_cached = _ZONE_SHADOW_CACHE.get(symbol)
    profile_meta = _ZONE_PROFILE_META.get(symbol, {})
    if (
        profile_meta.get("shadow_only")
        and shadow_cached is not None
        and int(shadow_cached[0]) == int(expected_bar_ts)
    ):
        shadow_decision = _zone_trade_filter_decision(row, shadow_cached[1])
        try:
            from astra_bot.decision.live_arm_wiring import append_journal
            shadow_event = {
                "event": "zone_filter_shadow_counterfactual",
                "signal_id": row.get("signal_id"),
                "symbol": symbol,
                "side": row.get("side"),
                "actual_accepted": decision["accepted"],
                "actual_reason": decision["reason"],
                "shadow_accepted": shadow_decision["accepted"],
                "shadow_reason": shadow_decision["reason"],
                "shadow_source": profile_meta.get("shadow_source"),
                "shadow_lookback_bars": profile_meta.get("shadow_lookback_bars"),
                "zone_bar_ts": int(expected_bar_ts),
                "ts": time.time(),
            }
            append_journal(shadow_event)
            _append_zone_trade_filter_event(shadow_event)
        except Exception as exc:
            logger.warning("zone shadow counterfactual journal failed %s: %s", symbol, type(exc).__name__)
    try:
        from astra_bot.decision.live_arm_wiring import append_journal
        append_journal(event)
        _append_zone_trade_filter_event(event)
    except Exception as exc:
        logger.warning("zone trade filter journal failed %s: %s", symbol, type(exc).__name__)
        decision = {
            "accepted": False, "state": "UNKNOWN",
            "reason": "zone_filter_journal_failed",
        }
    row["zone_trade_filter"] = decision
    if not decision["accepted"]:
        logger.info(
            "arm feed: zone filter blocked %s %s state=%s reason=%s",
            symbol, row.get("side"), decision["state"], decision["reason"],
        )
        return None
    return row

async def scan_symbol(
    client: Any,
    symbol: str,
    strategy: Any | None = None,  # kept for call-compat; pulse detector is module-level
) -> dict[str, Any] | None:
    """ASTRA-Pulse scan: 4h regime gate + 1h breakout on CLOSED candles."""
    # 4h regime series (forming bar stripped below).
    try:
        candles_4h = await fetch_candles(client, symbol, timeframe="4h", limit=CANDLE_LIMIT)
    except Exception as exc:
        logger.warning("arm feed: %s 4h candles failed: %s", symbol, type(exc).__name__)
        return None
    if not candles_4h or len(candles_4h) < 60:
        return None
    try:
        candles_1h = await fetch_candles(client, symbol, timeframe=SIGNAL_TIMEFRAME, limit=CANDLE_LIMIT)
    except Exception as exc:
        logger.warning("arm feed: %s 1h candles failed: %s", symbol, type(exc).__name__)
        return None
    if not candles_1h or len(candles_1h) < 30:
        return None

    zone_ctx = None
    try:
        from astra_bot.decision.zone_shadow import is_enabled, zone_context
        cached = _ZONE_CACHE.get(symbol)
        price_now = _candle_value(candles_1h[-1], "close")
        if is_enabled() and cached is not None and price_now > 0:
            zone_ctx = zone_context(price_now, cached[1])
            zone_ctx["profile_source"] = _ZONE_PROFILE_META.get(symbol, {}).get("source")
            zone_ctx["profile_lookback_bars"] = _ZONE_PROFILE_META.get(symbol, {}).get("lookback_bars")
    except Exception as exc:
        logger.warning("zone shadow context failed %s: %s", symbol, type(exc).__name__)

    # Entry decisions use confirmed candles only. Forming candles (4h and 1h)
    # are retained solely as the current execution-price reference.
    live_price = _candle_value(candles_1h[-1], "close")
    closed_4h = list(candles_4h[:-1]) if len(candles_4h) > 1 else list(candles_4h)
    closed_1h = list(candles_1h[:-1]) if len(candles_1h) > 1 else list(candles_1h)
    if len(closed_4h) < 60 or len(closed_1h) < 30 or live_price <= 0:
        return None
    bar_ts = int(getattr(closed_1h[-1], "open_time", 0) or 0)
    if bar_ts <= 0:
        logger.warning("arm feed: %s closed 1h bar/live price missing - skip", symbol)
        return None

    try:
        sig = detect_pulse(symbol, closed_4h, closed_1h, live_price=live_price)
    except Exception as exc:
        logger.warning("arm feed: %s detect_pulse failed: %s", symbol, type(exc).__name__)
        sig = None
    if sig is None:
        logger.info(
            "arm feed pulse diagnostic: symbol=%s regime=%s no_signal",
            symbol, regime_4h(closed_4h),
        )
        return None
    try:
        row = pulse_signal_to_row(sig, symbol, bar_ts=bar_ts)
    except Exception as exc:
        logger.warning("arm feed: %s row map failed: %s", symbol, type(exc).__name__)
        return None
    # Z AI 02.01: CHANMAX projection — height of the 96-bar regression
    # channel (2 x H90 of residuals) in % of entry, on CLOSED 1h bars (same
    # math as the 2.6y backtest). Consumed by the wiring shadow gate.
    try:
        from astra_bot.decision.chanmax_shadow import channel_proj_pct

        _closes_1h = [_candle_value(c, "close") for c in closed_1h]
        _ref = float(row.get("entry") or 0)
        _proj = channel_proj_pct(_closes_1h, _ref) if _ref > 0 else None
        if _proj is not None:
            row["chan_proj"] = round(_proj, 6)
    except Exception as exc:
        logger.debug("arm feed: %s chanmax proj failed: %s", symbol, type(exc).__name__)
    if zone_ctx is not None:
        row["zone_shadow"] = zone_ctx
    cached_zone = _ZONE_CACHE.get(symbol)
    expected_zone_bar = int(cached_zone[0]) if cached_zone is not None else 0
    return _apply_zone_trade_filter(
        row, symbol=symbol, price=live_price,
        expected_bar_ts=expected_zone_bar,
    )


def _long_only_enabled() -> bool:
    """Owner 27.12: BEAR-side entries went 2/12 live (−7448 USDT incl. the
    only BEAR long). PULSE_LONG_ONLY=1 keeps the feed long-only until the
    short side earns its way back with the restored RSI 38 gate."""
    raw = (os.environ.get("PULSE_LONG_ONLY") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


async def produce_pending(
    client: Any,
    symbols: list[str] | tuple[str, ...] = FEED_SYMBOLS,
    *,
    path: Path = PENDING_PATH,
    seen_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    seen = set(seen_ids or ())
    out: list[dict[str, Any]] = []
    open_syms: set[str] = set()
    try:
        from astra_bot.decision.live_positions import DEFAULT_PATH, load_positions
        for _pl in (load_positions(DEFAULT_PATH) or {}).values():
            if isinstance(_pl, dict) and _pl.get("symbol"):
                open_syms.add(str(_pl["symbol"]))
    except Exception:
        pass
    scan_outcomes: dict[str, str] = {}
    for sym in symbols:
        if sym in open_syms:
            logger.info("arm feed: skip %s - local plan awaits exit reconciliation", sym)
            scan_outcomes[sym] = "plan_unreconciled"
            continue
        row = await scan_symbol(client, sym)
        if row is None:
            scan_outcomes[sym] = "no_candidate_or_zone_veto"
            continue
        if _long_only_enabled() and str(row.get("side") or "").lower() != "long":
            logger.info(
                "arm feed: skip %s %s - PULSE_LONG_ONLY active",
                sym, row.get("side"),
            )
            scan_outcomes[sym] = "long_only_skip"
            continue
        sid = row["signal_id"]
        if sid in seen:
            logger.info("arm feed: skip %s - signal_id already seen", sid)
            scan_outcomes[sym] = "duplicate_signal"
            continue
        if any(r["symbol"] == row["symbol"] for r in out):
            scan_outcomes[sym] = "duplicate_symbol"
            continue
        seen.add(sid)
        out.append(row)
        scan_outcomes[sym] = "candidate"
    write_pending(out, path)
    try:
        jpath = Path("models/zeus_live_journal.jsonl")
        jpath.parent.mkdir(parents=True, exist_ok=True)
        with jpath.open("a", encoding="utf-8") as jf:
            for row in out:
                jf.write(
                    json.dumps(
                        {
                            "event": "pending_signal",
                            "signal_id": row.get("signal_id"),
                            "symbol": row.get("symbol"),
                            "side": row.get("side"),
                            "ts": time.time(),
                        },
                        ensure_ascii=False,
                        default=str,
                    )
                    + "\n"
                )
    except Exception as exc:
        logger.warning("arm feed journal: %s", type(exc).__name__)
    logger.info(
        "arm feed scan: scanned=%d candidates=%d outcomes=%s",
        len(scan_outcomes), len(out), scan_outcomes,
    )
    try:
        from astra_bot.decision.live_arm_wiring import append_journal
        append_journal({
            "event": "arm_scan_summary",
            "scanned": len(scan_outcomes),
            "candidate_count": len(out),
            "outcomes": scan_outcomes,
            "ts": time.time(),
        })
    except Exception as exc:
        logger.warning("arm scan summary journal failed: %s", type(exc).__name__)
    logger.info("arm feed: wrote %d pulse candidate(s) -> %s", len(out), path)
    return out
