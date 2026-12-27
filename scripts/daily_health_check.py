#!/usr/bin/env python3
"""Daily astra bot health check (owner 27.12, extended 27.12 v2).

Checks the committed live state from the repo itself:
  1. zeus_live_journal.jsonl is fresh (a live tick appended within 2h)
  2. zeus-live-clock Actions runs keep succeeding (via GitHub API, no auth
     needed for public repos; GITHUB_TOKEN used when present)
  3. gate health: recent arm_scan_summary rows show no unexpected short
     candidates while PULSE_LONG_ONLY=1 (outcome long_only_skip present)
  4. new closed trades since the previous day: net pnl per day
  5. performance v2 (owner 27.12): rolling 7-day momentum_pulse PF/WR,
     max drawdown of the cumulative curve, day-loss gate state, and
     a degradation alert when the 7d PF drops below 0.9 on n>=10.
Exit code 1 + report file on any failure. Runs from any cwd with the repo
checked out; writes research_data/daily_health_report.json.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
JOURNAL = REPO / "models" / "zeus_live_journal.jsonl"
TRADES = REPO / "models" / "zeus_live_trades.jsonl"
EQUITY = REPO / "models" / "zeus_live_equity.json"
KILL_STATE = REPO / "models" / "kill_switch_state.json"
REPORT = REPO / "research_data" / "daily_health_report.json"
STALE_H = 2.0 * 3600
API = "https://api.github.com/repos/Gamadril34rus/astra_bot/actions/runs?per_page=10"

# Degradation thresholds (owner 27.12): the validated 2.6y sim runs PF 1.16;
# live longs 16-27.12 measured PF 1.28. A 7d PF below 0.9 on n>=10 closed
# trades means the edge is not reproducing — raise it before more capital
# rides on it. Single bad days are noise; a bad WEEK is a signal.
PF_ALERT = 0.9
PF_ALERT_MIN_N = 10


def _read_jsonl(path: Path) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def _pf_and_wr(trades: list[dict]) -> tuple[float | None, float, int]:
    """(profit factor, win rate, n) over closed trades with pnl."""
    pnls = [t.get("pnl") or 0.0 for t in trades]
    if not pnls:
        return None, 0.0, 0
    gw = sum(p for p in pnls if p > 0)
    gl = abs(sum(p for p in pnls if p <= 0))
    pf = (gw / gl) if gl > 0 else None  # None = no losses (inf PF)
    wr = len([p for p in pnls if p > 0]) / len(pnls)
    return pf, wr, len(pnls)


def main() -> int:
    now = time.time()
    problems: list[str] = []
    info: dict = {"utc": datetime.now(UTC).isoformat()}

    # --- 1. journal freshness ---
    rows = _read_jsonl(JOURNAL)
    last_ts = max((r.get("ts") or 0) for r in rows) if rows else 0
    age_h = (now - last_ts) / 3600 if last_ts else float("inf")
    info["journal_age_h"] = round(age_h, 2) if age_h != float("inf") else None
    if age_h > STALE_H / 3600:
        problems.append(
            f"journal stale: last entry {age_h:.1f}h ago (live tick expected every ~10min)"
        )

    # --- 2. recent runs succeeding ---
    try:
        auth = {}
        if os.environ.get("GITHUB_TOKEN"):
            auth = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"}
        req = urllib.request.Request(API, headers={
            "User-Agent": "astra-health-check",
            "Accept": "application/vnd.github+json",
            **auth,
        })
        runs = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
        clock = [r for r in runs.get("workflow_runs", [])
                 if r.get("name") == "zeus-live-clock"][:5]
        fails = [r for r in clock if r.get("conclusion") == "failure"]
        info["recent_clock_runs"] = [
            {"sha": r["head_sha"][:7], "conclusion": r["conclusion"],
             "at": r["created_at"]} for r in clock]
        if clock and len(fails) >= 3:
            problems.append(f"{len(fails)}/5 recent zeus-live-clock runs failed")
        if not clock:
            problems.append("no recent zeus-live-clock runs found (external cron down?)")
    except Exception as exc:
        info["runs_api_error"] = f"{type(exc).__name__}: {exc}"
        problems.append(f"cannot query Actions runs: {type(exc).__name__}")

    # --- 3. gate health: long-only must not leak short candidates ---
    shorts_armed = 0
    pending = _read_jsonl(REPO / "models" / "zeus_arm_pending.jsonl")
    for p in pending:
        if str(p.get("side") or "").lower() == "short":
            shorts_armed += 1
    info["short_rows_in_pending"] = shorts_armed
    if shorts_armed:
        problems.append("PULSE_LONG_ONLY=1 but short rows present in zeus_arm_pending.jsonl")

    # --- 4. trades since previous day ---
    day_ago = now - 24 * 3600
    trades = _read_jsonl(TRADES)
    exits = [t for t in trades
             if t.get("event") == "exit" and (t.get("ts") or 0) > day_ago]
    by_day: dict[str, float] = defaultdict(float)
    for t in exits:
        d = datetime.fromtimestamp(t["ts"], UTC).strftime("%d.%m")
        by_day[d] += t.get("pnl") or 0.0
    info["closed_trades_24h"] = len(exits)
    info["pnl_by_day"] = dict(by_day)
    total = sum(by_day.values())
    info["pnl_24h"] = round(total, 2)
    # alerts only on a heavy drawdown day; single red day is market noise
    if total < -3000:
        problems.append(f"24h momentum_pulse pnl {total:+.0f} USDT < -3000 (drawdown alert)")

    # --- 5. performance v2 (owner 27.12) ---
    week_ago = now - 7 * 24 * 3600
    week_exits = [t for t in trades if t.get("event") == "exit"
                  and (t.get("ts") or 0) > week_ago
                  and t.get("pnl") is not None]
    pf, wr, n = _pf_and_wr(week_exits)
    info["perf_7d"] = {
        "n": n,
        "pnl": round(sum(t.get("pnl") or 0.0 for t in week_exits), 2),
        "pf": round(pf, 3) if pf is not None else None,
        "wr": round(wr, 3),
    }
    if pf is not None and n >= PF_ALERT_MIN_N and pf < PF_ALERT:
        problems.append(
            f"7d PF {pf:.2f} < {PF_ALERT} on n={n} trades — edge degraded, review before scaling"
        )
    # partial_fill income rows are the exchange-realized pnl the exit rows'
    # position_history sums already include; keep them out of PF to avoid
    # double counting (income tape and exit rows describe the same fills).
    # Kill-state: a leftover halt file older than 24h with no live halt reason
    # is stale (was the 08.11 pre-pulse artifact) — flag it so a future
    # mainnet switch does not inherit an unexplained halt.
    if KILL_STATE.exists():
        try:
            ks = json.loads(KILL_STATE.read_text(encoding="utf-8"))
            info["kill_state"] = ks
            ks_age_h = (now - float(ks.get("ts") or 0)) / 3600
            if ks.get("halted") and ks_age_h > 24:
                problems.append(
                    f"kill_switch_state.json halted for {ks_age_h:.0f}h — stale halt blocking entries?"
                )
        except Exception:
            problems.append("kill_switch_state.json unreadable")

    # equity curve max drawdown (all eras, closed pnl cumulative)
    all_exits = [t for t in trades if t.get("event") == "exit"
                 and t.get("pnl") is not None]
    all_exits.sort(key=lambda t: t.get("ts") or 0)
    cum = peak = 0.0
    maxdd = 0.0
    for t in all_exits:
        cum += t.get("pnl") or 0.0
        peak = max(peak, cum)
        maxdd = max(maxdd, peak - cum)
    info["equity_curve"] = {"cum_pnl": round(cum, 2), "max_drawdown": round(maxdd, 2)}
    # equity from live state
    try:
        info["equity"] = json.loads(EQUITY.read_text(encoding="utf-8")).get("equity")
    except Exception:
        info["equity"] = None

    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(json.dumps({"info": info, "problems": problems},
                                 ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False, indent=2))
    if problems:
        print("\nPROBLEMS:")
        for p in problems:
            print(" -", p)
        return 1
    print("\nHEALTH OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
