"""TU strategy backtester on the BingX candle archive (TZ §7).

Event-loop backtest of the reconstructed TU strategy family on the local
data/bingx_usdm archive:

* per (symbol, timeframe) the indicator history is computed ONCE per bar
  (astra_bot/research/tu_indicator_history) and the verified status rules
  are evaluated vectorised, so a decision point is a table lookup — no
  look-ahead: the decision at bar t uses only candles closed at or before
  the close of t;
* entries fill at the OPEN of the next 30m candle after the decision bar;
* stops/targets are checked intra-candle with the conservative rule
  (stop first when both levels are inside one candle);
* fees default to conservative taker/taker (0.05% per side) with a maker
  entry variant (0.02%); slippage in basis points is configurable;
* position sizing runs through TURiskEngine (1% risk from the SL distance,
  aggregate and same-direction caps, 10% drawdown HALT);
* metrics follow TZ §7.3.

Funding is NOT included in v1: the archive holds OHLCV only and funding
history was not fetched; results are labelled accordingly (TZ §7.3: funding
from real data or not at all).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from astra_bot.research.tu_candle_data import TF_MS, load_archive, to_reconstruction_candles
from astra_bot.research.tu_indicator_history import calculate_indicator_history
from astra_bot.research.tu_risk_engine import RiskPosition, TURiskEngine
from astra_bot.research.tu_strategy_engine import TUStrategyConfig, TUMultiTimeframeEngine

SYMBOLS = ("BTC-USDT", "ETH-USDT", "SOL-USDT", "HYPE-USDT", "INJ-USDT")
DECISION_TF = "30m"

#: TA-строки с подтверждёнными правилами (участвуют в голосовании)
VOTING_TA_ROWS = ("RSI", "UltimateOscillator", "MACD", "PPO", "Ichimoku",
                  "ADX", "Williams%R", "CCI")
MA_ROW_NAMES = tuple(f"{prefix}{period}"
                     for period in (5, 10, 20, 50, 100, 200)
                     for prefix in ("SMA", "EMA"))


@dataclass
class BacktestConfig:
    scenario: str = "A"
    threshold: float = 0.62
    initial_equity: float = 10_000.0
    risk_pct: float = 0.01
    fee_taker: float = 0.0005
    fee_maker: float = 0.0002
    maker_entry: bool = False
    slippage_bps: float = 2.0
    stop_atr_mult: float = 1.5
    target_r: float = 1.5
    max_hold_hours: float = 9.0
    atr_period: int = 14
    warmup_bars: int = 250
    btc_filter: bool = False


@dataclass
class BacktestTrade:
    symbol: str
    direction: str
    entry_time: str
    exit_time: str
    entry: float
    exit: float
    stop: float
    take: float
    qty: float
    gross_pnl: float
    fees: float
    net_pnl: float
    r_multiple: float
    hold_hours: float
    exit_reason: str
    signal_id: str

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _statuses_vectorised(frame: pd.DataFrame, history: pd.DataFrame) -> dict[str, np.ndarray]:
    """Verified status rules for every bar (research pipeline, see tu_status_engine)."""
    price = frame["close"].to_numpy(dtype=float)
    out: dict[str, np.ndarray] = {}

    def col(name: str) -> np.ndarray:
        values = pd.to_numeric(history.get(f"value__{name}"), errors="coerce")
        return values.to_numpy(dtype=float) if values is not None else np.full(len(frame), np.nan)

    def sign_status(values: np.ndarray) -> np.ndarray:
        return np.where(np.isnan(values), "Unresolved",
                        np.where(values > 0, "Buy", np.where(values < 0, "Sell", "Neutral")))

    def midline(values: np.ndarray, mid: float) -> np.ndarray:
        return np.where(np.isnan(values), "Unresolved",
                        np.where(values > mid, "Buy", np.where(values < mid, "Sell", "Neutral")))

    def extremes(values: np.ndarray, lo: float, hi: float) -> np.ndarray:
        return np.where(np.isnan(values), "Unresolved",
                        np.where(values <= lo, "Oversold",
                                 np.where(values >= hi, "Overbought", "Neutral")))

    out["RSI"] = midline(col("RSI"), 50.0)
    out["UltimateOscillator"] = extremes(col("UltimateOscillator"), 30.0, 70.0)
    out["MACD"] = sign_status(col("MACD"))
    out["PPO"] = sign_status(col("PPO"))
    out["Williams%R"] = extremes(col("Williams%R"), -80.0, -20.0)

    cci = col("CCI")
    out["CCI"] = np.where(np.isnan(cci), "Unresolved",
                          np.where(cci <= -100, "Oversold",
                                   np.where(cci >= 100, "Overbought",
                                            np.where(cci > 0, "Buy",
                                                     np.where(cci < 0, "Sell", "Neutral")))))

    high, low = frame["high"], frame["low"]
    tenkan = (high.rolling(9).max() + low.rolling(9).min()) / 2
    kijun = (high.rolling(26).max() + low.rolling(26).min()) / 2
    out["Ichimoku"] = sign_status((tenkan - kijun).to_numpy(dtype=float))

    up = frame["high"].diff()
    down = -frame["low"].diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    prev_close = frame["close"].shift()
    tr = pd.concat([frame["high"] - frame["low"],
                    (frame["high"] - prev_close).abs(),
                    (frame["low"] - prev_close).abs()], axis=1).max(axis=1)
    atr_w = tr.ewm(alpha=1 / 14, adjust=False).mean()
    pdi = (100 * plus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_w).to_numpy(dtype=float)
    mdi = (100 * minus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_w).to_numpy(dtype=float)
    adx = col("ADX")
    di_dir = np.where(np.isnan(pdi) | np.isnan(mdi), "Unresolved",
                      np.where(pdi > mdi, "Buy", np.where(pdi < mdi, "Sell", "Neutral")))
    out["ADX"] = np.where(np.isnan(adx) | (adx < 25.0), "Neutral", di_dir)

    for name in MA_ROW_NAMES:
        values = col(name)
        out[name] = np.where(np.isnan(values), "Unresolved",
                             np.where(price > values, "Buy",
                                      np.where(price < values, "Sell", "Neutral")))
    return out


def _votes_frame(statuses: dict[str, np.ndarray]) -> pd.DataFrame:
    """Per-bar MA and TA vote counts; Unresolved rows excluded everywhere."""
    n = len(next(iter(statuses.values())))
    rows = {"ma_buy": 0, "ma_sell": 0, "ma_neutral": 0,
            "ta_buy": 0, "ta_sell": 0, "ta_neutral": 0}

    def accumulate(prefix: str, arr: np.ndarray) -> None:
        rows[f"{prefix}_buy"] += (arr == "Buy") | (arr == "Oversold")
        rows[f"{prefix}_sell"] += (arr == "Sell") | (arr == "Overbought")
        rows[f"{prefix}_neutral"] += arr == "Neutral"

    for name, arr in statuses.items():
        accumulate("ma" if name.startswith(("SMA", "EMA")) else "ta", arr)
    return pd.DataFrame({k: np.asarray(v, dtype=int) for k, v in rows.items()})


def _atr_series(frame: pd.DataFrame, period: int) -> np.ndarray:
    prev_close = frame["close"].shift()
    tr = pd.concat([frame["high"] - frame["low"],
                    (frame["high"] - prev_close).abs(),
                    (frame["low"] - prev_close).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean().to_numpy(dtype=float)


class TUBacktester:
    def __init__(self, config: BacktestConfig) -> None:
        self.config = config
        self.strategy = TUMultiTimeframeEngine(TUStrategyConfig(
            scenario=config.scenario, threshold=config.threshold,
            btc_filter=config.btc_filter))

    # -- подготовка ---------------------------------------------------------
    def prepare_symbol(self, symbol: str, data_dir: Path | None = None) -> dict[str, Any]:
        """Prepare all available timeframes; missing archives are skipped."""
        prepared: dict[str, Any] = {}
        for tf in ("30m", "1h", "4h", "15m"):
            path = (data_dir or Path("data/bingx_usdm")) / f"{symbol.replace('-', '')}_{tf}.csv"
            if not path.exists():
                continue
            frame = load_archive(symbol, tf, **({"data_dir": data_dir} if data_dir else {}))
            history = calculate_indicator_history(to_reconstruction_candles(frame, tf))
            statuses = _statuses_vectorised(frame, history)
            prepared[tf] = {
                "frame": frame,
                "votes": _votes_frame(statuses),
                "atr": _atr_series(frame, self.config.atr_period),
                "open_time": frame["open_time"].astype("int64").to_numpy(dtype="int64")
                // 10**6,  # ns -> ms
                "open": frame["open"].to_numpy(dtype=float),
                "high": frame["high"].to_numpy(dtype=float),
                "low": frame["low"].to_numpy(dtype=float),
                "close": frame["close"].to_numpy(dtype=float),
            }
        return prepared

    @staticmethod
    def _last_closed_index(prepared_tf: dict, when_ms: int, step_ms: int) -> int | None:
        """Index of the newest candle fully closed at or before when_ms."""
        boundary = when_ms - step_ms
        idx = int(np.searchsorted(prepared_tf["open_time"], boundary, side="right")) - 1
        if idx < 0:
            return None
        if int(prepared_tf["open_time"][idx]) + step_ms > when_ms:
            return idx - 1 if idx > 0 else None
        return idx

    # -- панели на момент времени ------------------------------------------
    def _panels_at(self, prepared: dict, now_ms: int) -> tuple[dict, dict, bool]:
        panels: dict[str, Any] = {}
        bar_closes: dict[str, str] = {}
        for tf in ("30m", "1h", "4h", "15m"):
            if tf not in prepared:
                continue
            if tf == "4h" and self.config.scenario != "B":
                continue
            if tf == "15m" and self.config.scenario != "C":
                continue
            idx = self._last_closed_index(prepared[tf], now_ms, TF_MS[tf])
            if idx is None or idx < 30:
                return {}, {}, False
            row = prepared[tf]["votes"].iloc[idx]
            panels[tf] = {"votes": {
                "moving_averages": {"buy": int(row["ma_buy"]), "sell": int(row["ma_sell"]),
                                    "neutral": int(row["ma_neutral"])},
                "technical_indicators": {"buy": int(row["ta_buy"]), "sell": int(row["ta_sell"]),
                                         "neutral": int(row["ta_neutral"])},
            }}
            bar_closes[tf] = pd.Timestamp(
                int(prepared[tf]["open_time"][idx]) + TF_MS[tf], unit="ms", tz="UTC"
            ).isoformat()
        if "30m" not in panels or "1h" not in panels:
            return {}, {}, False
        return panels, bar_closes, True

    # -- основной цикл -------------------------------------------------------
    def run_symbol(
        self,
        symbol: str,
        prepared: dict[str, Any],
        btc_prepared: dict[str, Any] | None,
        risk: TURiskEngine,
        open_positions: dict[str, RiskPosition],
    ) -> list[BacktestTrade]:
        cfg = self.config
        d = prepared["30m"]
        n = len(d["open_time"])
        trades: list[BacktestTrade] = []
        position: dict[str, Any] | None = None
        seen_signals: set[str] = set()

        for i in range(cfg.warmup_bars, n):
            bar_open_ms = int(d["open_time"][i])

            if position is not None:
                exit_price, reason = self._check_exit(position, d, i)
                if exit_price is not None:
                    trade = self._close(position, exit_price, reason, d, i)
                    trades.append(trade)
                    open_positions.pop(symbol, None)
                    risk.state.update_equity(risk.state.equity + Decimal(str(trade.net_pnl)))
                    position = None
            if position is not None or risk.state.halted:
                continue

            panels, bar_closes, ok = self._panels_at(prepared, bar_open_ms)
            if not ok:
                continue
            btc_panels = None
            if cfg.btc_filter:
                btc_panels, _, ok = self._panels_at(btc_prepared, bar_open_ms)
                if not ok:
                    continue

            signal, _reason = self.strategy.evaluate(
                symbol=symbol, panels=panels, bar_closes=bar_closes,
                decision_time=pd.Timestamp(bar_open_ms, unit="ms", tz="UTC").isoformat(),
                btc_panels=btc_panels,
            )
            if signal is None or signal.signal_id in seen_signals:
                continue

            atr = float(d["atr"][i - 1]) if i > 0 else float("nan")
            if not np.isfinite(atr) or atr <= 0:
                continue
            entry = float(d["open"][i])
            if signal.direction == "long":
                stop = entry - cfg.stop_atr_mult * atr
                take = entry + cfg.target_r * cfg.stop_atr_mult * atr
            else:
                stop = entry + cfg.stop_atr_mult * atr
                take = entry - cfg.target_r * cfg.stop_atr_mult * atr
            plan = risk.size_position(
                symbol=symbol, direction=signal.direction,
                entry=Decimal(str(entry)), stop=Decimal(str(stop)),
                take=Decimal(str(take)),
                open_positions=list(open_positions.values()),
                step_size=Decimal("0"),
            )
            if plan is None:
                continue
            seen_signals.add(signal.signal_id)
            position = {
                "signal": signal, "symbol": symbol, "direction": signal.direction,
                "entry": entry, "stop": stop, "take": take, "qty": float(plan.qty),
                "entry_index": i, "entry_time_ms": bar_open_ms,
            }
            open_positions[symbol] = risk.register_fill(plan)

        if position is not None:
            last = n - 1
            trade = self._close(position, float(d["close"][last]), "end_of_data", d, last)
            trades.append(trade)
            open_positions.pop(symbol, None)
        return trades

    def _check_exit(self, position: dict, d: dict, i: int) -> tuple[float | None, str]:
        cfg = self.config
        high, low = float(d["high"][i]), float(d["low"][i])
        if position["direction"] == "long":
            if low <= position["stop"]:
                return position["stop"], "stop"
            if high >= position["take"]:
                return position["take"], "take"
        else:
            if high >= position["stop"]:
                return position["stop"], "stop"
            if low <= position["take"]:
                return position["take"], "take"
        held_hours = (int(d["open_time"][i]) - position["entry_time_ms"]) / 3_600_000
        if held_hours >= cfg.max_hold_hours:
            return float(d["close"][i]), "time_stop"
        return None, ""

    def _close(self, position: dict, exit_price: float, reason: str,
               d: dict, i: int) -> BacktestTrade:
        cfg = self.config
        entry_fee_rate = cfg.fee_maker if cfg.maker_entry else cfg.fee_taker
        slip = cfg.slippage_bps / 10_000
        entry_fill = position["entry"] * (1 + slip if position["direction"] == "long" else 1 - slip)
        exit_fill = exit_price * (1 - slip if position["direction"] == "long" else 1 + slip)
        qty = position["qty"]
        gross = ((exit_fill - entry_fill) if position["direction"] == "long"
                 else (entry_fill - exit_fill)) * qty
        fees = abs(entry_fill * qty) * entry_fee_rate + abs(exit_fill * qty) * cfg.fee_taker
        net = gross - fees
        risk_per_unit = abs(position["entry"] - position["stop"])
        r_multiple = net / (risk_per_unit * qty) if risk_per_unit > 0 else 0.0
        hold_hours = (int(d["open_time"][i]) - position["entry_time_ms"]) / 3_600_000
        return BacktestTrade(
            symbol=position["symbol"], direction=position["direction"],
            entry_time=pd.Timestamp(position["entry_time_ms"], unit="ms", tz="UTC").isoformat(),
            exit_time=pd.Timestamp(int(d["open_time"][i]), unit="ms", tz="UTC").isoformat(),
            entry=position["entry"], exit=exit_price, stop=position["stop"],
            take=position["take"], qty=qty, gross_pnl=gross, fees=fees, net_pnl=net,
            r_multiple=r_multiple, hold_hours=hold_hours, exit_reason=reason,
            signal_id=position["signal"].signal_id,
        )


def compute_metrics(trades: list[BacktestTrade], initial_equity: float) -> dict[str, Any]:
    if not trades:
        return {"trades": 0}
    frame = pd.DataFrame([t.to_dict() for t in trades])
    net = frame["net_pnl"].to_numpy(dtype=float)
    wins, losses = net[net > 0], net[net <= 0]
    gross_profit, gross_loss = float(wins.sum()), float(-losses.sum())
    equity = initial_equity + np.cumsum(net)
    peak = np.maximum.accumulate(np.concatenate([[initial_equity], equity]))[1:]
    drawdowns = (peak - equity) / peak
    streak = max_streak = 0
    for pnl in net:
        streak = streak + 1 if pnl <= 0 else 0
        max_streak = max(max_streak, streak)
    monthly = pd.Series(net, index=pd.to_datetime(frame["exit_time"])).groupby(
        lambda ts: ts.strftime("%Y-%m")).sum().round(2).to_dict()
    returns = net / initial_equity
    sharpe = (returns.mean() / returns.std() * np.sqrt(len(net))
              if len(net) > 1 and returns.std() > 0 else None)
    downside = returns[returns < 0]
    sortino = (returns.mean() / downside.std() * np.sqrt(len(net))
               if len(downside) > 1 and downside.std() > 0 else None)
    return {
        "trades": int(len(net)),
        "win_rate": round(float((net > 0).mean()), 4),
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss > 0 else None,
        "net_pnl": round(float(net.sum()), 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "fees_total": round(float(frame["fees"].sum()), 2),
        "expectancy": round(float(net.mean()), 4),
        "avg_r": round(float(frame["r_multiple"].mean()), 4),
        "max_drawdown_pct": round(float(drawdowns.max()) if len(drawdowns) else 0.0, 4),
        "max_loss_streak": int(max_streak),
        "sharpe_proxy": round(float(sharpe), 4) if sharpe is not None else None,
        "sortino_proxy": round(float(sortino), 4) if sortino is not None else None,
        "avg_hold_hours": round(float(frame["hold_hours"].mean()), 2),
        "avg_win": round(float(wins.mean()), 4) if len(wins) else 0.0,
        "avg_loss": round(float(losses.mean()), 4) if len(losses) else 0.0,
        "monthly_pnl": monthly,
        "per_symbol": frame.groupby("symbol")["net_pnl"].sum().round(2).to_dict(),
        "exit_reasons": frame["exit_reason"].value_counts().to_dict(),
    }
