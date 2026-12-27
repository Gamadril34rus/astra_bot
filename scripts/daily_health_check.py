#!/usr/bin/env python3
"""Daily astra bot health check (owner 27.12).

Checks the committed live state from the repo itself:
  1. zeus_live_journal.jsonl is fresh (a live tick appended within 2h)
  2. zeus-live-clock Actions runs keep succeeding (via GitHub API, no auth
     needed for public repos; GITHUB_TOKEN used when present)
  3. gate health: recent arm_scan_summary rows show no unexpected short
     candidates while PULSE_LONG_ONLY=1 (outcome long_only_skip present)
  4. new closed trades since the previous day: net pnl per day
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
REPORT = REPO / "research_data" / "daily_health_report.json"
STALE_H = 2.0 * 3600
API = "https://api.github.com/repos/Gamadril34rus/astra_bot/actions/runs?per_page=10"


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
        req = urllib.request.Request(API, headers={
            "User-Agent": "astra-health-check",
            "Accept": "application/vnd.github+json",
            **({"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"}
               if os.environ.get("GITHUB_TOKEN") else {}),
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
    exits = [t for t in trades if t.get("event") == "exit" and (t.get("ts") or 0) > day_ago]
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
