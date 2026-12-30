#!/usr/bin/env python3
"""Archive big JSONL journals before they hit GitHub's 100 MiB blob limit.

Rule (owner 30.12): when a journal reaches ~50% of the GitHub hard cap
(100 MiB = 104,857,600 B per blob), rows older than the file's keep-window
move to ``models/archive/<name>_<UTC-stamp>Z.jsonl.gz`` (gzip, one archive
per rotation run — same convention as scripts/rotate_zeus_states.py).
Nothing is ever deleted: evicted rows always land in a committed archive.

Incident 30.12: models/zeus_live_journal.jsonl reached 104,857,126 B
(474 B under the cap); the next tick's ~17 KB append made all 5 save pushes
fail (GH001), so no live state was persisted and TG spammed
«live-clock: сохранение состояния в git не удалось». The journal grows
~2.4 MB/day, so the cap returns without an automated guard.

Design:
  - trigger: file size > THRESHOLD (default 50 MB = 50% of the cap);
  - primary split: rows with ts older than keep_days -> archive;
  - hysteresis: if the remaining rows still exceed TARGET (default 40 MB),
    keep moving the oldest rows (by ts; rows without a parsable timestamp
    count as oldest) until the file is <= TARGET;
  - timestamp auto-detect per row: keys ts / timestamp / time / bar_time /
    entry_time / opened_at / date; values > 1e12 are treated as milliseconds;
  - unparsable lines count as oldest (they still go to the archive, never
    deleted);
  - original line order preserved in both the journal tail and the archive;
  - atomic rewrite (tmp + os.replace); never raises — an archiving failure
    must not block the trading tick (exit code is always 0).

Sets (which workflow commits the file — archives must be committed by the
same workflow that trims the journal, otherwise the trim is lost):
  live   — zeus-live-clock save list
  paper  — zeus-paper-clock save list
  owner  — files committed by the owner / main bot only
  all    — union (manual / daily astra-journal-archive workflow)

Usage:
  python3 scripts/archive_big_journals.py --set live
  python3 scripts/archive_big_journals.py --set paper
  python3 scripts/archive_big_journals.py --set owner   # daily workflow
  python3 scripts/archive_big_journals.py --set all --dry-run
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

GITHUB_CAP_BYTES = 100 * 1024 * 1024  # 104,857,600 B hard blob limit
ARCHIVE_DIR = Path("models/archive")

# threshold = "50% лимита" (owner 30.12); target = порог отдачи (гистерезис)
THRESHOLD = int(os.environ.get("ZEUS_ARCHIVE_THRESHOLD_MB") or 50) * 1024 * 1024
TARGET = int(os.environ.get("ZEUS_ARCHIVE_TARGET_MB") or 40) * 1024 * 1024

# ts-ключи в порядке приоритета (каждая строка может иметь свой набор)
TS_KEYS = ("ts", "timestamp", "time", "bar_time", "entry_time", "opened_at", "date")

# (файл, keep_days). Мелкие файлы — no-op до порога, перечислены на вырост.
CONFIGS: dict[str, tuple[tuple[str, int], ...]] = {
    "live": (
        # виновник GH001 30.12: +2.4 МБ/сутки; читатели смотрят <= 48h назад
        ("models/zeus_live_journal.jsonl", 14),
        # PF-окна 7d/20 сделок, health-check 24h — 120d с запасом
        ("models/zeus_live_trades.jsonl", 120),
        # дедуп signal_id: сигналы не повторяются через 120 дней
        ("models/zeus_live_entries.jsonl", 120),
        ("models/zeus_live_stop_log.jsonl", 60),
        ("models/zone_trade_filter.jsonl", 90),
    ),
    "paper": (
        ("models/zeus_trade_journal.jsonl", 90),
        ("models/zeus_wedge_1h_signals.jsonl", 90),
        # outcomes-хвост >= наблюдений (инвариант state_rotation)
        ("models/zeus_no_trade_observations.jsonl", 90),
        ("models/zeus_no_trade_outcomes.jsonl", 120),
        ("models/zeus_pattern_exit_shadow.jsonl", 90),
        ("models/zeus_vol_cooldown_events.jsonl", 120),
        ("models/zeus_paper_trades.jsonl", 120),
    ),
    "owner": (
        # 85 МБ (81% лимита) — статистика дописывается только оффлайн;
        # архив gz сохраняет всё вырезанное, читатели — оффлайн-анализ
        ("models/research_observations.jsonl", 120),
        ("models/lessons.jsonl", 180),
        ("models/live_lessons.jsonl", 180),
        ("models/no_trade_observations.jsonl", 180),
        ("models/no_trade_outcomes.jsonl", 180),
        ("models/htf_shadow_bans.jsonl", 180),
        ("models/paper_trades.jsonl", 180),
        ("models/paper_ledger.jsonl", 180),
        ("models/astra_trade_journal.jsonl", 180),
        ("models/decision_log.jsonl", 180),
    ),
}


def extract_ts(line: bytes) -> float | None:
    """Epoch seconds from a JSONL row, auto-detecting the key and ms/s."""
    try:
        row = json.loads(line)
    except Exception:
        return None
    if not isinstance(row, dict):
        return None
    for key in TS_KEYS:
        if key in row:
            try:
                v = row[key]
                if isinstance(v, bool):
                    continue
                v = float(v)
            except (TypeError, ValueError):
                continue
            if v <= 0:
                continue
            return v / 1000.0 if v > 1e12 else v
    return None


def archive_file(
    path: Path,
    keep_days: int,
    *,
    threshold: int = THRESHOLD,
    target: int = TARGET,
    archive_dir: Path | None = None,
    dry_run: bool = False,
    now: float | None = None,
) -> dict:
    """Trim ``path`` below ``target``; everything removed goes to a gz archive.

    Never raises. Returns a report dict (used by tests and the log line).
    """
    res = {
        "path": str(path),
        "rotated": False,
        "archived_lines": 0,
        "kept_lines": 0,
        "size_before": 0,
        "size_after": 0,
        "archive": "",
        "skipped": "",
    }
    try:
        if not path.exists():
            res["skipped"] = "missing"
            return res
        size_before = path.stat().st_size
        res["size_before"] = size_before
        if size_before <= threshold:
            res["skipped"] = "under_threshold"
            return res

        now = time.time() if now is None else now
        cutoff = now - keep_days * 86400
        lines = path.read_bytes().splitlines(keepends=True)
        ts_list: list[float] = []
        for ln in lines:
            ts = extract_ts(ln)
            ts_list.append(ts if ts is not None else float("-inf"))

        # 1) основной разрез: старше keep_days -> архив
        archive_idx = {i for i, ts in enumerate(ts_list) if ts < cutoff}
        # 2) гистерезис: пока хвост > target — забираем самые старые строки
        kept_bytes = sum(len(lines[i]) for i in range(len(lines)) if i not in archive_idx)
        if kept_bytes > target:
            order = sorted(range(len(lines)), key=lambda i: ts_list[i])
            for i in order:
                if kept_bytes <= target:
                    break
                if i in archive_idx:
                    continue
                archive_idx.add(i)
                kept_bytes -= len(lines[i])
        if not archive_idx:
            res["skipped"] = "nothing_old_enough"
            return res

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        adir = Path(archive_dir) if archive_dir is not None else ARCHIVE_DIR
        stem = path.name[:-len(".jsonl")] if path.name.endswith(".jsonl") else path.name
        archive_path = adir / f"{stem}_{stamp}.jsonl.gz"

        archive_lines = [lines[i] for i in sorted(archive_idx)]
        kept_lines = [ln for i, ln in enumerate(lines) if i not in archive_idx]
        res.update(
            archived_lines=len(archive_lines),
            kept_lines=len(kept_lines),
        )
        if dry_run:
            res["archive"] = str(archive_path) + " (dry-run)"
            res["size_after"] = sum(len(ln) for ln in kept_lines)
            return res

        adir.mkdir(parents=True, exist_ok=True)
        with gzip.open(archive_path, "wb", compresslevel=6) as f:
            f.writelines(archive_lines)
        tmp = path.with_name(path.name + ".archtmp")
        tmp.write_bytes(b"".join(kept_lines))
        os.replace(tmp, path)
        res.update(
            rotated=True,
            size_after=path.stat().st_size,
            archive=str(archive_path),
        )
        return res
    except Exception as exc:  # архивация не должна ломать тик
        res["skipped"] = f"error:{type(exc).__name__}"
        return res


def main() -> int:
    p = argparse.ArgumentParser(description="Archive big JSONL journals (50% GitHub blob limit)")
    p.add_argument("--set", choices=(*CONFIGS, "all"), default="all",
                   help="which journal set to process (live/paper/owner/all)")
    p.add_argument("--file", help="explicit file path override")
    p.add_argument("--keep-days", type=int, default=90, help="keep-window for --file")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    if args.file:
        jobs = [(args.file, args.keep_days)]
    else:
        sets = CONFIGS.keys() if args.set == "all" else (args.set,)
        jobs = [job for s in sets for job in CONFIGS[s]]

    reports = []
    for rel, keep_days in jobs:
        r = archive_file(Path(rel), keep_days, dry_run=args.dry_run)
        reports.append(r)
        flag = "ROTATED" if r.get("rotated") else "skip"
        print(f"[{flag}] {r['path']}: {r.get('skipped') or ''} "
              f"{r['size_before']} -> {r.get('size_after')} B, "
              f"archived {r.get('archived_lines', 0)} lines -> {r.get('archive', '-')}")
    rotated = [r for r in reports if r.get("rotated")]
    if rotated:
        names = ", ".join(r["path"] for r in rotated)
        print(f"::warning::journal archive: {len(rotated)} file(s) over 50% of GitHub "
              f"100 MiB cap trimmed to target ({names}); moved rows are in models/archive/*.jsonl.gz")
    print("summary:", json.dumps(reports, ensure_ascii=False))
    return 0  # никогда не ломаем тик


if __name__ == "__main__":
    sys.exit(main())
