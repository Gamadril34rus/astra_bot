"""Anti-chatter re-entry guard after VOL_EXPANSION exits (owner 15.10).

Data-only: cooldown 30 min on symbol|side. Shared by paper + live.
Thresholds of ExitManager are NOT touched.

Idempotency (P0 arena 15.10): until = closed_ts + COOLDOWN (not wall-clock
now). Repeated set for the same trade_id does not extend until — critical
because live sync_closed_plans re-sees the same exit row every tick.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

VOL_EXPANSION_COOLDOWN_SEC = 1800  # 30 minutes
DEFAULT_PATH = Path("models/zeus_vol_cooldowns.json")
EVENTS_PATH = Path("models/zeus_vol_cooldown_events.jsonl")


def _key(symbol: str, side: str) -> str:
    return f"{str(symbol).strip().upper()}|{str(side).strip().lower()}"


def _now() -> float:
    return time.time()


def _load(path: Path = DEFAULT_PATH) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("reentry_guard load %s: %s", path, type(exc).__name__)
        return {}


def _purge(data: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    """Drop expired entries. Do NOT rewrite remaining until timestamps."""
    now = now if now is not None else _now()
    out: dict[str, Any] = {}
    for k, v in data.items():
        if not isinstance(v, dict):
            continue
        try:
            until = float(v.get("until") or 0)
        except (TypeError, ValueError):
            continue
        if until > now:
            out[k] = v
    return out


def _save(
    data: dict[str, Any],
    path: Path = DEFAULT_PATH,
    *,
    now: float | None = None,
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    purged = _purge(data, now=now)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".vol_cd_", suffix=".json", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(purged, f, ensure_ascii=False, separators=(",", ":"))
            f.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def append_event(event: dict[str, Any], path: Path | None = None) -> None:
    path = Path(path if path is not None else EVENTS_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {**event, "ts": event.get("ts") or _now()}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


def is_vol_expansion_reason(exit_reason: str | None) -> bool:
    r = str(exit_reason or "").strip()
    return r.startswith("VOL_EXPANSION")


def set_cooldown(
    symbol: str,
    side: str,
    *,
    trade_id: str | None = None,
    exit_reason: str = "VOL_EXPANSION",
    closed_ts: float | None = None,
    path: Path | None = None,
    cooldown_sec: float = VOL_EXPANSION_COOLDOWN_SEC,
    now: float | None = None,
) -> float:
    """Arm symbol|side cooldown until closed_ts+cooldown_sec.

    Idempotent: if an active entry already exists for the same trade_id,
    return its until without rewriting (prevents eternal extension when
    sync_closed_plans re-processes the same exit every tick).
    Base clock is closed_ts of the trade, not wall-clock now.
    """
    path = path if path is not None else DEFAULT_PATH
    now = now if now is not None else _now()
    closed = float(closed_ts if closed_ts is not None else now)
    until = closed + float(cooldown_sec)
    tid = str(trade_id).strip() if trade_id else None
    key = _key(symbol, side)
    data = _load(path)
    existing = data.get(key)
    if isinstance(existing, dict):
        try:
            ex_until = float(existing.get("until") or 0)
        except (TypeError, ValueError):
            ex_until = 0.0
        ex_tid = existing.get("trade_id")
        # Z AI 31.12: same trade_id must not EXTEND the window (idempotent
        # re-processing — closed_ts is the processing wall-clock, so a
        # re-seen exit shifts `until` forward), but a LONGER window from a
        # second rule on the same close (STOP_OUT 4h then EXIT_COOLDOWN 12h)
        # still applies. Compare window DURATIONS, not absolute timestamps.
        if tid and ex_tid is not None and str(ex_tid) == tid and ex_until > now:
            try:
                ex_closed = float(existing.get("closed_ts") or 0)
            except (TypeError, ValueError):
                ex_closed = 0.0
            new_dur = until - float(closed)
            ex_dur = (ex_until - ex_closed) if ex_closed > 0 else float("inf")
            if new_dur <= ex_dur:
                return ex_until
        if ex_until > until and ex_until > now:
            return ex_until
    data[key] = {
        "until": until,
        "exit_reason": str(exit_reason),
        "closed_ts": closed,
        "trade_id": tid,
    }
    _save(data, path, now=now)
    append_event(
        {
            "event": "vol_cooldown_set",
            "symbol": str(symbol).strip().upper(),
            "side": str(side).strip().lower(),
            "until": until,
            "trade_id": tid,
            "exit_reason": str(exit_reason),
            "closed_ts": closed,
        }
    )
    logger.info(
        "vol_cooldown set %s|%s until=%.0f trade_id=%s",
        symbol,
        side,
        until,
        tid,
    )
    return until


def check(
    symbol: str,
    side: str,
    *,
    path: Path | None = None,
    now: float | None = None,
) -> tuple[bool, float | None]:
    """Return (blocked, until). Expired entries treated as free."""
    path = path if path is not None else DEFAULT_PATH
    now = now if now is not None else _now()
    data = _load(path)
    row = data.get(_key(symbol, side))
    if not row or not isinstance(row, dict):
        return False, None
    try:
        until = float(row.get("until") or 0)
    except (TypeError, ValueError):
        return False, None
    if until <= now:
        return False, None
    return True, until


def note_skip(
    symbol: str,
    side: str,
    until: float | None,
) -> None:
    append_event(
        {
            "event": "entry_skipped_vol_cooldown",
            "symbol": str(symbol).strip().upper(),
            "side": str(side).strip().lower(),
            "until": until,
        }
    )


# ---------------------------------------------------------------------------
# Z AI 31.12: same-side cross-tick entry gap (anti correlated-cluster).
#
# Live momentum_pulse 16-31.12 (52 trades): a same-side entry on ANOTHER symbol
# within 60 min of the previous same-side entry went 5/15 PF 0.55 (-3772 USDT)
# while the first entry of each cluster went 17/37 PF 1.09 (+1570 USDT). The
# per-tick anti-cluster in live_arm_wiring only covers a single tick; market-
# wide moves keep firing the same side on the next symbols 1-6 ticks later.
# Separate state file: different semantics from the symbol|side exit cooldown
# above (no trade_id, pure wall-clock). ZEUS_SAME_SIDE_GAP_MIN (default 0 = off).
# ---------------------------------------------------------------------------
SIDE_GAP_PATH = Path("models/zeus_side_gap.json")


def side_gap_minutes() -> float:
    """ZEUS_SAME_SIDE_GAP_MIN — minutes between same-side entries on different
    symbols. Unset/invalid/<=0 -> 0 (gate off). Capped at 24h."""
    raw = (os.environ.get("ZEUS_SAME_SIDE_GAP_MIN") or "").strip()
    if not raw:
        return 0.0
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if v != v or v <= 0:
        return 0.0
    return min(v, 1440.0)


def _load_side_gap(path: Path | None = None) -> dict[str, float]:
    path = Path(path if path is not None else SIDE_GAP_PATH)
    try:
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        out: dict[str, float] = {}
        if isinstance(data, dict):
            for side in ("long", "short"):
                try:
                    ts = float(data.get(side) or 0)
                except (TypeError, ValueError):
                    ts = 0.0
                if ts > 0:
                    out[side] = ts
        return out
    except Exception as exc:
        logger.warning("side_gap load %s: %s", path, type(exc).__name__)
        return {}


def _save_side_gap(data: dict[str, float], path: Path | None = None) -> None:
    path = Path(path if path is not None else SIDE_GAP_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def mark_side_entry(side: str, *, now: float | None = None, path: Path | None = None) -> None:
    """Record wall-clock time of the last successful entry on this market side."""
    side_l = str(side or "").strip().lower()
    if side_l not in ("long", "short"):
        return
    now = float(now if now is not None else _now())
    data = _load_side_gap(path)
    data[side_l] = now
    _save_side_gap(data, path)


def side_gap_blocks(
    side: str,
    *,
    gap_min: float | None = None,
    now: float | None = None,
    path: Path | None = None,
) -> tuple[bool, float | None]:
    """(blocked, minutes_left). True while the last same-side entry is younger
    than the configured gap. Gate off (gap<=0) or no record -> (False, None)."""
    side_l = str(side or "").strip().lower()
    gap = side_gap_minutes() if gap_min is None else float(gap_min)
    if side_l not in ("long", "short") or gap <= 0:
        return False, None
    now = float(now if now is not None else _now())
    last = _load_side_gap(path).get(side_l)
    if not last:
        return False, None
    age_min = (now - float(last)) / 60.0
    if age_min < gap:
        return True, round(gap - age_min, 1)
    return False, None
