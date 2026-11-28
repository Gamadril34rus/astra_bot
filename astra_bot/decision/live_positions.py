"""Persist live entry plans: models/zeus_live_positions.json.

Key = symbol|side (A-013). Legacy flat symbol keys migrated on load.
"""
from __future__ import annotations

import json
import logging
import os
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path("models/zeus_live_positions.json")
logger = logging.getLogger(__name__)


def plan_key(symbol: str, side: str) -> str:
    return f"{symbol}|{str(side).lower()}"


def _normalize(raw_pos: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Migrate legacy symbol-only keys → symbol|side."""
    out: dict[str, dict[str, Any]] = {}
    for k, v in raw_pos.items():
        if not isinstance(v, dict):
            continue
        if "|" in k:
            out[k] = v
            continue
        side = str(v.get("side") or "long").lower()
        sym = str(v.get("symbol") or k)
        out[plan_key(sym, side)] = v
    return out


def load_positions(path: Path | None = DEFAULT_PATH) -> dict[str, dict[str, Any]]:
    path = path if path is not None else DEFAULT_PATH
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        # Never reinterpret a corrupt non-empty state file as "no open plans".
        # Keep the original file intact and stop the caller so it cannot trade
        # on a false flat-state assumption.
        logger.exception("live positions state is unreadable (%s)", path)
        raise RuntimeError(f"live positions state is unreadable: {path}") from exc
    if isinstance(raw, dict) and "positions" in raw:
        pos = raw["positions"]
        return _normalize(pos) if isinstance(pos, dict) else {}
    if isinstance(raw, dict):
        return _normalize({k: v for k, v in raw.items() if isinstance(v, dict)})
    return {}


def save_positions(positions: dict[str, dict[str, Any]], path: Path = DEFAULT_PATH) -> None:
    """Atomically persist plans so an interrupted write cannot truncate state."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"positions": positions, "ts": time.time()},
        ensure_ascii=False,
        indent=2,
    )
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        with tmp_path.open("w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def upsert_plan(
    symbol: str,
    *,
    side: str,
    qty: float | str,
    stop: float | str,
    tp: float | str | None = None,
    entry: float | str | None = None,
    leverage: int = 5,
    pending_verify: bool = False,
    signal_id: str | None = None,
    tp1: float | str | None = None,
    tp_frac: float | str | None = None,
    be_moved: bool = False,
    plan_qty: float | str | None = None,
    qty_ratio: float | None = None,
    initial_stop: float | str | None = None,
    path: Path = DEFAULT_PATH,
) -> None:
    pos = load_positions(path)
    key = plan_key(symbol, side)
    # drop legacy symbol-only key if present
    pos.pop(symbol, None)
    # preserve initial_stop if already set and caller omitted
    prev = pos.get(key) or {}
    if initial_stop is None and prev.get("initial_stop") is not None:
        initial_stop = prev.get("initial_stop")
    elif initial_stop is None:
        initial_stop = stop  # first write: entry stop is the plan risk stop
    row = {
        "symbol": symbol,
        "side": side.lower(),
        "qty": str(qty),
        "stop": str(stop),
        "tp": str(tp) if tp is not None else None,
        "entry": str(entry) if entry is not None else None,
        "leverage": int(leverage),
        "pending_verify": bool(pending_verify),
        "signal_id": signal_id,
        "ts": time.time(),
        "be_moved": bool(be_moved),
        "initial_stop": str(initial_stop) if initial_stop is not None else None,
    }
    if tp_frac is not None:
        try:
            tp_fraction = Decimal(str(tp_frac))
        except Exception as exc:
            raise ValueError(f"invalid tp_frac: {tp_frac!r}") from exc
        if not tp_fraction.is_finite() or not (Decimal("0") < tp_fraction < Decimal("1")):
            raise ValueError(f"tp_frac must be between 0 and 1, got {tp_frac!r}")
        row["tp_frac"] = str(tp_fraction)
    # Owner 28.10: opened_at_ms fixed at first entry; never rewrite on BE/ratchet.
    if prev.get("opened_at_ms") is not None:
        row["opened_at_ms"] = prev["opened_at_ms"]
    else:
        row["opened_at_ms"] = int(time.time() * 1000)
    for _k in ("tp_parity_v1", "be_earned", "tp_frac", "peak_high", "peak_low", "current_regime"):
        if _k in prev and _k not in row:
            row[_k] = prev[_k]
    if plan_qty is not None:
        row["plan_qty"] = str(plan_qty)
    if qty_ratio is not None:
        row["qty_ratio"] = float(qty_ratio)
    # tp1 level (1.5R partial); omit on legacy-style plans
    if tp1 is not None:
        row["tp1"] = str(tp1)
    elif tp is not None:
        # new opens: take_profit_price is TP1 @ 1.5R
        row["tp1"] = str(tp)
    pos[key] = row
    save_positions(pos, path)


def remove_plan(symbol: str, path: Path = DEFAULT_PATH, side: str | None = None) -> None:
    pos = load_positions(path)
    if side:
        key = plan_key(symbol, side)
        if key in pos:
            del pos[key]
            save_positions(pos, path)
            return
    # remove all keys for symbol
    keys = [k for k, v in pos.items() if k == symbol or k.startswith(symbol + "|") or v.get("symbol") == symbol]
    for k in keys:
        del pos[k]
    if keys:
        save_positions(pos, path)


def get_plan(symbol: str, path: Path = DEFAULT_PATH, side: str | None = None) -> dict[str, Any] | None:
    pos = load_positions(path)
    if side:
        return pos.get(plan_key(symbol, side))
    for k, v in pos.items():
        if k == symbol or k.startswith(symbol + "|") or v.get("symbol") == symbol:
            return v
    return None


def open_symbols(path: Path = DEFAULT_PATH) -> set[str]:
    return {str(v.get("symbol") or k.split("|")[0]) for k, v in load_positions(path).items()}


def count_open(path: Path = DEFAULT_PATH) -> int:
    return len(load_positions(path))
