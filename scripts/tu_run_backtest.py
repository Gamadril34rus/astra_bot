#!/usr/bin/env python3
"""tu_run_backtest.py — полный бэктест сценариев ТЗ §6/§7 на архиве свечей.

Для каждого сценария (A 30m+1h; B +4h; C +15m; D +BTC-фильтр) и каждой
выборки (development / validation / out_of_sample) прогоняет все 5
инструментов через TUBacktester с общим риск-состоянием портфеля, затем
считает метрики ТЗ §7.3. Результат: research_output/tu_backtest_full/
{summary.json, trades_<SCENARIO>_<SPLIT>.csv}.
"""
from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astra_bot.research.tu_backtest import (
    BacktestConfig, SYMBOLS, TUBacktester, compute_metrics,
)
from astra_bot.research.tu_candle_data import load_archive, split_periods
from astra_bot.research.tu_risk_engine import RiskState, TURiskEngine

OUT = Path("research_output/tu_backtest_full")
SCENARIOS = ("A", "B", "C", "D")


def sliced(prepared: dict, lo_ms: int, hi_ms: int) -> dict:
    out = {}
    for tf, data in prepared.items():
        mask = (data["open_time"] >= lo_ms) & (data["open_time"] <= hi_ms)
        out[tf] = {
            k: (v[mask] if hasattr(v, "shape") else v) for k, v in data.items()
        }
        out[tf]["frame"] = data["frame"]  # frame не используется в run_symbol
    return out


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    summary: dict[str, dict] = {}

    # периоды по 30m BTC (общая ось времени для всех символов)
    base30 = load_archive("BTC-USDT", "30m")
    splits = split_periods(base30)
    periods = {
        "development": (splits["development"]["open_time"].iloc[0],
                        splits["development"]["open_time"].iloc[-1]),
        "validation": (splits["validation"]["open_time"].iloc[0],
                       splits["validation"]["open_time"].iloc[-1]),
        "out_of_sample": (splits["out_of_sample"]["open_time"].iloc[0],
                          splits["out_of_sample"]["open_time"].iloc[-1]),
    }
    print("выборки (30m BTC):")
    for name, (lo, hi) in periods.items():
        print(f"  {name:15s} {lo} .. {hi} ({len(base30)} баров всего)")

    btc_prepared = TUBacktester(BacktestConfig()).prepare_symbol("BTC-USDT")

    for scenario in SCENARIOS:
        for split_name, (lo, hi) in periods.items():
            cfg = BacktestConfig(scenario=scenario, btc_filter=(scenario == "D"))
            bt = TUBacktester(cfg)
            risk = TURiskEngine()
            risk.state = RiskState(Decimal(str(cfg.initial_equity)),
                                   Decimal(str(cfg.initial_equity)))
            open_positions: dict = {}
            trades = []
            for symbol in SYMBOLS:
                prepared = (btc_prepared if symbol == "BTC-USDT"
                            else bt.prepare_symbol(symbol))
                lo_ms = int(lo.timestamp() * 1000)
                hi_ms = int(hi.timestamp() * 1000) + 1
                part = sliced(prepared, lo_ms, hi_ms)
                # тёплый старт: не срезаем историю ниже warmup
                if len(part["30m"]["open_time"]) <= cfg.warmup_bars:
                    continue
                symbol_trades = bt.run_symbol(symbol, part, btc_prepared, risk, open_positions)
                trades.extend(symbol_trades)
            metrics = compute_metrics(trades, cfg.initial_equity)
            summary[f"{scenario}:{split_name}"] = metrics
            frame_path = OUT / f"trades_{scenario}_{split_name}.csv"
            if trades:
                import pandas as pd
                pd.DataFrame([t.to_dict() for t in trades]).to_csv(frame_path, index=False)
            print(f"  {scenario}:{split_name}: trades={metrics.get('trades', 0)} "
                  f"WR={metrics.get('win_rate')} PF={metrics.get('profit_factor')} "
                  f"NetPnL={metrics.get('net_pnl')} DD={metrics.get('max_drawdown_pct')}")
            (OUT / "summary.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("готово ->", OUT / "summary.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
