"""Run the research-only mechanics harness on checked-in BingX archives.

Requires an external signal CSV; this command never generates TU signals.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from astra_bot.research.tu_backtest_csv import (
    load_bingx_15m_csv,
    load_funding_csv,
    load_signal_csv,
)
from astra_bot.research.tu_backtest_engine import BacktestConfig, simulate


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signals-csv", type=Path, required=True)
    parser.add_argument("--archive-dir", type=Path, default=Path("data/bingx_usdm"))
    parser.add_argument("--funding-csv", type=Path, default=Path("data/bingx_usdm/funding/funding_rates.csv"))
    parser.add_argument("--output", type=Path, default=Path("reports/tu_research_proxy.json"))
    parser.add_argument("--symbols", nargs="+", default=["BTCUSDT", "ETHUSDT", "SOLUSDT", "HYPEUSDT", "INJUSDT"])
    parser.add_argument("--stop-pct", type=float, required=True)
    parser.add_argument("--take-profit-pct", type=float, required=True)
    parser.add_argument("--fee-rate", type=float, default=0.0005)
    parser.add_argument("--slippage-rate", type=float, default=0.0)
    parser.add_argument("--max-hold-bars", type=int, default=36)
    args = parser.parse_args()

    config = BacktestConfig(
        stop_pct=args.stop_pct,
        take_profit_pct=args.take_profit_pct,
        fee_rate=args.fee_rate,
        slippage_rate=args.slippage_rate,
        max_hold_ms=args.max_hold_bars * 15 * 60 * 1000,
    )
    funding_path = args.funding_csv
    results = {
        "research_only": True,
        "signals_source": str(args.signals_csv),
        "trading_enabled": False,
        "symbols": {},
    }
    for symbol in args.symbols:
        candles = load_bingx_15m_csv(args.archive_dir / f"{symbol}_15m.csv")
        funding = load_funding_csv(funding_path, symbol)
        signals = load_signal_csv(args.signals_csv, symbol)
        results["symbols"][symbol] = simulate(candles, signals, funding, config)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
    print(json.dumps({
        symbol: {
            "trades": report["trade_count"],
            "rejected_unverified": report["signals_rejected_unverified"],
            "win_rate": report["win_rate"],
            "profit_factor": report["profit_factor"],
            "max_drawdown_fraction": report["max_drawdown_fraction"],
        }
        for symbol, report in results["symbols"].items()
    }, indent=2))
    print(f"Research report: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
