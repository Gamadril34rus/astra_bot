#!/usr/bin/env python3
"""tu_capture_round.py — one ad-hoc reference capture round of Traders Union.

Allowed public access only, no protection bypass (same method as the
2026-12-10 archive):
  1. GET https://tradersunion.com/currencies/forecast/<slug>/signals/
     with a plain browser User-Agent; extract window.allAnalysis (all 7
     timeframes: values + statuses for 12 MA and 13 indicators) and
     window.quote (provider refresh label).
  2. GET the page's own public informer API
     quotes.tradersunion.com/api/v3/informer/technical-analysis/detailed/
     (the endpoint the page itself polls; no auth) and cross-check
     ticker_id + allAnalysis equality.
  3. Co-capture the latest closed BingX USDT-M candles for every timeframe
     so the record carries the OHLC needed for alignment and calibration.

Every record is marked alignment_unverified=true because TU does not
publish the exact candle a snapshot was computed on; the desync journal
must resolve alignment from the round context (see docs/TU_TIME_SYNC.md).

Output: <out-dir>/round_<label>_<ts>.jsonl (one line per symbol) plus
raw_all_analysis/<symbol>.json and raw_api/<symbol>.json for audit.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
TU_PAGE = "https://tradersunion.com/currencies/forecast/{slug}/signals/"
TU_API = ("https://quotes.tradersunion.com/api/v3/informer/"
          "technical-analysis/detailed/?symbol={slug}")
BINGX_KLINES = "https://open-api.bingx.com/openApi/swap/v2/quote/klines"

SYMBOLS = {
    "BTC_USD": "btc-usd",
    "ETH_USD": "ethusd",
    "SOL_USD": "solana",
    "HYPE_USD": "hype-usd",
    "INJ_USD": "inj-usd",
}
# slug информер-API может отличаться от слага страницы (ETH: страница ethusd,
# API принимает eth-usd; ethusd в API теперь 404)
API_SLUGS = {
    "BTC_USD": "btc-usd", "ETH_USD": "eth-usd", "SOL_USD": "solana",
    "HYPE_USD": "hype-usd", "INJ_USD": "inj-usd",
}
BINGX_MAP = {
    "BTC_USD": "BTC-USDT", "ETH_USD": "ETH-USDT", "SOL_USD": "SOL-USDT",
    "HYPE_USD": "HYPE-USDT", "INJ_USD": "INJ-USDT",
}
TF_TU_TO_BINGX = {"m5": "5m", "m15": "15m", "m30": "30m", "h1": "1h",
                  "h4": "4h", "d1": "1d", "w1": "1w"}


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def curl_json(url: str, timeout: float = 45.0):
    cmd = ["curl", "-s", "--max-time", str(timeout), "--compressed",
           "-A", UA, "-H", "Accept: application/json,text/html;q=0.9,*/*;q=0.8",
           url]
    result = subprocess.run(cmd, capture_output=True)
    if result.returncode != 0:
        return None
    try:
        return json.loads(result.stdout.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        return None


def extract_all_analysis(html: str):
    idx = html.find("window.allAnalysis")
    if idx < 0:
        return None
    start = html.find("=", idx) + 1
    try:
        data, _end = json.JSONDecoder().raw_decode(html[start:].lstrip())
        return data
    except json.JSONDecodeError:
        return None


def normalise_all_analysis(data: dict) -> dict:
    """Привести свежий формат страницы к схеме архива 2026-12-10.

    С 2026-12-12 allAnalysis[tf] содержит список: 12 MA внутри элемента
    type="moving_average".values[].{sma,ema}, 13 индикаторов — элементы с
    value/direction; агрегаты в ключах ma/ta. Архивная схема: moving_averages
    {ma{N}_{sma|ema}: {value,forecast,direction}}, indicators {key: {...}},
    aggregates {ma,ta}. Нормализованная версия сохраняется рядом с сырой.
    """
    if not isinstance(data, dict):
        return data
    indicators = data.get("indicators")
    if isinstance(indicators, dict) and data.get("moving_averages"):
        return data  # уже архивная схема
    out = {
        "forecast": data.get("forecast"),
        "direction": data.get("direction"),
        "aggregates": {"ma": data.get("ma"), "ta": data.get("ta")},
        "moving_averages": {},
        "indicators": {},
    }
    for element in indicators or []:
        if not isinstance(element, dict):
            continue
        etype = element.get("type")
        if etype == "moving_average":
            for item in element.get("values") or []:
                period = item.get("period")  # ma5, ma10...
                for method in ("sma", "ema"):
                    entry = item.get(method)
                    if isinstance(entry, dict):
                        out["moving_averages"][f"{period}_{method}"] = {
                            "value": entry.get("value"),
                            "forecast": entry.get("forecast"),
                            "direction": entry.get("direction"),
                        }
        elif etype:
            out["indicators"][etype] = {
                "value": element.get("value"),
                "forecast": element.get("forecast"),
                "direction": element.get("direction"),
            }
    return out


def extract_window_quote(html: str):
    match = re.search(r"window\.quote\s*=\s*(\{.*?\});\s*\n", html, re.S) \
        or re.search(r"window\.quote\s*=\s*(\{.*?\})\s*;", html, re.S)
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return None


def fetch_bingx_snapshot(symbol: str) -> dict[str, list[dict]]:
    """Last closed candles per BingX timeframe for alignment work."""
    out: dict[str, list[dict]] = {}
    for tf_key, interval in TF_TU_TO_BINGX.items():
        url = (f"{BINGX_KLINES}?symbol={symbol}&interval={interval}&limit=4")
        payload = curl_json(url, timeout=20.0)
        bars = (payload or {}).get("data") or []
        rows = []
        for bar in bars:
            rows.append({
                "open_time": int(bar["time"]),
                "open": bar.get("open"), "high": bar.get("high"),
                "low": bar.get("low"), "close": bar.get("close"),
                "volume": bar.get("volume"),
            })
        out[tf_key] = rows
        time.sleep(0.25)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True, help="round label, e.g. R1")
    parser.add_argument("--out-dir", default="data/tu_snapshots")
    parser.add_argument("--symbols", default=",".join(SYMBOLS))
    parser.add_argument("--skip-bingx", action="store_true")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "raw_all_analysis").mkdir(exist_ok=True)
    (out_dir / "raw_api").mkdir(exist_ok=True)

    records = []
    for symbol in [s.strip() for s in args.symbols.split(",") if s.strip()]:
        slug = SYMBOLS[symbol]
        api_slug = API_SLUGS[symbol]
        started = utcnow()
        cmd = ["curl", "-s", "--max-time", "45", "--compressed", "-A", UA,
               "-H", "Accept: text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
               "-H", "Accept-Language: en-US,en;q=0.9", TU_PAGE.format(slug=slug)]
        result = subprocess.run(cmd, capture_output=True)
        html = result.stdout.decode("utf-8", "replace")
        all_analysis = extract_all_analysis(html)
        quote = extract_window_quote(html)
        api = curl_json(TU_API.format(slug=api_slug))

        page_ok = all_analysis is not None
        api_ok = isinstance(api, dict) and api.get("data") is not None
        ticker_page = (quote or {}).get("ticker_id")
        ticker_api = (api or {}).get("data", {}).get("ticker_id") if api_ok else None
        node_identical = None
        if page_ok and api_ok:
            node_identical = bool(all_analysis == api.get("data"))

        record = {
            "capture_schema": "tu_reference_round_v1",
            "round": args.label,
            "symbol": symbol,
            "source_symbol": slug,
            "api_symbol": api_slug,
            "bingx_symbol": BINGX_MAP[symbol],
            "captured_at_utc": started,
            "completed_at_utc": utcnow(),
            "source_url": TU_PAGE.format(slug=slug),
            "api_url": TU_API.format(slug=api_slug),
            "capture_method": "public_page_curl + page_own_public_api + bingx public klines; no protection bypass",
            "page_ok": page_ok,
            "api_ok": api_ok,
            "ticker_id_page": ticker_page,
            "ticker_id_api": ticker_api,
            "api_node_identical": node_identical,
            "api_node_note": None if node_identical is not False else
                "API node is one refresh tick ahead of the server-rendered page HTML; both stored",
            "quote": quote,
            "all_analysis": all_analysis,
            "all_analysis_normalised": (
                {tf: normalise_all_analysis(tf_data)
                 for tf, tf_data in all_analysis.items()}
                if isinstance(all_analysis, dict) else None),
            "alignment_unverified": True,
            "alignment_note": "TU does not publish the candle-close time; resolve alignment via the desync journal",
            "quality": "ok" if (page_ok and api_ok) else ("page_only" if page_ok else "failed"),
        }
        if page_ok and api_ok and not node_identical:
            record["api_data"] = api.get("data")
        if not args.skip_bingx:
            record["bingx_candles"] = fetch_bingx_snapshot(BINGX_MAP[symbol])
        records.append(record)

        if page_ok:
            (out_dir / "raw_all_analysis" / f"{symbol}.json").write_text(
                json.dumps(all_analysis, ensure_ascii=False, indent=1), encoding="utf-8")
        if api_ok:
            (out_dir / "raw_api" / f"{symbol}.json").write_text(
                json.dumps(api, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{symbol}: page_ok={page_ok} api_ok={api_ok} "
              f"api_node_identical={node_identical} quality={record['quality']}")
        time.sleep(1.0)

    path = out_dir / f"round_{args.label}_{stamp}.jsonl"
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    ok = sum(1 for r in records if r["quality"] == "ok")
    print(f"round {args.label}: {ok}/{len(records)} ok -> {path}")
    return 0 if records else 1


if __name__ == "__main__":
    sys.exit(main())
