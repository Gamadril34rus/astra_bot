"""TU time synchronisation — candle timing, snapshot alignment, desync journal.

TZ §4. TU does not publish the candle-close time a snapshot was computed on,
and the 2026-12-10 archive proved the recalculation lags by seconds..minutes
after a close (R2 1h still showed the previous candle; the 5m/15m widget
refreshes about once a minute). This module therefore:

* keeps candle timing explicit (open/close/closed) and never mixes values
  computed on different candles,
* resolves snapshot alignment to a concrete closed candle only when the
  evidence identifies one; otherwise marks the record alignment_unverified,
* records every desync observation in an append-only journal so the lags per
  timeframe accumulate into a measurable distribution instead of folklore,
* exposes a freshness gate for trading decisions: a signal is only usable
  while its candle is still the newest closed candle of its timeframe and
  the snapshot age is within limits.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

#: Empirical recalculation lags from the 2026-12-10 archive (R2 1h stale for
#: all five symbols; 5m/15m snapshots usually match the previous candle
#: because the widget auto-refreshes ~60s). Used as priors, not as truth.
KNOWN_LAGS = {
    "5m": "widget auto-refresh ~60s; snapshot often reflects the previous candle",
    "15m": "widget auto-refresh ~60s; snapshot often reflects the previous candle",
    "30m": "recalculated within seconds..minutes after close",
    "1h": "recalculated within seconds..minutes after close",
    "4h": "recalculated within seconds..minutes after close",
    "1d": "recalculated after the daily close",
    "1w": "recalculated after the weekly close",
}


@dataclass(frozen=True)
class CandleTiming:
    """Timing of one candle; `closed` is authoritative only when True."""

    open_time: pd.Timestamp
    close_time: pd.Timestamp
    closed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "open_time_utc": self.open_time.isoformat(),
            "close_time_utc": self.close_time.isoformat(),
            "closed": self.closed,
        }


def candle_timings(frame: pd.DataFrame, timeframe: str, *, step_ms: int) -> list[CandleTiming]:
    if frame.empty:
        return []
    now = pd.Timestamp(datetime.now(tz=UTC))
    step = pd.Timedelta(milliseconds=step_ms)
    out: list[CandleTiming] = []
    for open_time in frame["open_time"]:
        close_time = open_time + step
        out.append(CandleTiming(open_time, close_time, bool(close_time <= now)))
    return out


@dataclass(frozen=True)
class AlignmentVerdict:
    """Result of resolving which closed candle a TU snapshot reflects."""

    mode: str  # "last_closed" | "previous_closed" | "alignment_unverified"
    bar_open: pd.Timestamp | None
    bar_close: pd.Timestamp | None
    verified: bool
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "bar_open_utc": self.bar_open.isoformat() if self.bar_open is not None else None,
            "bar_close_utc": self.bar_close.isoformat() if self.bar_close is not None else None,
            "verified": self.verified,
            "note": self.note,
        }


def resolve_alignment(
    *,
    snapshot_time: pd.Timestamp | str,
    frame: pd.DataFrame,
    timeframe: str,
    step_ms: int,
    observed_values: dict[str, float] | None = None,
    value_getter: Any = None,
    tolerance: float = 0.0015,
) -> AlignmentVerdict:
    """Decide which closed candle a TU snapshot reflects.

    ``observed_values``/``value_getter`` (a callable bar-index -> dict of
    comparable values) are optional evidence: when supplied, the last two
    closed candles are scored against the observed values and the better
    match wins; without evidence the verdict is alignment_unverified
    (TZ §4: never pick the convenient candle when the snapshot cannot
    identify it).
    """
    if isinstance(snapshot_time, str):
        snapshot_time = pd.Timestamp(snapshot_time)
    if snapshot_time.tzinfo is None:
        snapshot_time = snapshot_time.tz_localize("UTC")
    step = pd.Timedelta(milliseconds=step_ms)
    closed = frame[frame["open_time"] + step <= snapshot_time]
    if len(closed) < 2:
        return AlignmentVerdict("alignment_unverified", None, None, False,
                                "fewer than two closed candles before the snapshot")
    last = closed.iloc[-1]
    prev = closed.iloc[-2]
    last_close = last["open_time"] + step
    prev_close = prev["open_time"] + step

    if observed_values is None or value_getter is None:
        return AlignmentVerdict(
            "alignment_unverified", last["open_time"], last_close, False,
            "no per-candle evidence; TU publishes no candle-close time"
            f" (known lag: {KNOWN_LAGS.get(timeframe, 'unknown')})")

    def score(idx: int) -> float | None:
        expected = value_getter(idx)
        if expected is None:
            return None
        errors = []
        for name, observed in observed_values.items():
            candidate = expected.get(name)
            if candidate is None or observed in (None, 0.0):
                continue
            errors.append(abs(observed - candidate) / max(abs(observed), 1e-12))
        if not errors:
            return None
        return sum(errors) / len(errors)

    last_idx, prev_idx = len(closed) - 1, len(closed) - 2
    score_last, score_prev = score(last_idx), score(prev_idx)
    if score_last is None or score_prev is None:
        return AlignmentVerdict("alignment_unverified", last["open_time"], last_close,
                                False, "insufficient comparable values for scoring")
    if abs(score_last - score_prev) < tolerance:
        return AlignmentVerdict(
            "alignment_unverified", last["open_time"], last_close, False,
            "last two candles statistically indistinguishable at the evidence level")
    if score_last < score_prev:
        return AlignmentVerdict("last_closed", last["open_time"], last_close, True,
                                f"score last={score_last:.5f} < prev={score_prev:.5f}")
    return AlignmentVerdict("previous_closed", prev["open_time"], prev_close, True,
                            f"score prev={score_prev:.5f} < last={score_last:.5f} "
                            "(TU recalculated on the previous candle)")


def signal_freshness(
    *,
    decision_time: pd.Timestamp | str,
    bar_close: pd.Timestamp | str,
    timeframe: str,
    step_ms: int,
    max_snapshot_age_s: float | None = None,
) -> dict[str, Any]:
    """Freshness gate: is the signal's candle still the newest closed candle?

    A signal is stale when a newer candle has closed since the signal's bar
    (its information is outdated), or — when ``max_snapshot_age_s`` is set —
    when the underlying snapshot is older than that many seconds. Trading
    code must refuse new entries on stale signals (TZ §9).
    """
    if isinstance(decision_time, str):
        decision_time = pd.Timestamp(decision_time)
    if isinstance(bar_close, str):
        bar_close = pd.Timestamp(bar_close)
    if decision_time.tzinfo is None:
        decision_time = decision_time.tz_localize("UTC")
    if bar_close.tzinfo is None:
        bar_close = bar_close.tz_localize("UTC")
    step = pd.Timedelta(milliseconds=step_ms)
    next_close = bar_close + step
    stale = bool(decision_time >= next_close)
    age_s = (decision_time - bar_close).total_seconds()
    fresh = not stale
    if max_snapshot_age_s is not None and age_s > max_snapshot_age_s:
        fresh = False
    return {
        "fresh": fresh,
        "stale_reason": "newer candle closed since the signal bar" if stale else None,
        "bar_close_utc": bar_close.isoformat(),
        "next_close_utc": next_close.isoformat(),
        "bar_age_seconds": round(age_s, 1),
        "timeframe": timeframe,
    }


class DesyncJournal:
    """Append-only journal of snapshot/candle desynchronisation events."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        *,
        symbol: str,
        timeframe: str,
        snapshot_time: str,
        alignment: AlignmentVerdict,
        note: str = "",
    ) -> None:
        entry = {
            "recorded_at_utc": datetime.now(tz=UTC).isoformat(),
            "symbol": symbol,
            "timeframe": timeframe,
            "snapshot_time_utc": str(snapshot_time),
            "alignment": alignment.to_dict(),
            "note": note,
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def summary(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"entries": 0}
        entries = [json.loads(line) for line in self.path.read_text(
            encoding="utf-8").splitlines() if line.strip()]
        by_tf: dict[str, dict[str, int]] = {}
        for entry in entries:
            tf = entry.get("timeframe", "?")
            mode = entry.get("alignment", {}).get("mode", "?")
            bucket = by_tf.setdefault(tf, {})
            bucket[mode] = bucket.get(mode, 0) + 1
        return {"entries": len(entries), "by_timeframe": by_tf}
