#!/usr/bin/env python3
"""Z AI daily listing scan for ASTRA BOT (ТЗ §7 + owner 31.12: «новые листинги
торговать: без тейка, трейлить стоп; сильно убыточные убирать на время»).

Public BingX endpoints only (no keys):
  /openApi/swap/v2/quote/contracts  -> symbol, status, apiStateOpen, launchTime
  /openApi/swap/v2/quote/ticker     -> quoteVolume, bid/ask (spread)

Writes models/zeus_symbol_profiles.json (see astra_bot/decision/symbol_profiles.py):
  * recent listings (age in [MIN_AGE_D, MAX_AGE_D], liquid, tight spread, not
    blocked, not in the base feed) get profile "trail_only" + universe=true +
    risk_scale — at most MAX_ACTIVE such symbols at a time (most liquid first);
  * listing-sourced entries older than MAX_AGE_D revert to "default";
  * entries not sourced by this scan (Z AI manual blocks) are never touched.
Also writes models/zai_listing_scan.json and prints the Telegram section.
The tick reads the profile file; nothing here places orders.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
PROFILES = REPO / "models" / "zeus_symbol_profiles.json"
SCAN = REPO / "models" / "zai_listing_scan.json"
CONTRACTS_URL = "https://open-api.bingx.com/openApi/swap/v2/quote/contracts"
TICKER_URL = "https://open-api.bingx.com/openApi/swap/v2/quote/ticker"


def _env_float(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    return v if v == v else default


def params() -> dict[str, float]:
    return {
        "min_age_d": _env_float("ZAI_LISTING_MIN_AGE_D", 14.0),
        "max_age_d": _env_float("ZAI_LISTING_MAX_AGE_D", 45.0),
        "min_vol_usd": _env_float("ZAI_LISTING_MIN_VOL_USD", 8_000_000.0),
        "max_spread": _env_float("ZAI_LISTING_MAX_SPREAD", 0.003),
        "max_active": int(_env_float("ZAI_LISTING_MAX_ACTIVE", 2)),
        "risk_scale": _env_float("ZAI_LISTING_RISK_SCALE", 0.5),
        "new_hours": _env_float("ZAI_LISTING_NEW_HOURS", 24.0),
    }


def _f(v: Any) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.0
    return x if x == x else 0.0


def select_listings(
    contracts: list[dict],
    tickers: list[dict],
    *,
    now_ms: float,
    base_symbols: set[str],
    blocked: dict[str, str],
    p: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Pure classification. Returns {'new': [...], 'candidates': [...], 'rejected': {...}}.

    new:       USDT perps launched within new_hours (information only — the
               pulse strategy needs >= 60 closed 4h bars, so they are NOT traded yet);
    candidates: age in [min_age_d, max_age_d], quoteVolume >= min_vol_usd,
               spread <= max_spread, status open, not in base, not blocked —
               sorted by quoteVolume desc; the caller keeps at most max_active.
    """
    p = p or params()
    day_ms = 86_400_000.0
    quote: dict[str, dict] = {}
    for t in tickers or []:
        s = str(t.get("symbol") or "").upper()
        if s:
            quote[s] = t
    new: list[dict] = []
    candidates: list[dict] = []
    rejected: dict[str, int] = {}
    seen: set[str] = set()
    for c in contracts or []:
        sym = str(c.get("symbol") or "").upper()
        if not sym.endswith("-USDT") or sym in seen:
            continue
        seen.add(sym)
        launch = _f(c.get("launchTime"))
        if launch <= 0:
            continue
        age_d = (now_ms - launch) / day_ms
        tk = quote.get(sym, {})
        vol = _f(tk.get("quoteVolume"))
        bid, ask = _f(tk.get("bidPrice")), _f(tk.get("askPrice"))
        mid = (bid + ask) / 2 if bid > 0 and ask > 0 else 0.0
        spread = (ask - bid) / mid if mid > 0 else 1.0
        row = {"symbol": sym, "age_d": round(age_d, 1), "launch_ms": launch,
               "volume_usd": round(vol), "spread_pct": round(spread * 100, 3)}
        if age_d * 24 <= p["new_hours"]:
            new.append(row)
        if sym in base_symbols or sym in blocked:
            rejected["base_or_blocked"] = rejected.get("base_or_blocked", 0) + 1
            continue
        if age_d < p["min_age_d"]:
            rejected["too_young"] = rejected.get("too_young", 0) + 1
            continue
        if age_d > p["max_age_d"]:
            continue  # not a listing any more
        if str(c.get("status")) not in ("1", "1.0") or str(c.get("apiStateOpen")).lower() != "true":
            rejected["not_trading"] = rejected.get("not_trading", 0) + 1
            continue
        if vol < p["min_vol_usd"]:
            rejected["illiquid"] = rejected.get("illiquid", 0) + 1
            continue
        if spread > p["max_spread"]:
            rejected["wide_spread"] = rejected.get("wide_spread", 0) + 1
            continue
        candidates.append(row)
    candidates.sort(key=lambda r: -r["volume_usd"])
    new.sort(key=lambda r: -r["launch_ms"])
    return {"new": new, "candidates": candidates, "rejected": rejected}


def _base_symbols_ast() -> set[str]:
    """FEED_SYMBOLS parsed from source with ast — the daily job has no project
    dependencies installed, so importing astra_bot.decision (heavy __init__)
    is not an option there."""
    import ast

    src = (REPO / "astra_bot" / "decision" / "live_arm_feed.py").read_text(encoding="utf-8")
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(tgt, ast.Name) and tgt.id == "FEED_SYMBOLS" for tgt in node.targets
        ):
            return {str(s) for s in ast.literal_eval(node.value)}
    return set()


def _base_symbols() -> set[str]:
    try:
        from astra_bot.decision.live_arm_feed import FEED_SYMBOLS

        return set(FEED_SYMBOLS)
    except Exception:
        return _base_symbols_ast()


def _get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "astra-zai-listing"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read())


def _fmt_vol(v: float) -> str:
    return f"${v/1e6:,.1f}M".replace(",", " ")


def main() -> int:
    p = params()
    now_ms = time.time() * 1000
    try:
        base = _base_symbols()
    except Exception as exc:
        print(f"listing scan: feed symbols unavailable ({type(exc).__name__}) — profiles untouched")
        return 0
    try:
        contracts = _get_json(CONTRACTS_URL).get("data") or []
        tickers = _get_json(TICKER_URL).get("data") or []
    except Exception as exc:
        print(f"listing scan: BingX public API unavailable ({type(exc).__name__}) — profiles untouched")
        return 0

    try:
        raw = json.loads(PROFILES.read_text(encoding="utf-8")) if PROFILES.exists() else {}
    except Exception:
        raw = {}
    symbols: dict[str, dict] = dict(raw.get("symbols") or {}) if isinstance(raw, dict) else {}
    now = time.time()
    blocked = {s.upper(): str(r.get("reason") or "") for s, r in symbols.items()
               if isinstance(r, dict) and str(r.get("profile")) == "blocked"}

    res = select_listings(contracts, tickers, now_ms=now_ms, base_symbols=base, blocked=blocked, p=p)

    # 1) age out listing-sourced universe entries
    aged: list[str] = []
    for sym, row in symbols.items():
        if not isinstance(row, dict) or row.get("source") != "listing_scan":
            continue
        launch = _f(row.get("launch_ms"))
        if launch > 0 and (now_ms - launch) / 86_400_000.0 > p["max_age_d"]:
            row["profile"], row["universe"] = "default", False
            row["reason"] = f"listing aged out (> {int(p['max_age_d'])}d) {time.strftime('%Y-%m-%d', time.gmtime(now))}"
            aged.append(sym)

    # 2) add most-liquid candidates while below max_active
    active = [s for s, r in symbols.items() if isinstance(r, dict) and r.get("universe") and r.get("source") == "listing_scan"]
    added: list[dict] = []
    for cand in res["candidates"]:
        sym = cand["symbol"]
        if sym in symbols and isinstance(symbols[sym], dict) and symbols[sym].get("source") != "listing_scan":
            continue  # manual entry wins
        if sym in active:
            symbols[sym]["volume_usd"] = cand["volume_usd"]
            symbols[sym]["age_d"] = cand["age_d"]
            continue
        if len(active) >= int(p["max_active"]):
            break
        symbols[sym] = {
            "profile": "trail_only",
            "since": now,
            "until": None,
            "reason": f"listing {time.strftime('%Y-%m-%d', time.gmtime(cand['launch_ms']/1000))}, "
                      f"age {cand['age_d']}d, vol {_fmt_vol(cand['volume_usd'])}, spread {cand['spread_pct']}%",
            "universe": True,
            "risk_scale": p["risk_scale"],
            "source": "listing_scan",
            "launch_ms": cand["launch_ms"],
            "volume_usd": cand["volume_usd"],
            "age_d": cand["age_d"],
        }
        active.append(sym)
        added.append(cand)

    out = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
           "params": p, "new_24h": res["new"], "candidates": res["candidates"][:8],
           "rejected": res["rejected"], "aged_out": aged, "added": added,
           "active_trail_only": sorted(active)}
    PROFILES.parent.mkdir(parents=True, exist_ok=True)
    PROFILES.write_text(json.dumps({"updated": out["generated_at"], "symbols": symbols}, ensure_ascii=False, indent=1), encoding="utf-8")
    SCAN.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = ["Новые листинги BingX (USDT-перпы):"]
    if res["new"]:
        for r in res["new"][:6]:
            lines.append(f"   {r['symbol']:14} возраст {r['age_d']:>4.1f}д  объём {_fmt_vol(r['volume_usd']):>9}  спред {r['spread_pct']}%")
        lines.append("   (в торговлю не берутся, пока не будет ≥ 14 дней истории для 4h-режима)")
    else:
        lines.append("   за последние 24 ч — нет")
    lines.append(f"Недавние листинги в торговле (без тейка, трейл стопа, риск ×{p['risk_scale']}): "
                 + (", ".join(f"{s} ({symbols[s].get('age_d')}д)" for s in sorted(active)) or "нет"))
    if added:
        lines.append("Добавлены сегодня: " + ", ".join(f"{a['symbol']} ({a['age_d']}д, {_fmt_vol(a['volume_usd'])})" for a in added))
    if aged:
        lines.append(f"Возвращены к обычному профилю (возраст > {int(p['max_age_d'])}д): " + ", ".join(aged))
    if res["rejected"]:
        lines.append("Отсеяно: " + ", ".join(f"{k} {v}" for k, v in sorted(res["rejected"].items())))
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
