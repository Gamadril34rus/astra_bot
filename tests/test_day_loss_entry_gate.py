"""Owner 27.12: day-loss entry gate in run_arm_entries wiring.

VST disables the day/week performance halts, which also removed the only
intra-day loss circuit breaker — 17.11 bled -6.5k over 43 trades. The gate
skips ALL new entries once the day's closed pnl is at/under the floor;
open positions keep being managed (exits, stops, BE) — only fresh risk is
refused.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from astra_bot.decision.live_arm_wiring import _day_loss_gate_blocks


TRADES = Path("models/zeus_live_trades.jsonl")


def _write_trades(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )


def _exit_row(pnl: float, ts: float) -> dict:
    return {
        "event": "exit",
        "symbol": "BTC-USDT",
        "side": "long",
        "strategy": "momentum_pulse",
        "trade_id": f"momentum_pulse|BTC-USDT|long|{int(ts*1000)}",
        "pnl": pnl,
        "ts": ts,
    }


def test_gate_blocks_when_day_loss_at_floor(tmp_path, monkeypatch):
    trades = tmp_path / "trades.jsonl"
    # today's realized losses past the 5%-of-equity floor
    import time

    now = time.time()
    day_start = now - 3600  # same UTC day
    _write_trades(trades, [_exit_row(-4000.0, day_start)])
    monkeypatch.setattr(
        "astra_bot.decision.live_risk.TRADES_PATH", trades
    )
    reason = _day_loss_gate_blocks(Decimal("62000"))
    assert reason is not None and "day_loss_gate" in reason


def test_gate_passes_on_normal_day(tmp_path, monkeypatch):
    import time

    trades = tmp_path / "trades.jsonl"
    now = time.time()
    _write_trades(
        trades,
        [
            _exit_row(-1200.0, now - 7200),  # same day, under floor
            _exit_row(+800.0, now - 3600),
        ],
    )
    monkeypatch.setattr(
        "astra_bot.decision.live_risk.TRADES_PATH", trades
    )
    assert _day_loss_gate_blocks(Decimal("62000")) is None


def test_gate_absolute_floor_via_env(tmp_path, monkeypatch):
    import time

    monkeypatch.setenv("ZEUS_DAY_LOSS_GATE_USDT", "1000")
    trades = tmp_path / "trades.jsonl"
    now = time.time()
    _write_trades(trades, [_exit_row(-1500.0, now - 3600)])
    monkeypatch.setattr(
        "astra_bot.decision.live_risk.TRADES_PATH", trades
    )
    # equity=None (balance unreadable) — env floor must still bind
    reason = _day_loss_gate_blocks(None)
    assert reason is not None and "1000" in reason


def test_gate_off_without_equity_or_env(tmp_path, monkeypatch):
    import time

    monkeypatch.delenv("ZEUS_DAY_LOSS_GATE_USDT", raising=False)
    trades = tmp_path / "trades.jsonl"
    now = time.time()
    _write_trades(trades, [_exit_row(-1500.0, now - 3600)])
    monkeypatch.setattr(
        "astra_bot.decision.live_risk.TRADES_PATH", trades
    )
    # fail-open: no equity, no env floor → no gate
    assert _day_loss_gate_blocks(None) is None


def test_gate_ignores_yesterday_losses(tmp_path, monkeypatch):
    import time

    trades = tmp_path / "trades.jsonl"
    now = time.time()
    yesterday = now - 24 * 3600 - 3600
    _write_trades(
        trades,
        [
            _exit_row(-6000.0, yesterday),  # yesterday: must not count
            _exit_row(-500.0, now - 1800),  # today: under floor
        ],
    )
    monkeypatch.setattr(
        "astra_bot.decision.live_risk.TRADES_PATH", trades
    )
    assert _day_loss_gate_blocks(Decimal("62000")) is None
