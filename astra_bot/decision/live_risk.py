"""Live risk limits from trades.jsonl (paper parity README: day 4% / week 6%).

Kill-switch: n>=5 closed exits with pnl, profit_factor < 1 → HALT.
Does not change paper thresholds — live-only accounting.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

TRADES_PATH = Path("models/zeus_live_trades.jsonl")
KILL_STATE_PATH = Path("models/kill_switch_state.json")
KILL_EPOCH_PATH = Path("models/zeus_kill_epoch.json")
PF_WINDOW_RESET_PATH = Path("models/zeus_pf_window_reset.json")
WEEK_LOSS_RESET_PATH = Path("models/zeus_week_loss_reset.json")

DAY_LOSS_LIMIT = Decimal("0.04")  # README 4%
WEEK_LOSS_LIMIT = Decimal("0.06")  # README 6%
PF_MIN_N = 5
PF_TRIGGER = Decimal("1")  # halt if PF < 1


def _impute_null_pnl(row: dict[str, Any], equity: Decimal | None = None) -> float:
    """B-002: exit with pnl=null → −1R (R from entry row) or −1% equity."""
    # Prefer explicit risk_budget / R on the exit row
    for key in ("risk_budget", "R", "r_dollar"):
        if row.get(key) is not None:
            try:
                r = abs(float(row[key]))
                if r > 0:
                    return -r
            except (TypeError, ValueError):
                pass
    if equity is not None and equity > 0:
        return float(-equity * Decimal("0.01"))
    return -1.0


def _read_exit_rows(path: Path = TRADES_PATH, *, require_pnl: bool = True) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            if row.get("event") != "exit":
                continue
            if require_pnl:
                if row.get("pnl") is None:
                    continue
                try:
                    float(row["pnl"])
                except (TypeError, ValueError):
                    continue
            rows.append(row)
    except OSError as exp:
        logger.warning("live_risk read trades: %s", type(exp).__name__)
    return rows


def _dedupe_exit_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the latest finalized row per trade; preserve rows without a stable ID."""
    def _row_ts(row: dict[str, Any]) -> float:
        try:
            return float(row.get("ts") or 0)
        except (TypeError, ValueError):
            return 0.0

    latest: dict[str, tuple[int, dict[str, Any]]] = {}
    unkeyed: list[tuple[int, dict[str, Any]]] = []
    for index, row in enumerate(rows):
        identity = str(row.get("trade_id") or row.get("signal_id") or "").strip()
        if not identity:
            unkeyed.append((index, row))
            continue
        previous = latest.get(identity)
        if previous is None:
            latest[identity] = (index, row)
            continue
        previous_index, previous_row = previous
        current_ts = _row_ts(row)
        previous_ts = _row_ts(previous_row)
        # Use the newest accounting snapshot, but anchor the trade to its first
        # observed close time so a later reconciliation cannot move PnL into a
        # different UTC day/week.
        first_ts = min(current_ts, previous_ts)
        if (current_ts, index) >= (previous_ts, previous_index):
            selected_row = dict(row)
            selected_row["ts"] = first_ts
            latest[identity] = (index, selected_row)
        elif current_ts < previous_ts:
            selected_row = dict(previous_row)
            selected_row["ts"] = first_ts
            latest[identity] = (previous_index, selected_row)
    selected = unkeyed + list(latest.values())
    selected.sort(key=lambda item: (_row_ts(item[1]), item[0]))
    return [row for _, row in selected]


def _read_exit_pnls(path: Path = TRADES_PATH) -> list[dict[str, Any]]:
    """PF input: one finalized exit per trade; partial fills are already in exit PnL.

    Counting partial_fill income again double-counts realized legs when the final
    exit row contains the aggregate realized PnL for the position.
    """
    return _dedupe_exit_rows(_read_exit_rows(path, require_pnl=True))


def sum_pnl_since(
    since_ts: float,
    path: Path = TRADES_PATH,
    *,
    equity: Decimal | None = None,
) -> Decimal:
    """Day/week: finalized exits only; include pnl=null as −1R (B-002)."""
    total = Decimal("0")
    for row in _dedupe_exit_rows(_read_exit_rows(path, require_pnl=False)):
        try:
            ts = float(row.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if ts < since_ts:
            continue
        if row.get("pnl") is None:
            total += Decimal(str(_impute_null_pnl(row, equity)))
        else:
            try:
                total += Decimal(str(row["pnl"]))
            except Exception:
                total += Decimal(str(_impute_null_pnl(row, equity)))
    return total


def utc_day_start_ts(now: datetime | None = None) -> float:
    n = (now or datetime.now(tz=UTC)).astimezone(UTC)
    start = datetime(n.year, n.month, n.day, tzinfo=UTC)
    return start.timestamp()


def utc_week_start_ts(now: datetime | None = None) -> float:
    """Monday 00:00 UTC."""
    n = (now or datetime.now(tz=UTC)).astimezone(UTC)
    monday = n - timedelta(days=n.weekday())
    start = datetime(monday.year, monday.month, monday.day, tzinfo=UTC)
    return start.timestamp()


def load_kill_epoch(path: Path | None = None) -> float | None:
    """Owner 20.10: explicit epoch ts; missing/invalid → None (cumulative PF rule)."""
    path = path if path is not None else KILL_EPOCH_PATH
    try:
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        ts = raw.get("kill_epoch_ts")
        if ts is None:
            return None
        return float(ts)
    except Exception:
        return None



def load_pf_window_reset(path: Path | None = None) -> float | None:
    """Owner 28.10: reset_kill writes this so PF window drops pre-reset exits."""
    path = path if path is not None else PF_WINDOW_RESET_PATH
    try:
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        ts = raw.get("pf_window_reset_at")
        if ts is None:
            return None
        return float(ts)
    except Exception:
        return None


def write_pf_window_reset(ts: float | None = None, path: Path | None = None) -> float:
    """Persist pf_window_reset_at (unix seconds). Returns the written ts."""
    path = path if path is not None else PF_WINDOW_RESET_PATH
    t = float(ts if ts is not None else time.time())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"pf_window_reset_at": t}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return t


def effective_pf_after_ts(
    epoch_path: Path | None = None,
    reset_path: Path | None = None,
) -> float | None:
    """Floor for PF exits: max(kill_epoch_ts, pf_window_reset_at). None → cumulative."""
    vals: list[float] = []
    ep = load_kill_epoch(epoch_path)
    if ep is not None:
        vals.append(float(ep))
    rs = load_pf_window_reset(reset_path)
    if rs is not None:
        vals.append(float(rs))
    return max(vals) if vals else None


def kill_pf_window_size() -> int:
    """ZEUS_KILL_PF_WINDOW=20 → last N exits after epoch; empty/0 → cumulative."""
    raw = (os.environ.get("ZEUS_KILL_PF_WINDOW") or "").strip()
    if not raw or raw == "0":
        return 0
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def profit_factor(
    path: Path = TRADES_PATH,
    *,
    after_ts: float | None = None,
    window: int | None = None,
) -> tuple[Decimal | None, int]:
    """PF = gross_win / abs(gross_loss); only exits with pnl. Returns (pf, n).

    after_ts: only exits with ts >= after_ts (kill epoch).
    window: if >0, keep only the last `window` such exits (newest by ts).

    ZEUS_PF_SKIP_SCRATCHED=1 (default): skip exits flagged scratched
    (|r_multiple| < 0.1) so fee noise does not drag PF toward kill.
    """
    rows = list(_read_exit_pnls(path))
    if after_ts is not None:
        filtered = []
        for row in rows:
            try:
                ts = float(row.get("ts") or 0)
            except (TypeError, ValueError):
                continue
            if ts >= float(after_ts):
                filtered.append(row)
        rows = filtered
    skip_scratched = os.environ.get("ZEUS_PF_SKIP_SCRATCHED", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )
    if skip_scratched:
        rows = [r for r in rows if not r.get("scratched")]
    if window is not None and window > 0:
        rows = sorted(rows, key=lambda r: float(r.get("ts") or 0))[-int(window) :]
    wins = Decimal("0")
    losses = Decimal("0")
    n = 0
    for row in rows:
        p = Decimal(str(row["pnl"]))
        n += 1
        if p > 0:
            wins += p
        elif p < 0:
            losses += abs(p)
    if n < PF_MIN_N:
        return None, n
    if losses == 0:
        return Decimal("999") if wins > 0 else None, n
    return wins / losses, n



def load_week_loss_reset(path: Path | None = None) -> float | None:
    """Owner 29.10: manual week-loss accounting reset (epoch ts). Missing → None."""
    path = path if path is not None else WEEK_LOSS_RESET_PATH
    try:
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        ts = raw.get("week_loss_reset_at") or raw.get("ts")
        if ts is None:
            return None
        return float(ts)
    except Exception:
        return None


def write_week_loss_reset(ts: float | None = None, path: Path | None = None) -> float:
    """Write week_loss_reset_at (default now). Returns the ts written."""
    path = path if path is not None else WEEK_LOSS_RESET_PATH
    t = float(ts if ts is not None else time.time())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"week_loss_reset_at": t, "ts": t}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return t


def should_disable_vst_performance_halt() -> bool:
    """Allow only the explicit VST experiment to bypass automatic PnL halts.

    ZEUS_VST_ENDPOINT_CONFIRMED is set by LiveBingXClient from its resolved
    base URL, not by workflow input or a user-controlled secret.
    """
    return (
        os.environ.get("ZEUS_VST_ENDPOINT_CONFIRMED", "").strip() == "1"
        and os.environ.get("ZEUS_VST", "").strip() == "1"
        and os.environ.get("ZEUS_MAINNET", "").strip() == "0"
        and os.environ.get("ZEUS_VST_DISABLE_PERFORMANCE_HALT", "").strip() == "1"
    )


def check_day_week_limits(
    equity: Decimal,
    path: Path = TRADES_PATH,
    now: datetime | None = None,
) -> str | None:
    """Return halt reason or None. Loss limit as fraction of equity.

    Owner 29.10: week_loss_reset_at (models/zeus_week_loss_reset.json) floors the
    week window so pre-reset exits do not count toward the 6% week limit.
    Day window unchanged unless reset_at is newer than day start.
    """
    if should_disable_vst_performance_halt():
        return None
    if equity <= 0:
        return None
    reset_at = load_week_loss_reset()
    day_since = utc_day_start_ts(now)
    week_since = utc_week_start_ts(now)
    if reset_at is not None:
        day_since = max(day_since, float(reset_at))
        week_since = max(week_since, float(reset_at))
    day_pnl = sum_pnl_since(day_since, path, equity=equity)
    if day_pnl < 0 and abs(day_pnl) / equity >= DAY_LOSS_LIMIT:
        return f"day_loss {float(day_pnl):.2f} >= {float(DAY_LOSS_LIMIT)*100:.0f}% equity"
    week_pnl = sum_pnl_since(week_since, path, equity=equity)
    if week_pnl < 0 and abs(week_pnl) / equity >= WEEK_LOSS_LIMIT:
        return f"week_loss {float(week_pnl):.2f} >= {float(WEEK_LOSS_LIMIT)*100:.0f}% equity"
    return None


def check_pf_kill(path: Path = TRADES_PATH, state_path: Path = KILL_STATE_PATH) -> str | None:
    """If n>=5 and PF<1 → persist halt and return reason.

    Owner 20.10 window: ZEUS_KILL_PF_WINDOW>0 AND (kill_epoch_ts or
    pf_window_reset_at) set → PF over last N exits with ts >= max(epoch, reset).
    Else cumulative (legacy). Thresholds PF_TRIGGER and PF_MIN_N unchanged.
    Owner 28.10: reset_kill writes pf_window_reset_at so halt does not re-arm
    on the same pre-reset losses.
    """
    if should_disable_vst_performance_halt():
        return None
    win = kill_pf_window_size()
    # Owner 28.10: floor = max(kill_epoch_ts, pf_window_reset_at) so reset_kill
    # drops pre-reset losers from the sliding window without changing thresholds.
    after = effective_pf_after_ts()
    if win > 0 and after is not None:
        pf, n = profit_factor(path, after_ts=after, window=win)
        mode = f"window={win}"
    else:
        pf, n = profit_factor(path)
        mode = "cumulative"
    if pf is None:
        return None
    if pf >= PF_TRIGGER:
        # Owner 27.12: PF recovered → clear a leftover halt file so a stale
        # halt cannot survive into a future mainnet switch (the 08.11 file
        # sat halted for 7 weeks because VST never loads/clears it). The
        # explicit reset_kill command still exists for manual clears.
        try:
            if state_path.exists():
                raw = json.loads(state_path.read_text(encoding="utf-8"))
                if raw.get("halted") and "manual" not in str(raw.get("reason") or ""):
                    state_path.unlink()
                    logger.info("kill state cleared: PF %.3f recovered", float(pf))
        except (OSError, ValueError):
            pass
        return None
    reason = f"PF={float(pf):.3f} n={n} < 1 ({mode})"
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "halted": True,
            "reason": reason,
            "pf": float(pf),
            "n": n,
            "ts": time.time(),
        }
        tmp = state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        tmp.replace(state_path)
    except OSError as exc:
        logger.warning("kill state save: %s", type(exc).__name__)
    return reason


def load_kill_halted(state_path: Path = KILL_STATE_PATH) -> str | None:
    if should_disable_vst_performance_halt():
        return None
    if not state_path.exists():
        return None
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        if raw.get("halted"):
            return str(raw.get("reason") or "kill_switch")
    except Exception:
        # B-004: unreadable kill file → treat as halted
        return "kill_state_unreadable"
    return None
