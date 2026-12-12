"""TU calibration monitor — regression gate on reference snapshots (TZ §11.2).

Every change to the reconstruction/status engines must be checked against
real TU snapshots so confirmed results cannot silently regress:

* input: fresh capture rounds (scripts/tu_capture_round.py output) with the
  local BingX candle archive as the reconstruction source;
* per (symbol, timeframe) the indicator history is computed once; each
  snapshot is compared at the last closed candle AND the previous one
  (alignment is ambiguous by design — both scores are reported, the better
  one counts for calibration, per the 2026-12-10 methodology);
* confirmed rows have hard floors (baseline - tolerance); partial rows have
  advisory floors; unresolved rows are reported without a gate;
* the verdict is PASS only when no confirmed floor is breached.

Floors derive from the 2026-12-10 real-data verification (278 snapshots)
with a safety margin; they are constants in code on purpose — loosening a
floor is a review-worthy change, not a silent one.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from astra_bot.research.tu_candle_data import TF_MS, load_archive, to_reconstruction_candles
from astra_bot.research.tu_indicator_history import calculate_indicator_history
from astra_bot.research.tu_backtest import _statuses_vectorised, _votes_frame

#: Жёсткие пороги регрессии: подтверждённые строки.
VALUE_FLOORS = {
    # медиана относительной ошибки не хуже (в %)
    "SMA5": 0.20, "SMA10": 0.20, "SMA20": 0.20, "SMA50": 0.20,
    "SMA100": 0.20, "SMA200": 0.25,
    "EMA5": 0.25, "EMA10": 0.20, "EMA20": 0.20, "EMA50": 0.20,
    "EMA100": 0.20, "EMA200": 1.20,
    "Ichimoku": 0.20, "RSI": 5.0, "UltimateOscillator": 5.0, "ADX": 5.0,
    "Williams%R": 10.0, "CCI": 25.0,
    # медиана абсолютной ошибки не хуже (ценовые единицы / пункты)
    "MACD": 1.0, "PPO": 0.10, "AwesomeOscillator": 0.50, "Momentum": 1.0,
}
#: консультативные (частично подтверждённые) и неразрешённые строки — без порога
REPORT_ONLY = ("StochRSI", "HMA", "BullBearPower", "Ichimoku", "ADX")

#: Пороги согласия статусов (доля совпадений с TU).
STATUS_FLOORS = {
    "MA": 0.90, "RSI": 0.88, "UltimateOscillator": 0.80, "MACD": 0.80,
    "PPO": 0.80, "Williams%R": 0.70, "CCI": 0.60,
    # Ichimoku/ADX: правило не установлено (2026-12-12), порогов нет — report only
}

MA_ROW_NAMES = tuple(f"{p}{m}" for m in (5, 10, 20, 50, 100, 200) for p in ("SMA", "EMA"))
TU_TF_KEYS = {"5m": "m5", "15m": "m15", "30m": "m30", "1h": "h1",
              "4h": "h4", "1D": "d1", "1W": "w1"}
CANON = {"buy": "Buy", "sell": "Sell", "neutral": "Neutral",
         "overbought": "Overbought", "oversold": "Oversold"}


@dataclass
class RowResult:
    row: str
    n: int = 0
    metric: str = ""
    value: float | None = None
    floor: float | None = None
    verdict: str = "no_data"  # pass | fail | report_only | no_data

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__


@dataclass
class CalibrationReport:
    source: str
    snapshots: int = 0
    rows: list[RowResult] = field(default_factory=list)
    status_rows: list[RowResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        confirmed = self.rows + self.status_rows
        return all(r.verdict in ("pass", "report_only", "no_data") for r in confirmed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "snapshots": self.snapshots,
            "passed": self.passed,
            "value_rows": [r.to_dict() for r in self.rows],
            "status_rows": [r.to_dict() for r in self.status_rows],
        }


class TUCalibrationMonitor:
    """Regression check of the reconstruction against reference rounds."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir
        self._cache: dict[tuple[str, str], dict[str, Any]] = {}

    def _prepared(self, symbol: str, tf: str) -> dict[str, Any] | None:
        key = (symbol, tf)
        if key in self._cache:
            return self._cache[key]
        try:
            frame = load_archive(symbol, tf, **({"data_dir": self.data_dir} if self.data_dir else {}))
        except FileNotFoundError:
            self._cache[key] = None
            return None
        history = calculate_indicator_history(to_reconstruction_candles(frame, tf))
        statuses = _statuses_vectorised(frame, history)
        prepared = {
            "frame": frame,
            "history": history,
            "statuses": statuses,
            "open_time": frame["open_time"].astype("int64").to_numpy(dtype="int64") // 10**6,
        }
        self._cache[key] = prepared
        return prepared

    def check_round(self, round_path: Path) -> CalibrationReport:
        """Один раунд снимков -> отчёт регрессии."""
        report = CalibrationReport(source=str(round_path))
        records = [json.loads(line) for line in
                   round_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        value_acc: dict[str, list[tuple[float, float]]] = {}
        status_acc: dict[str, list[tuple[str, str]]] = {}
        for record in records:
            if not record.get("page_ok"):
                continue
            symbol = record["bingx_symbol"]
            all_analysis = (record.get("all_analysis_normalised")
                            or record.get("all_analysis") or {})
            captured = pd.Timestamp(record["captured_at_utc"])
            for tf, tf_key in TU_TF_KEYS.items():
                tf_data = all_analysis.get(tf_key)
                if not tf_data:
                    continue
                prepared = self._prepared(symbol, tf)
                if prepared is None:
                    continue
                step = TF_MS.get(tf)
                if step is None:
                    continue
                now_ms = int(captured.timestamp() * 1000)
                idx = int(np.searchsorted(prepared["open_time"], now_ms - step, side="right")) - 1
                if idx < 260:
                    continue
                report.snapshots += 1

                def value_at(name: str, i: int) -> float | None:
                    col = prepared["history"].get(f"value__{name}")
                    if col is None:
                        return None
                    raw = col.iloc[i]
                    try:
                        v = float(raw)
                    except (TypeError, ValueError):
                        return None
                    return v if v == v else None

                # значения: лучшая из двух привязок по каждой строке
                for tu_name, tu_value in self._indicator_map(tf_data).items():
                    errors = []
                    for cand in (idx, idx - 1):
                        rv = value_at(tu_name, cand)
                        if rv is None or tu_value == 0:
                            continue
                        errors.append((abs(tu_value - rv),
                                       abs(tu_value - rv) / abs(tu_value) * 100))
                    if errors:
                        value_acc.setdefault(tu_name, []).append(min(errors))

                # статусы: кандидат с лучшим общим согласием, затем построчно
                best_matches: list[tuple[str, str, str]] | None = None
                best_score = -1
                for cand in (idx, idx - 1):
                    if cand < 260:
                        continue
                    matches: list[tuple[str, str, str]] = []
                    for name in ("RSI", "UltimateOscillator", "MACD", "PPO",
                                 "Williams%R", "CCI", "Ichimoku", "ADX"):
                        tu_dir = self._tu_direction(tf_data, name)
                        if tu_dir is None:
                            continue
                        matches.append((name, CANON.get(tu_dir, tu_dir),
                                        str(prepared["statuses"][name][cand])))
                    for row_name in MA_ROW_NAMES:
                        tu_dir = self._tu_ma_direction(tf_data, row_name)
                        if tu_dir is None:
                            continue
                        matches.append(("MA", CANON.get(tu_dir, tu_dir),
                                        str(prepared["statuses"][row_name][cand])))
                    if not matches:
                        continue
                    score = sum(1 for _, t, r in matches if t == r)
                    if score > best_score:
                        best_score, best_matches = score, matches
                if best_matches:
                    for row_name, tu_status, recon_status in best_matches:
                        status_acc.setdefault(row_name, []).append((tu_status, recon_status))

        # значение-строки
        for row in sorted(value_acc):
            samples = value_acc[row]
            floor = VALUE_FLOORS.get(row)
            if row in REPORT_ONLY or floor is None:
                metric = "median_abs_err"
                value = float(np.median([s[0] for s in samples]))
                verdict = "report_only"
            elif row in ("MACD", "PPO", "AwesomeOscillator", "Momentum"):
                metric = "median_abs_err"
                value = float(np.median([s[0] for s in samples]))
                verdict = "pass" if value <= floor else "fail"
            else:
                metric = "median_pct_err"
                value = float(np.median([s[1] for s in samples]))
                verdict = "pass" if value <= floor else "fail"
            report.rows.append(RowResult(row, len(samples), metric,
                                         round(value, 4), floor, verdict))

        # статус-строки
        for row in sorted(status_acc):
            samples = status_acc[row]
            agreement = float(np.mean([t == r for t, r in samples]))
            floor = STATUS_FLOORS.get(row)
            if floor is None:
                verdict = "report_only"
            else:
                verdict = "pass" if agreement >= floor else "fail"
            report.status_rows.append(RowResult(row, len(samples), "status_agreement",
                                                round(agreement, 4), floor, verdict))
        return report

    # -- извлечение данных TU-снимка ---------------------------------------
    @staticmethod
    def _indicator_map(tf_data: dict[str, Any]) -> dict[str, float]:
        indicators = tf_data.get("indicators") or {}
        mapping = {
            "RSI": "rsi", "CCI": "cci", "MACD": "macd", "PPO": "ppo",
            "ADX": "adx", "UltimateOscillator": "ultimate_oscillator",
            "Williams%R": "williams_r", "AwesomeOscillator": "awesome_oscillator",
            "Momentum": "momentum", "Ichimoku": "ichimoku",
        }
        out: dict[str, float] = {}
        for name, key in mapping.items():
            entry = indicators.get(key)
            if entry and entry.get("value") not in (None, ""):
                try:
                    out[name] = float(entry["value"])
                except (TypeError, ValueError):
                    continue
        return out

    @staticmethod
    def _tu_direction(tf_data: dict[str, Any], name: str) -> str | None:
        indicators = tf_data.get("indicators") or {}
        key = {
            "RSI": "rsi", "CCI": "cci", "MACD": "macd", "PPO": "ppo",
            "ADX": "adx", "UltimateOscillator": "ultimate_oscillator",
            "Williams%R": "williams_r", "Ichimoku": "ichimoku",
        }.get(name)
        entry = indicators.get(key) if key else None
        return entry.get("direction") if entry else None

    @staticmethod
    def _tu_ma_direction(tf_data: dict[str, Any], row_name: str) -> str | None:
        mas = tf_data.get("moving_averages") or {}
        period = "".join(c for c in row_name if c.isdigit())
        method = "sma" if row_name.startswith("SMA") else "ema"
        entry = mas.get(f"ma{period}_{method}")
        return entry.get("direction") if entry else None
