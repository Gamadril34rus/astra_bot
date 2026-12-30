#!/usr/bin/env python3
"""Ежедневная проверка здоровья бота ASTRA (владелец 27.12, расширена 27.12 v2,
перевод сообщений на русский — владелец 30.12).

Проверяет закоммиченный live-стейт прямо из репозитория:
  1. zeus_live_journal.jsonl свежий (живой тик дописан не позже 2 ч назад)
  2. запуски zeus-live-clock в Actions продолжают быть успешными
     (GitHub API, для публичного репо токен не нужен; GITHUB_TOKEN при наличии)
  3. здоровье гейтов: шорт-кандидаты в pending (информационно; PULSE_LONG_ONLY
     снят 30.12 — шорты снова разрешены)
  4. новые закрытые сделки с прошлого дня: чистый PnL по дням
  5. производительность v2 (владелец 27.12): скользящий 7-дневный PF/WR
     momentum_pulse, максимальная просадка кумулятивной кривой, состояние
     day-loss гейта и тревога деградации при 7d PF < 0.9 на n >= 10.
Код выхода 1 + файл отчёта при любой проблеме. Запускается из любого cwd с
чек-аутом репо; пишет research_data/daily_health_report.json.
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

# Пороги деградации (владелец 27.12): валидированный 2.6y сим даёт PF 1.16;
# живые лонги 16-27.12 показали PF 1.28. 7d PF ниже 0.9 на n>=10 закрытых
# сделок означает, что преимущество не воспроизводится — разбираться до
# масштабирования. Один плохой день — шум; плохая НЕДЕЛЯ — сигнал.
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
    """(profit factor, win rate, n) по закрытым сделкам с pnl."""
    pnls = [t.get("pnl") or 0.0 for t in trades]
    if not pnls:
        return None, 0.0, 0
    gw = sum(p for p in pnls if p > 0)
    gl = abs(sum(p for p in pnls if p <= 0))
    pf = (gw / gl) if gl > 0 else None  # None = убытков нет (PF бесконечен)
    wr = len([p for p in pnls if p > 0]) / len(pnls)
    return pf, wr, len(pnls)


def main() -> int:
    now = time.time()
    problems: list[str] = []
    info: dict = {"utc": datetime.now(UTC).isoformat()}

    # --- 1. свежесть журнала ---
    rows = _read_jsonl(JOURNAL)
    last_ts = max((r.get("ts") or 0) for r in rows) if rows else 0
    age_h = (now - last_ts) / 3600 if last_ts else float("inf")
    info["journal_age_h"] = round(age_h, 2) if age_h != float("inf") else None
    if age_h > STALE_H / 3600:
        problems.append(
            f"журнал не обновляется: последняя запись {age_h:.1f} ч назад"
            " (живой тик ожидается каждые ~10 мин)"
        )

    # --- 2. свежие запуски проходят ---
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
            problems.append(
                f"{len(fails)}/5 последних запусков zeus-live-clock упали"
                " с ошибкой"
            )
        if not clock:
            problems.append(
                "свежих запусков zeus-live-clock не нашлось"
                " (внешний cron не работает?)"
            )
    except Exception as exc:
        info["runs_api_error"] = f"{type(exc).__name__}: {exc}"
        problems.append(
            f"не удалось запросить запуски Actions: {type(exc).__name__}"
        )

    # --- 3. здоровье гейтов (информационно с 30.12: PULSE_LONG_ONLY снят) ---
    shorts_armed = 0
    pending = _read_jsonl(REPO / "models" / "zeus_arm_pending.jsonl")
    for p in pending:
        if str(p.get("side") or "").lower() == "short":
            shorts_armed += 1
    info["short_rows_in_pending"] = shorts_armed

    # --- 4. сделки с прошлого дня ---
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
    # тревога только на тяжёлый день просадки; одиночный красный день — шум рынка
    if total < -3000:
        problems.append(
            f"PnL за 24 ч {total:+.0f} USDT < −3000 (тревога просадки)"
        )

    # --- 5. производительность v2 (владелец 27.12) ---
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
            f"PF за 7 дней {pf:.2f} < {PF_ALERT} при n={n} сделках —"
            " преимущество стратегии деградировало, нужен разбор до"
            " масштабирования"
        )
    # строки partial_fill — это уже реализованный на бирже PnL, который входит
    # в суммы position_history у exit-строк; не включаем их в PF, чтобы не
    # задваивать (income-лента и exit-строки описывают одни и те же сделки).
    # Kill-state: оставшийся файл halt старше 24 ч без живой причины halt —
    # устарел (это был артефакт 08.11 до pulse-эры) — помечаем, чтобы будущий
    # переход на mainnet не унаследовал необъяснимый halt.
    if KILL_STATE.exists():
        try:
            ks = json.loads(KILL_STATE.read_text(encoding="utf-8"))
            info["kill_state"] = ks
            ks_age_h = (now - float(ks.get("ts") or 0)) / 3600
            if ks.get("halted") and ks_age_h > 24:
                problems.append(
                    f"kill_switch_state.json держит halt уже {ks_age_h:.0f} ч —"
                    " устаревший halt блокирует входы?"
                )
        except Exception:
            problems.append("kill_switch_state.json не читается")

    # максимальная просадка кривой эквити (все эпохи, кумулятивный PnL)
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
    # эквити из live-стейта
    try:
        info["equity"] = json.loads(EQUITY.read_text(encoding="utf-8")).get("equity")
    except Exception:
        info["equity"] = None

    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(json.dumps({"info": info, "problems": problems},
                                 ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False, indent=2))
    if problems:
        print("\nПРОБЛЕМЫ:")
        for p in problems:
            print(" -", p)
        return 1
    print("\nВСЁ В ПОРЯДКЕ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
