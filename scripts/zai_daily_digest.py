#!/usr/bin/env python3
"""Z AI daily digest for ASTRA BOT (ТЗ §3/§5/§17: scripts collect facts, the
model analyses them).

Reads the committed live state (no exchange keys needed), writes
models/zai_digest_daily.json and prints the script-generated part of the daily
Telegram report. Exit code is always 0 — alerting stays with
daily_health_check.py.

Sections filled here (ТЗ §17): 1 technical state, 2 24h PnL, 3 pairs, 8 trade
management (open positions + stop state), 11 files, 12 GitHub, 14 risks
(automatic thresholds), plus the entry-gate counters introduced 31.12.
Sections 4-7, 9-10, 13, 15-18 need a model decision and are added by the Z AI
audit turn (docs/ZAI_STATE.md keeps the memory).
"""
from __future__ import annotations

import json
import os
import statistics as st
import sys
import time
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MODELS = REPO / "models"
DIGEST = MODELS / "zai_digest_daily.json"
MSK = timezone(timedelta(hours=3))
PF_ALERT = 0.9
PF_ALERT_MIN_N = 10
FEE_SHARE_ALERT = 0.40  # fees >= 40% of gross loss -> flag


def _jsonl(path: Path, *, tail_bytes: int | None = None) -> list[dict]:
    rows: list[dict] = []
    if not path.exists():
        return rows
    try:
        if tail_bytes:
            with path.open("rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - tail_bytes))
                lines = f.read().decode("utf-8", errors="replace").splitlines()[1:]
        else:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return rows
    for line in lines:
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def _json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _fmt_money(v: float) -> str:
    return f"{v:+,.0f}".replace(",", " ") + " USDT"


def _perf(rows: list[dict]) -> dict:
    net = [r["net"] for r in rows]
    wins = [r["net"] for r in rows if r["net"] > 0]
    losses = [-r["net"] for r in rows if r["net"] <= 0]
    gw, gl = sum(wins), sum(losses)
    rs = [r["r"] for r in rows if r["r"] is not None]
    # max drawdown on the cumulative closed-equity curve
    peak = cum = 0.0
    mdd = 0.0
    for v in net:
        cum += v
        peak = max(peak, cum)
        mdd = min(mdd, cum - peak)
    return {
        "n": len(rows), "net": round(sum(net), 2), "gross": round(sum(r["pnl"] for r in rows), 2),
        "fees": round(sum(r["fees"] for r in rows), 2), "funding": round(sum(r["funding"] for r in rows), 2),
        "pf": round(gw / gl, 3) if gl > 0 else None, "wr": round(len(wins) / len(rows), 3) if rows else None,
        "avg_r": round(st.mean(rs), 3) if rs else None,
        "avg_win_r": round(st.mean([r["r"] for r in rows if r["net"] > 0 and r["r"] is not None]), 3) if wins else None,
        "avg_loss_r": round(st.mean([r["r"] for r in rows if r["net"] <= 0 and r["r"] is not None]), 3) if losses else None,
        "max_dd": round(mdd, 2),
    }


def _load_trades() -> list[dict]:
    entries = {}
    exits = []
    for r in _jsonl(MODELS / "zeus_live_trades.jsonl"):
        if r.get("event") == "entry" and r.get("signal_id"):
            entries[r["signal_id"]] = r
        elif r.get("event") == "exit" and "r_multiple" in r:
            exits.append(r)
    rows = []
    for x in exits:
        e = entries.get(x.get("signal_id")) or {}
        rows.append({
            "ts": x["ts"], "symbol": x["symbol"], "side": x["side"], "strategy": x.get("strategy"),
            "pnl": float(x.get("pnl") or 0), "fees": float(x.get("fees") or 0),
            "funding": float(x.get("funding_fee") or 0),
            "net": float(x.get("pnl") or 0) + float(x.get("funding_fee") or 0) + float(x.get("fees") or 0),
            "r": x.get("r_multiple"), "mfe": x.get("mfe_r"), "scratched": bool(x.get("scratched")),
            "be": x.get("runner_leg") is not None, "leverage": e.get("leverage"),
            "hold_h": round((x["ts"] - e["ts"]) / 3600, 1) if e.get("ts") else None,
            "reject": None,
        })
    rows.sort(key=lambda r: r["ts"])
    return rows


def _gate_counters(now: float) -> dict:
    """Entry-gate activity of the last 24h from the journal tail + cooldown events."""
    out: dict = {"arm_skip": {}, "cooldown_set": {}, "entries": 0, "rejects": {},
                 "chanmax_shadow": {}}
    for r in _jsonl(MODELS / "zeus_live_journal.jsonl", tail_bytes=6_000_000):
        if now - float(r.get("ts") or 0) > 86400:
            continue
        ev = r.get("event")
        if ev == "arm_skip":
            out["arm_skip"][r.get("reason")] = out["arm_skip"].get(r.get("reason"), 0) + 1
        elif ev == "entry" and r.get("symbol"):
            out["entries"] += 1
        elif ev == "chanmax_shadow":
            k = str(r.get("symbol") or "?")
            out["chanmax_shadow"][k] = out["chanmax_shadow"].get(k, 0) + 1
    for r in _jsonl(MODELS / "zeus_vol_cooldown_events.jsonl"):
        if now - float(r.get("ts") or 0) > 86400:
            continue
        if r.get("event") == "vol_cooldown_set":
            k = r.get("exit_reason")
            out["cooldown_set"][k] = out["cooldown_set"].get(k, 0) + 1
    for r in _jsonl(MODELS / "zeus_live_entries.jsonl"):
        if now - float(r.get("ts") or 0) > 86400:
            continue
        if r.get("event") and r["event"] != "entry":
            k = f"{r['event']}: {str(r.get('error_msg') or r.get('error') or '')[:40]}"
            out["rejects"][k] = out["rejects"].get(k, 0) + 1
    return out


def _actions_status() -> dict:
    token = os.environ.get("GITHUB_TOKEN") or ""
    req = urllib.request.Request(
        "https://api.github.com/repos/Gamadril34rus/astra_bot/actions/runs?per_page=20",
        headers={"User-Agent": "astra-zai-digest", **({"Authorization": f"Bearer {token}"} if token else {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read())
    except Exception as exc:
        return {"error": type(exc).__name__}
    runs = data.get("workflow_runs", [])
    live = [r for r in runs if r.get("name") == "zeus-live-clock"]
    ok = sum(1 for r in live if r.get("conclusion") == "success")
    last = runs[0] if runs else {}
    return {
        "runs_20": len(runs), "live_ticks": len(live), "live_ok": ok,
        "last_run": last.get("created_at"), "last_conclusion": last.get("conclusion"),
        "last_workflow": last.get("name"),
    }


def _profiles_section(now: float) -> dict:
    """Symbol profiles (blocklist, trail-only/universe extras), listing scan and
    automatic loss-guard candidates (Z AI 31.12)."""
    out: dict = {"blocked": [], "trail_only": [], "universe_extras": [], "auto_candidates": [], "listings": {}}
    try:
        raw = _json(MODELS / "zeus_symbol_profiles.json")
        for sym, row in (raw.get("symbols") or {}).items():
            if not isinstance(row, dict):
                continue
            prof = str(row.get("profile") or "")
            until = row.get("until")
            if prof == "blocked" and (until in (None, "", 0) or float(until) > now):
                out["blocked"].append({"symbol": sym, "until": until, "reason": str(row.get("reason") or "")[:80]})
            elif prof == "trail_only":
                out["trail_only"].append({"symbol": sym, "age_d": row.get("age_d"), "risk_scale": row.get("risk_scale")})
                if row.get("universe"):
                    out["universe_extras"].append(sym)
    except Exception:
        pass
    try:
        # by file path: symbol_profiles.py is stdlib-only, while importing the
        # astra_bot.decision package pulls heavy deps that the daily job lacks
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "astra_symbol_profiles", REPO / "astra_bot" / "decision" / "symbol_profiles.py")
        sp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sp)
        out["auto_candidates"] = sp.auto_block_candidates(now=now, trades_path=MODELS / "zeus_live_trades.jsonl")[:8]
    except Exception as exc:
        out["auto_candidates_error"] = type(exc).__name__
    scan = _json(MODELS / "zai_listing_scan.json")
    if scan:
        out["listings"] = {
            "generated_at": scan.get("generated_at"),
            "new_24h": [r.get("symbol") for r in (scan.get("new_24h") or [])][:8],
            "candidates": len(scan.get("candidates") or []),
            "active": scan.get("active_trail_only") or [],
            "rejected": scan.get("rejected") or {},
        }
    return out


def _file_sizes() -> list[dict]:
    out = []
    for p in MODELS.glob("*"):
        try:
            if p.is_file():
                out.append({"name": p.name, "mb": round(p.stat().st_size / 1_048_576, 2)})
        except OSError:
            continue
    out.sort(key=lambda d: -d["mb"])
    return out[:10]


def build() -> tuple[dict, str, list[str]]:
    now = time.time()
    trades = _load_trades()
    d1 = [t for t in trades if now - t["ts"] <= 86400]
    d7 = [t for t in trades if now - t["ts"] <= 7 * 86400]
    d30 = [t for t in trades if now - t["ts"] <= 30 * 86400]
    live = [t for t in trades if t.get("strategy") == "momentum_pulse"]
    perf = {"24h": _perf(d1), "7d": _perf(d7), "30d": _perf(d30), "pulse_live": _perf(live)}
    by_sym: dict[str, list] = defaultdict(list)
    for t in d7:
        by_sym[t["symbol"]].append(t)
    pairs = sorted(
        ({"symbol": s, **_perf(rs)} for s, rs in by_sym.items()),
        key=lambda p: p["net"],
    )
    sides = {sd: _perf([t for t in d7 if t["side"] == sd]) for sd in ("long", "short") if any(t["side"] == sd for t in d7)}
    equity = _json(MODELS / "zeus_live_equity.json")
    positions_raw = _json(MODELS / "zeus_live_positions.json")
    # file shape: {"positions": {"SYM|side": plan, ...}, "ts": ...}
    positions = positions_raw.get("positions") if isinstance(positions_raw, dict) and isinstance(
        positions_raw.get("positions"), dict) else positions_raw
    pos_list = []
    if isinstance(positions, dict):
        for key, p in positions.items():
            if not isinstance(p, dict):
                continue
            opened_ms = p.get("opened_at_ms")
            opened_s = float(opened_ms) / 1000 if opened_ms else float(p.get("ts") or now)
            try:
                entry_f = float(p.get("entry") or 0)
                init_f = float(p.get("initial_stop") or p.get("stop") or 0)
                stop_f = float(p.get("stop") or 0)
                risk = abs(entry_f - init_f)
                lock_r = round((stop_f - entry_f) / risk, 2) if p.get("side") == "long" and risk else (
                    round((entry_f - stop_f) / risk, 2) if risk else None)
            except (TypeError, ValueError):
                lock_r = None
            pos_list.append({
                "key": key, "symbol": p.get("symbol"), "side": p.get("side"),
                "entry": p.get("entry"), "stop": p.get("stop"), "initial_stop": p.get("initial_stop"),
                "be_moved": bool(p.get("be_moved")), "tp": p.get("tp"), "leverage": p.get("leverage"),
                "mfe_r": p.get("mfe_r"), "stop_lock_r": lock_r,
                "age_h": round((now - opened_s) / 3600, 1),
            })
    gates = _gate_counters(now)
    files = _file_sizes()
    actions = _actions_status()
    profiles = _profiles_section(now)
    journal_age_h = None
    jp = MODELS / "zeus_live_journal.jsonl"
    if jp.exists():
        journal_age_h = round((now - jp.stat().st_mtime) / 3600, 2)
    big = [f for f in files if f["mb"] >= 50]

    problems: list[str] = []
    if journal_age_h is None or journal_age_h > 2:
        problems.append(f"журнал не обновлялся {journal_age_h}ч — тик, вероятно, не работает")
    if actions.get("error"):
        problems.append(f"GitHub API недоступен ({actions['error']})")
    elif actions.get("live_ticks") and actions.get("live_ok", 0) < actions.get("live_ticks", 0):
        problems.append(f"live-clock: {actions['live_ticks'] - actions['live_ok']} неуспешных запусков из последних {actions['live_ticks']}")
    p7 = perf["7d"]
    if p7["n"] >= PF_ALERT_MIN_N and (p7["pf"] or 0) < PF_ALERT:
        problems.append(f"7д PF {p7['pf']} < {PF_ALERT} на n={p7['n']} — преимущество не воспроизводится")
    for pos in pos_list:
        if pos.get("stop") in (None, "", "0") and pos.get("initial_stop") in (None, "", "0"):
            problems.append(f"{pos['symbol']} {pos['side']}: нет защитного стопа")
    if big:
        problems.append("файлы ≥50 МБ: " + ", ".join(f"{b['name']} {b['mb']}" for b in big))
    rejects = sum(gates["rejects"].values())
    if rejects:
        problems.append(f"отклонённых входов за 24ч: {rejects} ({'; '.join(f'{k}×{v}' for k, v in gates['rejects'].items())})")

    digest = {
        "generated_at": datetime.now(MSK).isoformat(timespec="minutes"),
        "equity": equity, "perf": perf, "pairs_7d": pairs, "sides_7d": sides,
        "positions": pos_list, "gates_24h": gates, "files_top": files,
        "actions": actions, "journal_age_h": journal_age_h, "problems": problems,
        "symbol_profiles": profiles,
        "thresholds": {"pf_alert_7d": PF_ALERT, "pf_alert_min_n": PF_ALERT_MIN_N},
    }

    p1 = perf["24h"]
    lines = [
        "ASTRA BOT — ЕЖЕДНЕВНЫЙ АУДИТ (скрипт)",
        f"Дата: {datetime.now(MSK).strftime('%d.%m.%Y %H:%M')} МСК",
        "",
        "1. Техническое состояние: " + ("✅ ОК" if not problems else "⚠️ проблемы"),
        f"   equity {float(equity.get('equity') or equity.get('value') or 0):,.0f} USDT; журнал {journal_age_h}ч назад; "
        f"live-clock {actions.get('live_ok', '?')}/{actions.get('live_ticks', '?')} success (20 запусков)".replace(",", " "),
        f"2. PnL за сутки: n={p1['n']} нетто {_fmt_money(p1['net'])} (gross {_fmt_money(p1['gross'])}, комиссии {_fmt_money(p1['fees'])})",
        f"   7д: n={p7['n']} PF={p7['pf']} WR={p7['wr']} нетто {_fmt_money(p7['net'])} комиссии {_fmt_money(p7['fees'])} maxDD {_fmt_money(p7['max_dd'])}",
        f"   momentum_pulse (весь live): n={perf['pulse_live']['n']} PF={perf['pulse_live']['pf']} нетто {_fmt_money(perf['pulse_live']['net'])}",
        "3. Пары за 7д (худшие → лучшие):",
    ]
    for p in pairs[:8]:
        lines.append(f"   {p['symbol']:11} n={p['n']:2} PF={p['pf']} WR={p['wr']} нетто {_fmt_money(p['net'])}")
    if sides:
        lines.append("   стороны 7д: " + "; ".join(f"{k}: n={v['n']} PF={v['pf']} {_fmt_money(v['net'])}" for k, v in sides.items()))
    lines.append("8. Сопровождение: " + (", ".join(
        f"{p['symbol']} {p['side']} lev{p['leverage']} {'BE✓' if p['be_moved'] else 'BE—'} стоп={p['stop_lock_r']}R {p['age_h']}ч"
        for p in pos_list) or "позиций нет"))
    g = gates
    lines.append(
        "Гейты входа 24ч: входов {e}; скипы {s}; cooldowns {c}".format(
            e=g["entries"], s=json.dumps(g["arm_skip"], ensure_ascii=False), c=json.dumps(g["cooldown_set"], ensure_ascii=False)))
    bl = profiles["blocked"]
    lines.append("4/5. Пары: исключены временно: " + ("; ".join(
        f"{b['symbol']} (до {datetime.fromtimestamp(float(b['until']), MSK).strftime('%d.%m') if b['until'] else 'снятия'}, {b['reason'][:40]})" for b in bl) or "нет"))
    ac = [c for c in profiles["auto_candidates"] if c.get("would_block")]
    lines.append("   авто-кандидаты на исключение (14д, n≥6, ΣR≤−3): " + ("; ".join(
        f"{c['symbol']} n={c['n']} ΣR={c['sum_r']}" for c in ac) or "нет"))
    li = profiles["listings"]
    lines.append(f"6. Новые листинги 24ч: {', '.join(li.get('new_24h') or []) or 'нет'}; кандидатов (14–45д, ликвидные): {li.get('candidates', '?')}; "
                 f"в торговле без тейка: {', '.join(profiles['universe_extras']) or 'нет'}")
    lines.append("11. Файлы: " + "; ".join(f"{f['name']} {f['mb']}МБ" for f in files[:4]))
    lines.append(f"12. GitHub: последний запуск {actions.get('last_workflow')} → {actions.get('last_conclusion')}")
    lines.append("14. Риски: " + ("; ".join(problems) if problems else "автоматические пороги не сработали"))
    lines.append("")
    lines.append("Решения/изменения/план — добавляет Z AI (docs/ZAI_STATE.md).")
    return digest, "\n".join(lines), problems


def main() -> int:
    digest, text, _problems = build()
    DIGEST.parent.mkdir(parents=True, exist_ok=True)
    DIGEST.write_text(json.dumps(digest, ensure_ascii=False, indent=1), encoding="utf-8")
    if "--json" in sys.argv:
        print(json.dumps(digest, ensure_ascii=False, indent=1))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
