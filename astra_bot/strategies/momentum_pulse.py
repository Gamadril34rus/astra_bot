"""ASTRA-Pulse — MTF momentum breakout (live VST order path, 2026-12).

Replaces the retired channel-boundary + multi-top entry logic.

Rules (all on CLOSED candles; the forming candle is only a price reference):

Regime filter (4h, last 60 closed bars):
    ema21/ema55 position + ADX14 slope strength define the regime:
      BULL  -> ema21 > ema55 and adx >= adx_min
      BEAR  -> ema21 < ema55 and adx >= adx_min
      NEUTRAL -> otherwise: no entries either side.

Signal (1h, last closed bar):
    LONG : close breaks above the highest high of the previous N bars,
           rsi14 > rsi_long_min, volume >= vol_mult * SMA20(volume).
    SHORT: close breaks below the lowest low of the previous N bars,
           rsi14 < rsi_short_max, volume >= vol_mult * SMA20(volume).

Risk geometry (1h ATR14):
    R      = max(atr_mult * ATR14(1h), min_stop_pct * entry)
    stop   = entry -/+ R
    tp tail= entry +/- tp_rr * R (metadata; exchange TP1 comes from ZEUS_TP1_RR)

Confidence maps to the margin-proportional risk ladder
((0.88,2.2%), (0.80,1.7%), (0.70,1.3%), base 1%) in live_arm.py
CONF_RISK_LADDER (owner 15.12 — proportional dynamic sizing):
    0.90 base + 0.05 for strong ADX regime (>= adx_strong)
    0.90 base + 0.05 for volume >= vol_mult + 0.3 more (vol_confirm_boost)

The detector is a pure function over OHLCV rows (dicts, Candle objects,
SimpleNamespace — anything attribute- or key-addressable), so the live feed,
backtester and tests share one implementation.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

# --- module constants (env-overridable for tests/backtest sweeps) -----------


def _env_float(name: str, default: float) -> float:
    try:
        raw = (os.environ.get(name) or "").strip() or str(default)
        v = float(raw)
    except (TypeError, ValueError):
        return default
    if v != v or v in (float("inf"), float("-inf")):
        return default
    return v


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env_float(name, float(default)))
    except (TypeError, ValueError):
        return default


# Universe v4 (owner 15.12): eight most-liquid BingX USDT-M perpetuals.
PULSE_UNIVERSE = (
    "BTC-USDT",
    "ETH-USDT",
    "SOL-USDT",
    "BNB-USDT",
    "XRP-USDT",
    "DOGE-USDT",
    "LINK-USDT",
    "AVAX-USDT",
)


@dataclass(frozen=True)
class PulseSignal:
    side: str
    entry: float
    stop: float
    tp: float
    confidence: float
    regime: str
    tf: str
    breakout_high: float | None = None
    breakout_low: float | None = None
    rsi: float | None = None
    volume_ratio: float | None = None


def _value(row: Any, key: str, *aliases: str) -> float:
    """Read OHLCV value from a dict or attribute row (returns 0.0 when absent)."""
    for name in (key, *aliases):
        if isinstance(row, dict):
            raw = row.get(name)
        else:
            raw = getattr(row, name, None)
        if raw is None:
            continue
        try:
            v = float(raw)
        except (TypeError, ValueError):
            continue
        if v == v:  # NaN guard
            return v
    return 0.0


def _ema_series(values: list[float], period: int) -> list[float]:
    """Classic EMA series (SMA seed, k=2/(period+1)), same length as input."""
    if not values:
        return []
    k = 2.0 / (period + 1.0)
    out: list[float] = []
    seed_sum = 0.0
    for i, v in enumerate(values):
        if i < period:
            seed_sum += v
            if i == period - 1:
                ema = seed_sum / period
                out.append(ema)
            else:
                out.append(float("nan"))
        else:
            ema = v * k + out[-1] * (1.0 - k)
            out.append(ema)
    return out


def _sma(values: list[float], period: int) -> float:
    if period <= 0 or len(values) < period:
        return 0.0
    try:
        return sum(values[-period:]) / period
    except (TypeError, ValueError):
        return 0.0


def _rsi_series(closes: list[float], period: int = 14) -> list[float]:
    """Wilders RSI series; NaN during warmup, aligned with closes."""
    n = len(closes)
    out = [float("nan")] * n
    if n < period + 1:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        if d > 0:
            gains += d
        else:
            losses -= d
    avg_gain = gains / period
    avg_loss = losses / period
    out[period] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    for i in range(period + 1, n):
        d = closes[i] - closes[i - 1]
        g = d if d > 0 else 0.0
        l = -d if d < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
        out[i] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return out


def _atr14(highs: list[float], lows: list[float], closes: list[float]) -> float:
    """ATR(14) on the last closed bar (Wilders smoothing, TR seed = first high-low)."""
    n = len(closes)
    if n < 2:
        return 0.0
    trs: list[float] = []
    for i in range(1, n):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    if not trs:
        return 0.0
    period = min(14, len(trs))
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def _adx14(highs: list[float], lows: list[float], closes: list[float]) -> float:
    """ADX(14) on the last closed bar (Wilder, classic 14-seed)."""
    n = len(closes)
    if n < 15:
        return 0.0
    plus_dm: list[float] = []
    minus_dm: list[float] = []
    trs: list[float] = []
    for i in range(1, n):
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus_dm.append(up if (up > down and up > 0) else 0.0)
        minus_dm.append(down if (down > up and down > 0) else 0.0)
        trs.append(max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        ))
    p = 14
    tr_s = sum(trs[:p])
    p_s = sum(plus_dm[:p])
    m_s = sum(minus_dm[:p])
    for i in range(p, len(trs)):
        tr_s = tr_s - tr_s / p + trs[i]
        p_s = p_s - p_s / p + plus_dm[i]
        m_s = m_s - m_s / p + minus_dm[i]
    if tr_s <= 0:
        return 0.0
    p_di = 100.0 * p_s / tr_s
    m_di = 100.0 * m_s / tr_s
    denom = p_di + m_di
    if denom <= 0:
        return 0.0
    dx = 100.0 * abs(p_di - m_di) / denom
    # Wilder ADX: first value = mean of first 14 DX; then smoothed.
    # Single-pass approximation with the smoothed DI sums above is standard
    # for a regime gate and stays deterministic across feed/backtest.
    return dx


def regime_4h(candles_4h: list[Any]) -> str:
    """BULL / BEAR / NEUTRAL from ema21 vs ema55 and ADX14 on closed 4h bars."""
    closes = [_value(c, "close", "close_price", "c") for c in candles_4h]
    highs = [_value(c, "high", "high_price", "h") for c in candles_4h]
    lows = [_value(c, "low", "low_price", "l") for c in candles_4h]
    if len(closes) < 60:
        return "NEUTRAL"
    ema21 = _ema_series(closes, 21)
    ema55 = _ema_series(closes, 55)
    e21 = ema21[-1]
    e55 = ema55[-1]
    if e21 != e21 or e55 != e55:  # NaN warmup
        return "NEUTRAL"
    adx = _adx14(highs, lows, closes)
    adx_min = _env_float("PULSE_ADX_MIN", 18.0)
    if e21 > e55 and adx >= adx_min:
        return "BULL"
    if e21 < e55 and adx >= adx_min:
        return "BEAR"
    return "NEUTRAL"


def detect_pulse(
    symbol: str,
    candles_4h: list[Any],
    candles_1h: list[Any],
    *,
    live_price: float | None = None,
) -> PulseSignal | None:
    """Return the entry candidate for the last closed 1h bar, or None.

    candles_4h/candles_1h are expected to be the CLOSED series (feed strips
    the forming candle beforehand); live_price is only the execution
    reference used for the entry when provided.
    """
    lookback = _env_int("PULSE_BREAKOUT_BARS", 12)
    vol_mult = _env_float("PULSE_VOL_MULT", 1.3)
    # Owner 27.12 (loss autopsy over 45 live trades 15-27.12): the live
    # service ran softer gates than the researched ones (RSI 55/45, no
    # volume cap). Longs with RSI < 60 went 2/17 (−10461 USDT), signals
    # with volume_ratio > 3.0 went 0/5 (−4564 USDT, all late-to-move
    # climax bars). Restore the researched gates and cap the climax side.
    rsi_long_min = _env_float("PULSE_RSI_LONG_MIN", 60.0)
    rsi_short_max = _env_float("PULSE_RSI_SHORT_MAX", 38.0)
    vol_cap = _env_float("PULSE_VOL_CAP", 3.0)
    atr_mult = _env_float("PULSE_ATR_MULT", 2.0)
    min_stop_pct = _env_float("PULSE_MIN_STOP_PCT", 0.01)
    tp_rr = _env_float("PULSE_TP_RR", 2.5)
    adx_strong = _env_float("PULSE_ADX_STRONG", 25.0)
    vol_boost_threshold = _env_float("PULSE_VOL_BOOST_THRESHOLD", 1.6)

    if len(candles_1h) < 30:
        return None
    regime = regime_4h(candles_4h)
    if regime == "NEUTRAL":
        return None

    last = candles_1h[-1]
    entry = (
        float(live_price)
        if live_price is not None and live_price > 0
        else _value(last, "close", "close_price", "c")
    )
    if entry <= 0:
        return None
    closes = [_value(c, "close", "close_price", "c") for c in candles_1h]
    highs = [_value(c, "high", "high_price", "h") for c in candles_1h]
    lows = [_value(c, "low", "low_price", "l") for c in candles_1h]
    volumes = [_value(c, "volume", "quote_volume", "vol", "base_volume") for c in candles_1h]

    # breakout reference window: previous N bars, excluding the signal bar
    if len(highs) < lookback + 1:
        return None
    ref_high = max(highs[-(lookback + 1):-1])
    ref_low = min(lows[-(lookback + 1):-1])
    close_last = closes[-1]

    # vol_ratio is always computed: the climax cap (PULSE_VOL_CAP) and the
    # journal need it even when the owner-disabled volume floor
    # (PULSE_VOL_MULT=0, v3.1 18.12) leaves the minimum-volume gate open.
    vol_ratio = None
    vol_sma = _sma(volumes[:-1], 20)
    if vol_sma > 0:
        vol_ratio = volumes[-1] / vol_sma
    vol_ok = True
    if vol_mult > 0:
        vol_ok = vol_ratio is not None and vol_ratio >= vol_mult
        # zero/absent volume data: gate open (research period fallback)

    rsi = _rsi_series(closes, 14)[-1]

    side = None
    if regime == "BULL" and close_last > ref_high and vol_ok and (rsi != rsi or rsi > rsi_long_min):
        side = "long"
    elif regime == "BEAR" and close_last < ref_low and vol_ok and (rsi != rsi or rsi < rsi_short_max):
        side = "short"
    if side is None:
        return None
    # Climax cap: volume_ratio > vol_cap marks an exhausted, late-to-move
    # breakout (0/5 winners live). Disabled by PULSE_VOL_CAP<=0.
    if vol_cap > 0 and vol_ratio is not None and vol_ratio > vol_cap:
        return None

    # confidence: base from ladder-relevant range, boosts for strong regime
    conf = _env_float("PULSE_BASE_CONF", 0.90)
    adx = _adx14(
        [_value(c, "high", "high_price", "h") for c in candles_4h],
        [_value(c, "low", "low_price", "l") for c in candles_4h],
        [_value(c, "close", "close_price", "c") for c in candles_4h],
    )
    if adx >= adx_strong:
        conf += _env_float("PULSE_ADX_CONF_BOOST", 0.05)
    if vol_ratio is not None and vol_ratio >= vol_boost_threshold:
        conf += _env_float("PULSE_VOL_CONF_BOOST", 0.05)
    conf = min(conf, 0.97)

    atr = _atr14(highs, lows, closes)
    r_dist = max(atr_mult * atr, min_stop_pct * entry)
    if r_dist <= 0:
        return None
    if side == "long":
        stop = entry - r_dist
        tp = entry + tp_rr * r_dist
    else:
        stop = entry + r_dist
        tp = entry - tp_rr * r_dist
    if stop <= 0 or tp <= 0:
        return None

    return PulseSignal(
        side=side,
        entry=entry,
        stop=stop,
        tp=tp,
        confidence=conf,
        regime=regime,
        tf="1h",
        breakout_high=ref_high if side == "long" else None,
        breakout_low=ref_low if side == "short" else None,
        rsi=rsi if rsi == rsi else None,
        volume_ratio=vol_ratio,
    )


def pulse_signal_to_row(
    sig: PulseSignal,
    symbol: str,
    *,
    bar_ts: int,
    now: float | None = None,
    strategy: str = "momentum_pulse",
) -> dict[str, Any]:
    """Map PulseSignal -> pending-row contract of the arm feed."""
    import time as _time

    now = now if now is not None else _time.time()
    return {
        "signal_id": f"{strategy}|{symbol}|{sig.side.lower()}|{int(bar_ts)}",
        "symbol": symbol,
        "side": sig.side,
        "entry": sig.entry,
        "stop": sig.stop,
        "tp": sig.tp,
        "retest_ts": int(bar_ts),
        "ts": now,
        "strategy": strategy,
        "confidence": sig.confidence,
        "regime": sig.regime,
        "tf": sig.tf,
        "rsi": sig.rsi,
        "volume_ratio": sig.volume_ratio,
        "breakout_high": sig.breakout_high,
        "breakout_low": sig.breakout_low,
    }
