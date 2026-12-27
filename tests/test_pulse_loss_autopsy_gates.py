"""Owner 27.12 loss autopsy gates: RSI 60/38, climax volume cap, long-only.

Over 45 live momentum_pulse trades (15-27.12) the soft live gates
(RSI 55/45, no volume cap) let through three measurable loss clusters:
longs with RSI < 60 (2/17 winners, -10461 USDT), climax-volume breakouts
volume_ratio > 3 (0/5, -4564 USDT) and the whole BEAR side (2/12, -7448
USDT). These tests pin the restored gates so a config drift like the
15.12 one cannot silently reopen them.
"""
from __future__ import annotations

from astra_bot.decision import live_arm_feed
from astra_bot.strategies.momentum_pulse import detect_pulse

from tests.test_momentum_pulse import (
    _bar,
    _flat_noise_1h,
    _trend_down_4h,
    _trend_up_4h,
)


def _breakout_up_1h_volume(mult: float):
    """Flat range, then a 12-bar-high breakout on mult x SMA20 volume."""
    bars = _flat_noise_1h()
    hi_ref = max(b.high for b in bars[-13:-1])
    bars.append(
        _bar(len(bars) * 3_600_000, 100.0, hi_ref + 3.0, 99.0, hi_ref + 2.5, 1000.0 * mult)
    )
    return bars, hi_ref

def test_climax_volume_breakout_blocked():
    # 0/5 such entries were winners live; vol_ratio 3.5 > PULSE_VOL_CAP 3.0
    bars, _ = _breakout_up_1h_volume(3.5)
    assert bars[-1].quote_volume / 1000.0 == 3.5
    sig = detect_pulse("BTC-USDT", _trend_up_4h(), bars)
    assert sig is None

def test_strong_but_not_climactic_breakout_still_allowed():
    # vol_ratio 2.0 stays inside the cap
    bars, _ = _breakout_up_1h_volume(2.0)
    sig = detect_pulse("BTC-USDT", _trend_up_4h(), bars)
    assert sig is not None and sig.side == "long"

def test_volume_cap_disableable(monkeypatch):
    monkeypatch.setenv("PULSE_VOL_CAP", "0")
    bars, _ = _breakout_up_1h_volume(3.5)
    sig = detect_pulse("BTC-USDT", _trend_up_4h(), bars)
    assert sig is not None

def test_marginal_rsi_long_blocked():
    # 2/17 winners with RSI 55-60 live: a long decline leaves RSI(14)
    # ~53 even on a genuine 12-bar-high breakout -> below the 60 floor
    bars = []
    price = 100.0
    for i in range(45):
        bars.append(
            _bar(i * 3_600_000, price, price + 0.4, price - 0.9, price - 0.5, 1000.0)
        )
        price -= 0.5
    hi_ref = max(b.high for b in bars[-13:-1])
    bars.append(
        _bar(45 * 3_600_000, price, hi_ref + 1.2, price - 0.2, hi_ref + 0.6, 2000.0)
    )
    sig = detect_pulse("BTC-USDT", _trend_up_4h(), bars)
    assert sig is None  # breakout with exhausted RSI: no entry

def test_short_rsi_gate_38():
    # short breakouts with RSI 38-45 were part of the -5817 USDT short
    # cluster; only deeply oversold breaks (RSI < 38) may arm now
    bars = _flat_noise_1h(base=100.0)
    # steep recent decline pulls RSI(14) well down
    for i in range(len(bars) - 10, len(bars) - 1):
        bars[i] = _bar(i * 3_600_000, 100.0, 100.3, 98.8, 99.0 - (i % 3) * 0.3, 1000.0)
    lo_ref = min(b.low for b in bars[-13:-1])
    bars.append(
        _bar(len(bars) * 3_600_000, 98.5, 99.0, lo_ref - 3.0, lo_ref - 2.5, 2000.0)
    )
    sig = detect_pulse("ETH-USDT", _trend_down_4h(), bars)
    # either blocked by the 38 floor or armed deeply oversold; never armed
    # in the 38-45 dead band
    if sig is not None:
        assert sig.side == "short"
        assert sig.rsi is not None and sig.rsi < 38.0

def test_pulse_long_only_skips_short_rows(monkeypatch, tmp_path):
    import asyncio
    import os

    # a symbol the local plan book cannot hold open (plan reconciliation
    # skips symbols present in models/zeus_live_positions.json).
    # produce_pending appends scan summaries to models/zeus_live_journal.jsonl
    # RELATIVE to the cwd: chdir into tmp so CI runs never pollute the live
    # journal with TESTUSDT rows (seen 27.12: five stray arm_scan_summary
    # entries committed by the Quality gates run).
    row = {
        "signal_id": "momentum_pulse|TESTUSDT-USDT|short|1",
        "symbol": "TESTUSDT-USDT",
        "side": "short",
    }
    monkeypatch.setattr(live_arm_feed, "scan_symbol", _fake_scan(row))
    monkeypatch.setattr(live_arm_feed, "write_pending", lambda rows, path=None: None)
    monkeypatch.chdir(tmp_path)

    class _Client:
        pass

    def _run(flag_value):
        if flag_value is None:
            os.environ.pop("PULSE_LONG_ONLY", None)
        else:
            os.environ["PULSE_LONG_ONLY"] = flag_value
        try:
            return asyncio.run(
                live_arm_feed.produce_pending(
                    _Client(), ["TESTUSDT-USDT"],
                    path=tmp_path / "pending.jsonl", seen_ids=set(),
                )
            )
        finally:
            os.environ.pop("PULSE_LONG_ONLY", None)

    assert _run(None) == [row]  # switch off by default: short row stays
    assert _run("1") == []      # PULSE_LONG_ONLY=1: short row filtered
    assert _run("0") == [row]   # explicit off

def _fake_scan(row):
    async def scan(client, symbol, strategy=None):
        return dict(row) if symbol == row["symbol"] else None

    return scan

def test_pulse_long_only_journal_reason(monkeypatch, tmp_path):
    """The skip must be visible in arm_scan_summary outcomes."""
    import asyncio

    row = {
        "signal_id": "momentum_pulse|TESTUSDT2-USDT|short|2",
        "symbol": "TESTUSDT2-USDT",
        "side": "short",
    }
    monkeypatch.setattr(live_arm_feed, "scan_symbol", _fake_scan(row))
    monkeypatch.setattr(live_arm_feed, "write_pending", lambda rows, path=None: None)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PULSE_LONG_ONLY", "1")
    events = []

    def _journal(event, path=None):
        events.append(event)

    import astra_bot.decision.live_arm_wiring as wiring

    monkeypatch.setattr(wiring, "append_journal", _journal)

    class _Client:
        pass

    asyncio.run(
        live_arm_feed.produce_pending(
            _Client(), ["TESTUSDT2-USDT"], path=tmp_path / "p.jsonl", seen_ids=set(),
        )
    )
    summary = [e for e in events if e.get("event") == "arm_scan_summary"]
    assert summary and summary[-1]["outcomes"].get("TESTUSDT2-USDT") == "long_only_skip"

def test_climax_blocked_even_with_volume_floor_off(monkeypatch):
    """Live workflow runs PULSE_VOL_MULT=0 (owner v3.1): the volume FLOOR
    is off, but the climax CAP (PULSE_VOL_CAP=3) must still fire — the
    DOGE 20.12 entry (vol_ratio 4.79, -1274 USDT) passed exactly this way."""
    monkeypatch.setenv("PULSE_VOL_MULT", "0")
    bars, _ = _breakout_up_1h_volume(4.8)
    sig = detect_pulse("DOGE-USDT", _trend_up_4h(), bars)
    assert sig is None  # climax cap fires without the volume floor

def test_climax_cap_uses_own_env_not_vol_mult(monkeypatch):
    """PULSE_VOL_CAP=0 must disable ONLY the cap, not resurrect signals
    blocked by the floor."""
    monkeypatch.setenv("PULSE_VOL_MULT", "0")
    monkeypatch.setenv("PULSE_VOL_CAP", "0")
    bars, _ = _breakout_up_1h_volume(4.8)
    sig = detect_pulse("DOGE-USDT", _trend_up_4h(), bars)
    assert sig is not None and sig.side == "long"
