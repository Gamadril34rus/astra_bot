"""TU status engine — reconstructs Traders Union row statuses from values.

Gate 1 component (TZ §3). Every rule below is either:
  * empirically confirmed against real TU snapshots (provenance string cites
    the observation base and agreement rate from the 2026-12-10 archive,
    278 snapshots / tu_real_compare), or
  * explicitly Unresolved — no rule is invented to fill the gap (TZ: "Не
    придумывать формулы, пороги, статусы и правила TU").

The engine never fabricates a direction: Unresolved rows stay Unresolved and
are excluded from vote aggregation rather than guessed (TZ §12 Gate 2:
"Неподтверждённые индикаторы не получают необоснованный вес").

Values arrive from tu_indicator_reconstruction.calculate_indicators; OHLC
series are required for the Ichimoku tenkan/kijun cross and the ADX DI
direction, because the reconstruction panel stores only the headline value
for those rows.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

MA_PERIODS = (5, 10, 20, 50, 100, 200)

#: Provenance of every reconstructed status rule. Agreement rates come from
#: the 2026-12-10 archive comparison (278 snapshots, fixed-anchor sensitivity
#: documented in docs/TU_TIME_SYNC.md); n is the observation count.
RULE_PROVENANCE = {
    "MA": "confirmed: price vs average, 94.6% agreement, n=3336 (12 rows x 278)",
    "RSI": "confirmed: midline-50 (not 30/70 zones), 94.6%, n=278",
    "UltimateOscillator": "confirmed: <=30 Oversold / >=70 Overbought / neutral middle, 87.4%, n=278",
    "MACD": "confirmed: sign of the MACD line, 86.7%, n=278",
    "PPO": "confirmed: sign of the PPO line, 87.1%, n=278",
    # 2026-12-12: оба правила понижены до UNRESOLVED — воспроизведение на полном
    # архиве 2026-12-10 (n=246) и свежей сессии 2026-12-12 (n=60) показало
    # нестабильность по ТФ и сессиям: Ichimoku 20–85% по ТФ (итого 63% и 50%),
    # ADX 34–100% (итого 73% и 78%). Прежние 84.2%/85.4% были артефактом
    # подвыборки 15m/1h (n=82).
    "Williams%R": "partial: -80/-20 extremes + neutral middle, 77.3%, n=278",
    "CCI": "partial: +/-100 + midline, 67.6%, n=278",
}
UNRESOLVED = ("StochRSI", "HMA", "AwesomeOscillator", "Momentum", "BullBearPower",
              "Ichimoku", "ADX")
UNRESOLVED_NOTE = {
    "StochRSI": "value formula unresolved (best candidate raw %K still 5.55 median abs error); thresholds untestable",
    "HMA": "value confirmed = HMA9, but status rule unresolved (price>HMA9 58.6%, HMA5>HMA9 55.0%)",
    "AwesomeOscillator": "value confirmed, status unresolved (TU 64% Neutral; sign 33%, bands 51%)",
    "Momentum": "value confirmed ratio*100, status unresolved (TU 70% Neutral; band around 100 58%)",
    "BullBearPower": "value formula unresolved; status unresolved (sign 53.7%)",
    "Ichimoku": "value confirmed = Kijun(26); status rule unresolved: tenkan/kijun cross "
                "unstable across TFs and sessions (archive 63%, fresh 50%; per-TF 20-85%)",
    "ADX": "status rule unresolved: ADX>=25+DI unstable across TFs and sessions "
           "(archive 73%, fresh 78%; per-TF 34-100%)",
}

VERIFIED = "verified"
PARTIAL = "partial"
STATUS_UNRESOLVED = "Unresolved"


@dataclass
class TUStatusPanel:
    """Statuses for the 25 TU rows + reconstruction provenance."""

    moving_averages: dict[str, dict[str, str]]
    technical_indicators: dict[str, dict[str, str]]
    votes: dict[str, Any] = field(default_factory=dict)
    aggregation_source: str = "ASTRA_TU_RECONSTRUCTION"

    def to_dict(self) -> dict[str, Any]:
        return {
            "moving_averages": self.moving_averages,
            "technical_indicators": self.technical_indicators,
            "votes": self.votes,
            "aggregation_source": self.aggregation_source,
        }


def _finite(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out:  # NaN
        return None
    return out


def _midline(value: float, mid: float) -> str:
    if value == mid:
        return "Neutral"
    return "Buy" if value > mid else "Sell"


def _extremes(value: float, lo: float, hi: float, neutral_middle: bool) -> str:
    if value <= lo:
        return "Oversold"
    if value >= hi:
        return "Overbought"
    return "Neutral" if neutral_middle else _midline(value, (lo + hi) / 2)


def _sign(value: float) -> str:
    if value > 0:
        return "Buy"
    if value < 0:
        return "Sell"
    return "Neutral"


def _tenkan_kijun(frame: pd.DataFrame) -> tuple[float | None, float | None]:
    high, low = frame["high"], frame["low"]
    tenkan = _finite((high.tail(9).max() + low.tail(9).min()) / 2)
    kijun = _finite((high.tail(26).max() + low.tail(26).min()) / 2)
    return tenkan, kijun


def _di_direction(frame: pd.DataFrame, period: int = 14) -> str | None:
    """+DI vs -DI direction with Wilder smoothing (same as the reconstruction)."""
    up = frame["high"].diff()
    down = -frame["low"].diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    prev_close = frame["close"].shift()
    tr = pd.concat([
        frame["high"] - frame["low"],
        (frame["high"] - prev_close).abs(),
        (frame["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / period, adjust=False).mean()
    if len(plus_dm.dropna()) < period + 1 or _finite(atr.iloc[-1]) in (None, 0.0):
        return None
    pdi = 100 * plus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr
    mdi = 100 * minus_dm.ewm(alpha=1 / period, adjust=False).mean()
    plus, minus = _finite(pdi.iloc[-1]), _finite(mdi.iloc[-1])
    if plus is None or minus is None:
        return None
    if plus == minus:
        return "Neutral"
    return "Buy" if plus > minus else "Sell"


def build_status_panel(
    results_by_name: dict[str, Any],
    *,
    frame: pd.DataFrame,
    price: float | None = None,
) -> TUStatusPanel:
    """Classify the 25 TU rows from reconstruction values.

    ``results_by_name`` maps the reconstruction row names (SMA5..EMA200, PPO,
    UltimateOscillator, StochRSI, MACD, CCI, Ichimoku, RSI, Williams%R, ADX,
    AwesomeOscillator, Momentum, HMA5, HMA9, BullPower, BearPower) to their
    IndicatorResult objects (or any object with ``.value``); ``frame`` is the
    closed-candle OHLC frame used for tenkan/kijun and DI; ``price`` defaults
    to the last close.
    """
    if frame.empty:
        raise ValueError("empty_candles")
    last_close = _finite(frame["close"].iloc[-1])
    if price is None:
        price = last_close
    if price is None:
        raise ValueError("missing_price")

    def value(name: str) -> float | None:
        item = results_by_name.get(name)
        if item is None:
            return None
        return _finite(getattr(item, "value", None))

    ma_rows: dict[str, dict[str, str]] = {}
    for prefix in ("SMA", "EMA"):
        for period in MA_PERIODS:
            name = f"{prefix}{period}"
            ma_value = value(name)
            if ma_value is None:
                ma_rows[name] = {"status": STATUS_UNRESOLVED,
                                 "provenance": "insufficient history for the average",
                                 "confidence": "none"}
                continue
            if price == ma_value:
                status = "Neutral"
            else:
                status = "Buy" if price > ma_value else "Sell"
            ma_rows[name] = {"status": status, "provenance": RULE_PROVENANCE["MA"],
                             "confidence": VERIFIED}

    ta_rows: dict[str, dict[str, str]] = {}

    def put(name: str, status: str, confidence: str) -> None:
        ta_rows[name] = {"status": status,
                         "provenance": RULE_PROVENANCE.get(name, ""),
                         "confidence": confidence}

    for name in UNRESOLVED:
        ta_rows[name] = {"status": STATUS_UNRESOLVED,
                         "provenance": UNRESOLVED_NOTE[name],
                         "confidence": STATUS_UNRESOLVED}

    rsi = value("RSI")
    if rsi is None:
        put("RSI", STATUS_UNRESOLVED, STATUS_UNRESOLVED)
    else:
        put("RSI", _midline(rsi, 50.0), VERIFIED)

    uo = value("UltimateOscillator")
    if uo is None:
        put("UltimateOscillator", STATUS_UNRESOLVED, STATUS_UNRESOLVED)
    else:
        put("UltimateOscillator", _extremes(uo, 30.0, 70.0, True), VERIFIED)

    macd = value("MACD")
    put("MACD", _sign(macd) if macd is not None else STATUS_UNRESOLVED,
        VERIFIED if macd is not None else STATUS_UNRESOLVED)

    ppo = value("PPO")
    put("PPO", _sign(ppo) if ppo is not None else STATUS_UNRESOLVED,
        VERIFIED if ppo is not None else STATUS_UNRESOLVED)

    wr = value("Williams%R")
    if wr is None:
        put("Williams%R", STATUS_UNRESOLVED, STATUS_UNRESOLVED)
    else:
        put("Williams%R", _extremes(wr, -80.0, -20.0, True), PARTIAL)

    cci = value("CCI")
    if cci is None:
        put("CCI", STATUS_UNRESOLVED, STATUS_UNRESOLVED)
    else:
        status = ("Oversold" if cci <= -100 else
                  "Overbought" if cci >= 100 else _midline(cci, 0.0))
        put("CCI", status, PARTIAL)

    tenkan, kijun = _tenkan_kijun(frame)
    put("Ichimoku", STATUS_UNRESOLVED, STATUS_UNRESOLVED)
    _ = (tenkan, kijun)  # значение Kijun подтверждено; правило статуса не установлено

    adx = value("ADX")
    put("ADX", STATUS_UNRESOLVED, STATUS_UNRESOLVED)
    _ = adx  # правило статуса не установлено (нестабильно по ТФ и сессиям)

    # TU vocabulary parity: Buy/Oversold count as buy-side votes,
    # Sell/Overbought as sell-side (observed on the TU aggregate blocks).
    def vote_counts(rows: dict[str, dict[str, str]]) -> dict[str, int]:
        buy = sum(1 for r in rows.values() if r["status"] in ("Buy", "Oversold"))
        sell = sum(1 for r in rows.values() if r["status"] in ("Sell", "Overbought"))
        neutral = sum(1 for r in rows.values() if r["status"] == "Neutral")
        unresolved = sum(1 for r in rows.values() if r["status"] == STATUS_UNRESOLVED)
        return {"buy": buy, "sell": sell, "neutral": neutral,
                "unresolved": unresolved, "total": len(rows)}

    votes = {
        "moving_averages": vote_counts(ma_rows),
        "technical_indicators": vote_counts(ta_rows),
    }
    ma_v, ta_v = votes["moving_averages"], votes["technical_indicators"]
    votes["combined"] = {
        "buy": ma_v["buy"] + ta_v["buy"], "sell": ma_v["sell"] + ta_v["sell"],
        "neutral": ma_v["neutral"] + ta_v["neutral"],
        "unresolved": ma_v["unresolved"] + ta_v["unresolved"],
        "total": ma_v["total"] + ta_v["total"],
    }
    return TUStatusPanel(ma_rows, ta_rows, votes)
