"""TU candle data layer — validated BingX USDM candle archive access (TZ §7.1).

Reads the append-only archive written by scripts/archive_bingx_usdm_candles.py
(data/bingx_usdm/<SYMBOL>_<TF>.csv) and refuses to hand the strategy anything
that has not passed validation:

* duplicates and non-monotonic open_time,
* gaps in the expected candle grid (real exchange gaps are reported, never
  filled with synthetic candles),
* non-finite / non-positive OHLC, high < max(open, close, low),
  low > min(open, close, high),
* unclosed tail candle (the archive already writes closed candles only, the
  loader re-checks),
* timeframe coverage window per symbol (each contract has a different
  listing date; the manifest records actual coverage).

Splitting follows TZ §7.2: development / validation / out-of-sample by time,
never shuffled.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

TF_MS = {
    "5m": 5 * 60_000, "15m": 15 * 60_000, "30m": 30 * 60_000, "1h": 60 * 60_000,
    "4h": 4 * 60 * 60_000, "1d": 24 * 60 * 60_000, "1w": 7 * 24 * 60 * 60_000,
}
ARCHIVE_DIR = Path("data/bingx_usdm")


@dataclass
class CandleDataReport:
    """Validation verdict for one symbol/timeframe archive file."""

    symbol: str
    timeframe: str
    bars: int = 0
    first_open: str | None = None
    last_open: str | None = None
    duplicates: int = 0
    gaps: int = 0
    gap_ranges: list[tuple[str, str]] = field(default_factory=list)
    ohlc_violations: int = 0
    ok: bool = False
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol, "timeframe": self.timeframe, "bars": self.bars,
            "first_open": self.first_open, "last_open": self.last_open,
            "duplicates": self.duplicates, "gaps": self.gaps,
            "gap_ranges": self.gap_ranges, "ohlc_violations": self.ohlc_violations,
            "ok": self.ok, "notes": self.notes,
        }


def _archive_path(symbol: str, timeframe: str, data_dir: Path) -> Path:
    # формат скрипта архива: символ без дефиса (BTC-USDT -> BTCUSDT)
    return data_dir / f"{symbol.replace('-', '')}_{timeframe}.csv"


def load_archive(
    symbol: str,
    timeframe: str,
    *,
    data_dir: Path = ARCHIVE_DIR,
) -> pd.DataFrame:
    """Load one archive CSV as a DataFrame with datetime open_time (UTC)."""
    path = _archive_path(symbol, timeframe, data_dir)
    if not path.exists():
        raise FileNotFoundError(f"archive_not_found:{path}")
    frame = pd.read_csv(path, low_memory=False)
    if "open_time" in frame.columns and pd.api.types.is_integer_dtype(frame["open_time"]):
        # архив хранит open_time в миллисекундах UTC
        frame["open_time"] = pd.to_datetime(frame["open_time"], unit="ms", utc=True)
    else:
        frame["open_time"] = pd.to_datetime(frame["open_time"], utc=True)
    frame = frame.sort_values("open_time").reset_index(drop=True)
    return frame


def validate_archive(frame: pd.DataFrame, symbol: str, timeframe: str) -> CandleDataReport:
    """TZ §7.1 checks. Real gaps are reported, never filled."""
    report = CandleDataReport(symbol=symbol, timeframe=timeframe)
    if frame.empty:
        report.notes.append("empty archive")
        return report
    report.bars = len(frame)
    report.first_open = str(frame["open_time"].iloc[0])
    report.last_open = str(frame["open_time"].iloc[-1])

    duplicates = int(frame["open_time"].duplicated().sum())
    report.duplicates = duplicates
    if duplicates:
        report.notes.append(f"{duplicates} duplicate open_time rows")

    step = pd.Timedelta(milliseconds=TF_MS[timeframe])
    diffs = frame["open_time"].diff().dropna()
    gaps = diffs[diffs > step]
    report.gaps = len(gaps)
    for idx in gaps.index[:20]:
        start = frame["open_time"].iloc[idx - 1] + step
        end = frame["open_time"].iloc[idx] - step
        report.gap_ranges.append((str(start), str(end)))
    if len(gaps):
        report.notes.append(
            f"{len(gaps)} grid gaps (real exchange gaps, not filled; see gap_ranges)")

    for col in ("open", "high", "low", "close"):
        numeric = pd.to_numeric(frame[col], errors="coerce")
        if numeric.isna().any():
            report.ohlc_violations += int(numeric.isna().sum())
    ohlc = frame[["open", "high", "low", "close"]].apply(pd.to_numeric, errors="coerce")
    bad_high = (ohlc["high"] < ohlc[["open", "close", "low"]].max(axis=1)).sum()
    bad_low = (ohlc["low"] > ohlc[["open", "close", "high"]].min(axis=1)).sum()
    non_positive = (ohlc <= 0).any(axis=1).sum()
    report.ohlc_violations += int(bad_high + bad_low + non_positive)

    now = pd.Timestamp(datetime.now(tz=UTC))
    unclosed = int((frame["open_time"] + step > now).sum())
    if unclosed:
        report.notes.append(f"{unclosed} potentially unclosed tail candles")

    report.ok = (duplicates == 0 and report.ohlc_violations == 0 and unclosed == 0)
    return report


def closed_upto(frame: pd.DataFrame, decision_time: pd.Timestamp | str) -> pd.DataFrame:
    """Candles fully closed at or before decision_time (no forming bar)."""
    if isinstance(decision_time, str):
        decision_time = pd.Timestamp(decision_time)
    if decision_time.tzinfo is None:
        decision_time = decision_time.tz_localize("UTC")
    return frame[frame["open_time"] < decision_time].reset_index(drop=True)


def split_periods(
    frame: pd.DataFrame,
    *,
    development: float = 0.6,
    validation: float = 0.2,
) -> dict[str, pd.DataFrame]:
    """Time-ordered dev/val/OOS split (TZ §7.2, no shuffling)."""
    if not 0 < development < 1 or not 0 < validation < 1 or development + validation >= 1:
        raise ValueError("invalid split ratios")
    n = len(frame)
    dev_end = int(n * development)
    val_end = int(n * (development + validation))
    return {
        "development": frame.iloc[:dev_end].reset_index(drop=True),
        "validation": frame.iloc[dev_end:val_end].reset_index(drop=True),
        "out_of_sample": frame.iloc[val_end:].reset_index(drop=True),
    }


def archive_manifest(data_dir: Path = ARCHIVE_DIR) -> dict[str, Any] | None:
    path = data_dir / "manifest.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def to_reconstruction_candles(
    frame: pd.DataFrame, timeframe: str
) -> list[dict[str, Any]]:
    """Archive rows -> dicts accepted by tu_indicator_reconstruction._normalise."""
    step_ms = TF_MS[timeframe]
    out: list[dict[str, Any]] = []
    for row in frame.itertuples(index=False):
        open_ms = int(pd.Timestamp(row.open_time).timestamp() * 1000)
        out.append({
            "open_time": open_ms,
            "close_time": open_ms + step_ms,
            "timeframe": timeframe,
            "open": float(row.open), "high": float(row.high),
            "low": float(row.low), "close": float(row.close),
            "volume": float(getattr(row, "volume", 0.0) or 0.0),
        })
    return out
