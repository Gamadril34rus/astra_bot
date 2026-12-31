"""Z AI 31.12 — per-symbol profiles for the live arm: temporary blocklist,
recent-listing universe extras and the trail-only exit profile.

State: models/zeus_symbol_profiles.json (written by the daily listing scan or
by the Z AI audit through the GitHub API; the tick only READS it, so it does not
need to be in the tick SAVE_LIST).

    {"updated": "...", "symbols": {
       "XYZ-USDT": {"profile": "trail_only", "since": 1798..., "until": null,
                    "reason": "listing 2026-12-25, age 12d, vol 25M", "universe": true,
                    "risk_scale": 0.5, "source": "listing_scan"},
       "ETH-USDT": {"profile": "blocked", "since": ..., "until": 1799...,
                    "reason": "PF 0.3 on n=12 (Z AI audit)", "source": "zai"}
    }}

profile: "blocked" (no new entries until `until`; null = until removed by hand),
         "trail_only" (no TP legs: entry TP1 and runner TP are skipped and every
         TP heal / early scale-out path in zeus_live_clock leaves the plan alone;
         BE + ATR trail keep managing the stop), "default".
universe:  true → symbol is scanned by the feed even if not in FEED_SYMBOLS.
risk_scale: multiplier on the per-trade risk % (0.5 = half risk).

Automatic loss guard (owner 31.12: «сильно убыточные убирать на время»): a
symbol whose closed trades of the last ZEUS_SYMBOL_AUTOBLOCK_WINDOW_D days
number >= ZEUS_SYMBOL_AUTOBLOCK_MIN_N with sum(r_multiple) <=
ZEUS_SYMBOL_AUTOBLOCK_SUM_R is blocked for ZEUS_SYMBOL_AUTOBLOCK_DAYS after its
last exit. Pure function of the trades journal — no extra state. Defaults:
14 d / 6 trades / -3.0R / 7 d. ZEUS_SYMBOL_AUTOBLOCK_MIN_N=0 disables it.
"""
from __future__ import annotations

import json
import os
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

PROFILES_PATH = Path("models/zeus_symbol_profiles.json")
TRADES_PATH = Path("models/zeus_live_trades.jsonl")
_TRADES_TAIL_BYTES = 1_500_000

_cache: dict[str, Any] = {"key": None, "data": {}}


def _norm(symbol: Any) -> str:
    return str(symbol or "").strip().upper()


def load_profiles(path: Path | None = None) -> dict[str, Any]:
    """Raw file {"symbols": {...}}; cached by (mtime, size); unreadable → empty."""
    path = Path(path if path is not None else PROFILES_PATH)
    try:
        st = path.stat()
        key = f"{path}:{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        _cache["key"], _cache["data"] = None, {}
        return {}
    if _cache["key"] == key:
        return _cache["data"]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        data = raw if isinstance(raw, dict) and isinstance(raw.get("symbols"), dict) else {}
    except Exception:
        data = {}
    _cache["key"], _cache["data"] = key, data
    return data


def entry_for(symbol: Any, path: Path | None = None) -> dict[str, Any] | None:
    row = load_profiles(path).get("symbols", {}).get(_norm(symbol))
    return row if isinstance(row, dict) else None


def _active_until(row: dict[str, Any], now: float) -> bool:
    until = row.get("until")
    if until in (None, "", 0):
        return True
    try:
        return float(until) > now
    except (TypeError, ValueError):
        return True


def is_blocked(symbol: Any, *, now: float | None = None, path: Path | None = None) -> tuple[bool, str | None]:
    """Manual/Z AI blocklist entry (time-boxed)."""
    row = entry_for(symbol, path)
    if not row or str(row.get("profile") or "") != "blocked":
        return False, None
    if not _active_until(row, time.time() if now is None else now):
        return False, None
    return True, str(row.get("reason") or "blocked")


def is_trail_only(symbol: Any, path: Path | None = None) -> bool:
    row = entry_for(symbol, path)
    return bool(row) and str(row.get("profile") or "") == "trail_only"


def universe_extras(path: Path | None = None, *, now: float | None = None) -> list[str]:
    """Symbols flagged universe=true that are not blocked right now."""
    now = time.time() if now is None else now
    out: list[str] = []
    for sym, row in load_profiles(path).get("symbols", {}).items():
        if not isinstance(row, dict) or not row.get("universe"):
            continue
        if str(row.get("profile") or "") == "blocked" and _active_until(row, now):
            continue
        out.append(str(sym))
    return sorted(out)


def risk_scale(symbol: Any, path: Path | None = None) -> Decimal:
    row = entry_for(symbol, path)
    try:
        v = Decimal(str(row.get("risk_scale"))) if row else Decimal("1")
    except Exception:
        return Decimal("1")
    if not v.is_finite() or v <= 0 or v > 1:
        return Decimal("1")
    return v


# ---------------------------------------------------------------- auto guard
def _env_float(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    return v if v == v else default


def auto_block_params() -> tuple[int, float, int, int]:
    """(min_n, sum_r, window_days, block_days)."""
    return (
        int(_env_float("ZEUS_SYMBOL_AUTOBLOCK_MIN_N", 6)),
        _env_float("ZEUS_SYMBOL_AUTOBLOCK_SUM_R", -3.0),
        int(_env_float("ZEUS_SYMBOL_AUTOBLOCK_WINDOW_D", 14)),
        int(_env_float("ZEUS_SYMBOL_AUTOBLOCK_DAYS", 7)),
    )


def _symbol_exits(symbol: str, *, window_s: float, now: float, trades_path: Path) -> list[dict]:
    if not trades_path.exists():
        return []
    try:
        with trades_path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - _TRADES_TAIL_BYTES))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    if size > _TRADES_TAIL_BYTES and lines:
        lines = lines[1:]  # drop the partial first line
    out: list[dict] = []
    for line in lines:
        if '"exit"' not in line or symbol not in line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get("event") != "exit" or _norm(r.get("symbol")) != symbol or "r_multiple" not in r:
            continue
        try:
            ts = float(r.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if ts >= now - window_s:
            out.append(r)
    return out


def auto_loss_block(
    symbol: Any,
    *,
    trades_path: Path | None = None,
    now: float | None = None,
    min_n: int | None = None,
    sum_r: float | None = None,
    window_days: int | None = None,
    block_days: int | None = None,
) -> tuple[bool, str | None]:
    """(blocked, reason). Deterministic from the trades journal; no state.

    Blocked while now < last_exit_ts + block_days, provided the symbol has
    >= min_n closed trades inside the window with sum(r_multiple) <= sum_r.
    Rows without r_multiple are ignored (income backfills etc.).
    """
    d_min_n, d_sum_r, d_window, d_block = auto_block_params()
    min_n = d_min_n if min_n is None else int(min_n)
    sum_r = d_sum_r if sum_r is None else float(sum_r)
    window_days = d_window if window_days is None else int(window_days)
    block_days = d_block if block_days is None else int(block_days)
    if min_n <= 0:
        return False, None
    sym = _norm(symbol)
    now = time.time() if now is None else float(now)
    rows = _symbol_exits(sym, window_s=window_days * 86400, now=now,
                         trades_path=Path(trades_path if trades_path is not None else TRADES_PATH))
    rs: list[float] = []
    last_ts = 0.0
    for r in rows:
        try:
            v = float(r.get("r_multiple"))
        except (TypeError, ValueError):
            continue
        if v != v:
            continue
        rs.append(v)
        last_ts = max(last_ts, float(r.get("ts") or 0))
    if len(rs) < min_n or sum(rs) > sum_r:
        return False, None
    if last_ts <= 0 or now >= last_ts + block_days * 86400:
        return False, None
    reason = (
        f"auto_loss_block: n={len(rs)} sumR={sum(rs):.2f} in {window_days}d, "
        f"until {time.strftime('%Y-%m-%d %H:%M', time.gmtime(last_ts + block_days * 86400))} UTC"
    )
    return True, reason


def auto_block_candidates(
    *,
    trades_path: Path | None = None,
    now: float | None = None,
    min_n: int | None = None,
    sum_r: float | None = None,
    window_days: int | None = None,
) -> list[dict[str, Any]]:
    """Digest helper: every symbol with >= min_n exits in the window, with its
    n / sumR / PF-ish stats, worst first. Pure read of the journal tail."""
    d_min_n, d_sum_r, d_window, _d_block = auto_block_params()
    min_n = d_min_n if min_n is None else int(min_n)
    sum_r = d_sum_r if sum_r is None else float(sum_r)
    window_days = d_window if window_days is None else int(window_days)
    path = Path(trades_path if trades_path is not None else TRADES_PATH)
    now = time.time() if now is None else float(now)
    if not path.exists():
        return []
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - _TRADES_TAIL_BYTES))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    if size > _TRADES_TAIL_BYTES and lines:
        lines = lines[1:]
    per: dict[str, list[float]] = {}
    net: dict[str, float] = {}
    for line in lines:
        if '"exit"' not in line or "r_multiple" not in line:
            continue
        try:
            r = json.loads(line)
            ts = float(r.get("ts") or 0)
        except Exception:
            continue
        if r.get("event") != "exit" or ts < now - window_days * 86400:
            continue
        try:
            v = float(r.get("r_multiple"))
        except (TypeError, ValueError):
            continue
        if v != v:
            continue
        sym = _norm(r.get("symbol"))
        per.setdefault(sym, []).append(v)
        try:
            net[sym] = net.get(sym, 0.0) + float(r.get("pnl") or 0) + float(r.get("fees") or 0) + float(r.get("funding_fee") or 0)
        except (TypeError, ValueError):
            pass
    out = []
    for sym, rs in per.items():
        if len(rs) < min_n:
            continue
        out.append({"symbol": sym, "n": len(rs), "sum_r": round(sum(rs), 2), "net": round(net.get(sym, 0.0), 2),
                    "would_block": sum(rs) <= sum_r})
    out.sort(key=lambda d: d["sum_r"])
    return out
