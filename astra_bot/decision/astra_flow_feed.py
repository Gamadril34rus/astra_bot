"""Astra Flow feed — new live entry logic (owner overhaul 15.12.2026).

Replaces the Zeus channel-boundary feed as the live VST entry engine.

Strategy «Astra Flow» — тренд-импульс с откатом (trend-momentum pullback):
  1. 4h regime gate: EMA21 vs EMA55 with >=0.10% separation + ADX(14)>=18
     (trending, not ranging). No trend -> no trade on that side.
  2. 1h pullback: within the last PULLBACK_LOOKBACK closed 1h bars before
     the trigger bar, price tagged the EMA21(1h) value zone
     (within PULLBACK_ATR_FRAC * ATR14(1h) of the EMA).
  3. 1h trigger bar (last CLOSED bar): closes back in trend direction
     beyond EMA21(1h) with body >= MIN_BODY_FRAC of the bar range and a
     close in the trend direction.
  4. Stop: pullback extreme (lowest low / highest high of the pullback
     window) buffered by STOP_ATR_FRAC * ATR14(1h); stop distance clamped
     to [MIN_STOP_PCT, MAX_STOP_PCT] of entry, else reject.
  5. TP: entry +/- TP_RR * risk (TP_RR=2.2 inside the exit-engine clamp
     [2.0; 2.3]R).
  6. Confidence: weighted composite of trend separation, ADX, pullback
     depth, trigger-candle body and relative volume; baseline 0.55,
     cap 0.92, floor gate MIN_CONF.

Feed contract is byte-compatible with the legacy arm pipeline:
rows {signal_id, symbol, side, entry, stop, tp, retest_ts, ts, strategy,
confidence, prior_r} consumed by candidate_from_signal_dict /
run_arm_entries. One candidate per symbol max, per 1h trigger bar
(signal_id anchored to the trigger bar open time).
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from astra_bot.decision.live_arm_wiring import PENDING_PATH

logger = logging.getLogger(__name__)

STRATEGY_NAME = "astra_flow"
TIMEFRAME_HTF = "4h"
TIMEFRAME_LTF = "1h"
HTF_LIMIT = 140
LTF_LIMIT = 220

# Universe v4 (owner overhaul 15.12): six liquid BingX perps.
# Majors + high-liquidity alts; HYPE retained (position care continuity).
FEED_SYMBOLS = (
    "BTC-USDT",
    "ETH-USDT",
    "SOL-USDT",
    "XRP-USDT",
    "DOGE-USDT",
    "HYPE-USDT",
)

# --- strategy constants -------------------------------------------------
EMA_FAST = 21
EMA_SLOW = 55
MIN_SEP_PCT = 0.001          # 0.10% minimum EMA separation for a trend
ADX_MIN = 18.0               # 4h trending regime gate
PULLBACK_LOOKBACK = 6        # 1h bars before the trigger bar
PULLBACK_ATR_FRAC = 0.35     # tag zone: EMA21(1h) +/- 0.35 * ATR14(1h)
MIN_BODY_FRAC = 0.50         # trigger bar body >= 50% of its range
STOP_ATR_FRAC = 0.30         # stop buffer beyond the pullback extreme
MIN_STOP_PCT = 0.010         # 1.0% (mirrors ZEUS_MIN_STOP_PCT default)
MAX_STOP_PCT = 0.050         # 5.0% — wider stops reject (ghost distance)
TP_RR = 2.2                  # take distance in R (exit clamp is [2.0; 2.3])
MIN_CONF = 0.58              # feed-level quality floor (arm gate is 0.55)
VOL_LOOKBACK = 20            # relative volume mean window (1h)

# confidence weights (sum = 1.0)
W_TREND, W_ADX, W_PULL, W_BODY, W_VOL = 0.25, 0.20, 0.25, 0.15, 0.15
CONF_BASE, CONF_SPAN, CONF_CAP = 0.55, 0.37, 0.92


# --- indicator helpers (floats; precision is ample for gates) -----------
def _closes(candles: list[Any]) -> list[float]:
    out: list[float] = []
    for c in candles:
        raw = getattr(c, "close", None)
        if raw is None and isinstance(c, dict):
            raw = c.get("close")
        try:
            out.append(float(raw))
        except (TypeError, ValueError):
            out.append(0.0)
    return out


def _ohlcv(candles: list[Any]) -> list[tuple[float, float, float, float, float, int]]:
    """[(open, high, low, close, volume, open_time)] in original order."""
    out: list[tuple[float, float, float, float, float, int]] = []
    for c in candles:
        def g(k: str) -> Any:
            raw = getattr(c, k, None)
            if raw is None and isinstance(c, dict):
                raw = c.get(k)
            return raw
        try:
            o = float(g("open")); h = float(g("high"))
            lo = float(g("low")); cl = float(g("close"))
            vol = float(g("volume") or 0.0)
            ot = int(g("open_time") or 0)
        except (TypeError, ValueError):
            continue
        out.append((o, h, lo, cl, vol, ot))
    return out


def ema(values: list[float], period: int) -> list[float] | None:
    if len(values) < period or period <= 0:
        return None
    k = 2.0 / (period + 1)
    seed = sum(values[:period]) / period
    out = [seed]
    for v in values[period:]:
        out.append(out[-1] + k * (v - out[-1]))
    return out


def atr14(rows: list[tuple[float, float, float, float, float, int]]) -> float | None:
    """Wilder ATR(14) over the final value; None when insufficient data."""
    n = len(rows)
    if n < 16:
        return None
    trs: list[float] = []
    for i in range(1, n):
        o, h, lo, cl, _v, _t = rows[i]
        pc = rows[i - 1][3]
        if h <= 0 or lo <= 0 or cl <= 0 or pc <= 0:
            continue
        tr = max(h - lo, abs(h - pc), abs(lo - pc))
        trs.append(tr)
    if len(trs) < 15:
        return None
    wilder = sum(trs[:14]) / 14.0
    for tr in trs[14:]:
        wilder = (wilder * 13.0 + tr) / 14.0
    return wilder


def adx14(rows: list[tuple[float, float, float, float, float, int]]) -> float | None:
    """Wilder ADX(14); None when insufficient data."""
    n = len(rows)
    if n < 30:
        return None
    plus_dm: list[float] = []
    minus_dm: list[float] = []
    trs: list[float] = []
    for i in range(1, n):
        _o, h, lo, _c, _v, _t = rows[i]
        ph = rows[i - 1][1]
        pl = rows[i - 1][2]
        pc = rows[i - 1][3]
        if h <= 0 or lo <= 0 or pc <= 0:
            continue
        up = h - ph
        down = pl - lo
        pdm = up if (up > down and up > 0) else 0.0
        mdm = down if (down > up and down > 0) else 0.0
        plus_dm.append(pdm)
        minus_dm.append(mdm)
        trs.append(max(h - lo, abs(h - pc), abs(lo - pc)))
    if len(trs) < 29:
        return None
    tr_s = sum(trs[:14])
    pdm_s = sum(plus_dm[:14])
    mdm_s = sum(minus_dm[:14])
    if tr_s <= 0:
        return None
    dxs: list[float] = []
    for i in range(14, len(trs)):
        tr_s = tr_s - tr_s / 14.0 + trs[i]
        pdm_s = pdm_s - pdm_s / 14.0 + plus_dm[i]
        mdm_s = mdm_s - mdm_s / 14.0 + minus_dm[i]
        if tr_s <= 0:
            continue
        dip = 100.0 * pdm_s / tr_s
        dim = 100.0 * mdm_s / tr_s
        denom = dip + dim
        dxs.append(100.0 * abs(dip - dim) / denom if denom > 0 else 0.0)
    if len(dxs) < 14:
        return None
    adx = sum(dxs[:14]) / 14.0
    for dx in dxs[14:]:
        adx = (adx * 13.0 + dx) / 14.0
    return adx


def _closed(candles: list[Any], tf_ms: int, now_ms: int | None = None) -> list[Any]:
    """Drop forming bars: keep candles whose bar interval already closed."""
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    out: list[Any] = []
    for c in candles:
        ot = 0
        raw_ot = getattr(c, "open_time", None)
        if raw_ot is None and isinstance(c, dict):
            raw_ot = c.get("open_time") or c.get("time") or c.get("timestamp")
        try:
            ot = int(raw_ot or 0)
        except (TypeError, ValueError):
            ot = 0
        if ot <= 0:
            continue
        if ot + tf_ms <= now:
            out.append(c)
    return out


# --- core scan ----------------------------------------------------------
def evaluate_flow(
    htf_closed: list[Any],
    ltf_closed: list[Any],
) -> dict[str, Any] | None:
    """Pure function: closed 4h + 1h candles -> candidate dict or None.

    Deterministic; no I/O. Exposed for tests.
    """
    if len(htf_closed) < EMA_SLOW + 20 or len(ltf_closed) < 40:
        return None
    h_rows = _ohlcv(htf_closed)
    l_rows = _ohlcv(ltf_closed)
    if len(h_rows) < EMA_SLOW + 20 or len(l_rows) < 40:
        return None

    h_closes = [r[3] for r in h_rows]
    ema_f = ema(h_closes, EMA_FAST)
    ema_s = ema(h_closes, EMA_SLOW)
    if not ema_f or not ema_s:
        return None
    ef, es = ema_f[-1], ema_s[-1]
    if ef <= 0 or es <= 0:
        return None
    sep = (ef - es) / es
    if sep >= MIN_SEP_PCT:
        bias = "long"
    elif sep <= -MIN_SEP_PCT:
        bias = "short"
    else:
        return None
    adx = adx14(h_rows)
    if adx is None or adx < ADX_MIN:
        return None

    # 1h setup
    l_closes = [r[3] for r in l_rows]
    ema_l = ema(l_closes, EMA_FAST)
    a_l = atr14(l_rows)
    if not ema_l or a_l is None or a_l <= 0:
        return None
    ema1 = ema_l[-1]
    if ema1 <= 0:
        return None

    trig = l_rows[-1]
    o, h, lo, cl, vol, ot = trig
    if o <= 0 or h <= 0 or lo <= 0 or cl <= 0:
        return None
    rng = h - lo
    if rng <= 0:
        return None
    body = abs(cl - o)
    body_frac = body / rng

    if bias == "long":
        # trigger closes above 1h EMA21, bullish body
        if cl <= ema1 or cl < o:
            return None
        if body_frac < MIN_BODY_FRAC:
            return None
        # pullback tag within the window before the trigger bar
        window = l_rows[-1 - PULLBACK_LOOKBACK : -1]
        if not window:
            return None
        zone_hi = ema1 + PULLBACK_ATR_FRAC * a_l
        zone_lo = ema1 - PULLBACK_ATR_FRAC * a_l
        tagged = any(w[2] <= zone_hi for w in window)
        if not tagged:
            return None
        pull_extreme = min(w[2] for w in window)
        stop = pull_extreme - STOP_ATR_FRAC * a_l
        if stop >= cl:
            return None
        stop = max(stop, cl * (1.0 - MAX_STOP_PCT))
    else:
        if cl >= ema1 or cl > o:
            return None
        if body_frac < MIN_BODY_FRAC:
            return None
        window = l_rows[-1 - PULLBACK_LOOKBACK : -1]
        if not window:
            return None
        zone_hi = ema1 + PULLBACK_ATR_FRAC * a_l
        zone_lo = ema1 - PULLBACK_ATR_FRAC * a_l
        tagged = any(w[1] >= zone_lo for w in window)
        if not tagged:
            return None
        pull_extreme = max(w[1] for w in window)
        stop = pull_extreme + STOP_ATR_FRAC * a_l
        if stop <= cl:
            return None
        stop = min(stop, cl * (1.0 + MAX_STOP_PCT))

    dist = abs(cl - stop)
    dist_pct = dist / cl
    if dist_pct < MIN_STOP_PCT:
        # too tight: widen to the floor instead of rejecting (keeps RR sane)
        stop = cl - MIN_STOP_PCT * cl if bias == "long" else cl + MIN_STOP_PCT * cl
        dist = abs(cl - stop)
        dist_pct = dist / cl
        if dist_pct < MIN_STOP_PCT * 0.999:
            return None
    if dist_pct > MAX_STOP_PCT * 1.001:
        return None

    # confidence composite
    sep_pct = abs(sep)
    trend_s = min(1.0, sep_pct / 0.015)
    adx_s = max(0.0, min(1.0, (adx - ADX_MIN) / 22.0))
    # pullback depth: distance from EMA to pullback extreme in ATR units;
    # ideal band 0.30..1.00 ATR
    depth_atr = abs(ema1 - pull_extreme) / a_l
    pull_s = max(0.0, 1.0 - abs(depth_atr - 0.65) / 0.65)
    body_s = max(0.0, min(1.0, (body_frac - MIN_BODY_FRAC) / 0.30))
    vol_mean = sum(r[4] for r in l_rows[-1 - VOL_LOOKBACK : -1]) / max(1, VOL_LOOKBACK)
    vol_s = 0.0
    if vol_mean > 0 and vol > 0:
        rv = vol / vol_mean
        vol_s = max(0.0, min(1.0, (rv - 0.8) / 0.7))
    score = (
        W_TREND * trend_s
        + W_ADX * adx_s
        + W_PULL * pull_s
        + W_BODY * body_s
        + W_VOL * vol_s
    )
    conf = round(min(CONF_CAP, CONF_BASE + CONF_SPAN * score), 4)
    if conf < MIN_CONF:
        return None

    tp = cl + TP_RR * dist if bias == "long" else cl - TP_RR * dist
    if tp <= 0:
        return None

    return {
        "side": bias,
        "entry": round(float(cl), 8),
        "stop": round(float(stop), 8),
        "tp": round(float(tp), 8),
        "confidence": conf,
        "prior_r": TP_RR,
        "trigger_open_ms": int(ot),
        "trigger_close_ms": int(ot) + 3_600_000,
        "diag": {
            "sep_pct": round(sep_pct * 100, 4),
            "adx14_4h": round(float(adx or 0.0), 2),
            "atr14_1h": round(float(a_l), 8),
            "body_frac": round(float(body_frac), 4),
            "depth_atr": round(float(depth_atr), 4),
            "vol_rel": round(float(vol / vol_mean), 3) if vol_mean > 0 else None,
            "stop_pct": round(float(dist_pct) * 100, 4),
        },
    }


def make_signal_id(symbol: str, side: str, bar_open_ms: int) -> str:
    return f"{STRATEGY_NAME}|{symbol}|{side.lower()}|{int(bar_open_ms)}"


async def scan_symbol(client: Any, symbol: str, *, now_ms: int | None = None) -> dict[str, Any] | None:
    """Fetch candles for one symbol and evaluate the Flow setup."""
    try:
        htf = await client.get_candles(symbol, TIMEFRAME_HTF, limit=HTF_LIMIT)
    except Exception as exc:
        logger.warning("flow feed: %s 4h candles failed: %s", symbol, type(exc).__name__)
        return None
    try:
        ltf = await client.get_candles(symbol, TIMEFRAME_LTF, limit=LTF_LIMIT)
    except Exception as exc:
        logger.warning("flow feed: %s 1h candles failed: %s", symbol, type(exc).__name__)
        return None
    if not htf or not ltf:
        return None
    h_closed = _closed(htf, 4 * 3_600_000, now_ms)
    l_closed = _closed(ltf, 3_600_000, now_ms)
    if len(h_closed) < EMA_SLOW + 20 or len(l_closed) < 40:
        logger.info("flow feed: %s insufficient closed bars h=%d l=%d", symbol, len(h_closed), len(l_closed))
        return None
    try:
        res = evaluate_flow(h_closed, l_closed)
    except Exception as exc:
        logger.warning("flow feed: %s evaluate failed: %s: %s", symbol, type(exc).__name__, exc)
        return None
    if res is None:
        return None
    side = res["side"]
    trigger_open = int(res["trigger_open_ms"])
    row = {
        "signal_id": make_signal_id(symbol, side, trigger_open),
        "symbol": symbol,
        "side": side,
        "entry": float(res["entry"]),
        "stop": float(res["stop"]),
        "tp": float(res["tp"]),
        "retest_ts": int(res["trigger_close_ms"] / 1000),
        "ts": time.time(),
        "strategy": STRATEGY_NAME,
        "confidence": float(res["confidence"]),
        "prior_r": float(res["prior_r"]),
        "flow_diag": res["diag"],
    }
    return row


def write_pending(rows: list[dict[str, Any]], path: Path = PENDING_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


async def produce_pending(
    client: Any,
    symbols: list[str] | tuple[str, ...] = FEED_SYMBOLS,
    *,
    path: Path = PENDING_PATH,
    seen_ids: set[str] | None = None,
    journal_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Same contract as the legacy channel feed: fresh candidate rows."""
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
            logger.info("flow feed: skip %s - plan awaits exit reconciliation", sym)
            scan_outcomes[sym] = "plan_unreconciled"
            continue
        row = await scan_symbol(client, sym)
        if row is None:
            scan_outcomes[sym] = "no_flow_setup"
            continue
        sid = row["signal_id"]
        if sid in seen:
            scan_outcomes[sym] = "duplicate_signal"
            continue
        if any(r["symbol"] == row["symbol"] for r in out):
            scan_outcomes[sym] = "duplicate_symbol"
            continue
        seen.add(sid)
        out.append(row)
        scan_outcomes[sym] = "candidate"
    write_pending(out, path)
    jpath = journal_path or Path("models/zeus_live_journal.jsonl")
    try:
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
                            "strategy": STRATEGY_NAME,
                            "ts": time.time(),
                        },
                        ensure_ascii=False,
                        default=str,
                    )
                    + "\n"
                )
    except Exception as exc:
        logger.warning("flow feed journal: %s", type(exc).__name__)
    logger.info(
        "flow feed scan: scanned=%d candidates=%d outcomes=%s",
        len(scan_outcomes), len(out), scan_outcomes,
    )
    try:
        from astra_bot.decision.live_arm_wiring import append_journal
        append_journal({
            "event": "flow_scan_summary",
            "scanned": len(scan_outcomes),
            "candidate_count": len(out),
            "outcomes": scan_outcomes,
            "ts": time.time(),
        })
    except Exception as exc:
        logger.warning("flow scan summary journal failed: %s", type(exc).__name__)
    logger.info("flow feed: wrote %d candidate(s) -> %s", len(out), path)
    return out
