"""Z AI 31.12 — symbol profiles: blocklist + auto loss guard, trail-only entries,
dynamic universe, listing scan selection."""
from __future__ import annotations

import asyncio
import json
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from astra_bot.decision import symbol_profiles as sp
from astra_bot.decision.live_arm_feed import FEED_SYMBOLS, feed_symbols
from astra_bot.decision.live_arm_wiring import run_arm_entries
from astra_bot.decision.live_broker import LiveBroker


def _write_profiles(tmp_path: Path, symbols: dict) -> Path:
    path = tmp_path / "models" / "zeus_symbol_profiles.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"updated": "t", "symbols": symbols}), encoding="utf-8")
    return path


def test_blocked_until_aware(tmp_path: Path) -> None:
    now = 1_700_000_000.0
    path = _write_profiles(tmp_path, {
        "ETH-USDT": {"profile": "blocked", "until": now + 3600, "reason": "PF 0.3"},
        "SOL-USDT": {"profile": "blocked", "until": now - 10, "reason": "old"},
        "XRP-USDT": {"profile": "blocked", "until": None, "reason": "manual"},
        "NEAR-USDT": {"profile": "trail_only", "universe": True, "risk_scale": 0.5},
    })
    assert sp.is_blocked("eth-usdt", now=now, path=path) == (True, "PF 0.3")  # case-insensitive
    assert sp.is_blocked("SOL-USDT", now=now, path=path)[0] is False, "expired block must release"
    assert sp.is_blocked("XRP-USDT", now=now, path=path)[0] is True, "until=None = until lifted by hand"
    assert sp.is_blocked("BTC-USDT", now=now, path=path) == (False, None)
    assert sp.is_trail_only("NEAR-USDT", path=path) is True
    assert sp.is_trail_only("ETH-USDT", path=path) is False
    assert sp.universe_extras(path, now=now) == ["NEAR-USDT"]
    assert sp.risk_scale("NEAR-USDT", path=path) == Decimal("0.5")
    assert sp.risk_scale("ETH-USDT", path=path) == Decimal("1")
    assert sp.risk_scale("nope", path=tmp_path / "missing.json") == Decimal("1")
    # risk_scale out of (0, 1] is ignored (never scale risk UP through profiles)
    bad = _write_profiles(tmp_path, {"A-USDT": {"profile": "trail_only", "risk_scale": 1.7}})
    assert sp.risk_scale("A-USDT", path=bad) == Decimal("1")
    # unreadable file → everything default
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert sp.is_blocked("ETH-USDT", path=broken)[0] is False
    assert sp.universe_extras(broken) == []


def _trades(path: Path, rows: list[tuple[float, str, float]]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for ts, sym, r in rows:
            f.write(json.dumps({"event": "exit", "symbol": sym, "r_multiple": r, "ts": ts, "pnl": r * 600}) + "\n")
        f.write(json.dumps({"event": "exit", "symbol": "ETH-USDT", "exit_reason": "income"}) + "\n")  # ignored


def test_auto_loss_block_thresholds(tmp_path: Path, monkeypatch) -> None:
    for k in ("ZEUS_SYMBOL_AUTOBLOCK_MIN_N", "ZEUS_SYMBOL_AUTOBLOCK_SUM_R",
              "ZEUS_SYMBOL_AUTOBLOCK_WINDOW_D", "ZEUS_SYMBOL_AUTOBLOCK_DAYS"):
        monkeypatch.delenv(k, raising=False)
    now = 1_700_000_000.0
    path = tmp_path / "trades.jsonl"
    # 6 losers inside 14d, sum -4.2R, last exit 1h ago → blocked for 7d
    _trades(path, [(now - 86400 * i, "ETH-USDT", -0.7) for i in range(1, 7)])
    blocked, reason = sp.auto_loss_block("ETH-USDT", trades_path=path, now=now)
    assert blocked and "n=6" in reason and reason.startswith("auto_loss_block")
    # same history, but 8 days after the last exit → released
    assert sp.auto_loss_block("ETH-USDT", trades_path=path, now=now + 8 * 86400)[0] is False
    # only 5 trades in window (6th is 20d old) → below min_n
    _trades(path, [(now - 86400 * i, "ETH-USDT", -0.7) for i in (1, 2, 3, 4, 5, 20)])
    assert sp.auto_loss_block("ETH-USDT", trades_path=path, now=now)[0] is False
    # 6 trades but sum -2.1R > -3.0 → not blocked
    _trades(path, [(now - 3600 * i, "SOL-USDT", -0.35) for i in range(1, 7)])
    assert sp.auto_loss_block("SOL-USDT", trades_path=path, now=now)[0] is False
    # env off
    monkeypatch.setenv("ZEUS_SYMBOL_AUTOBLOCK_MIN_N", "0")
    _trades(path, [(now - 3600 * i, "ETH-USDT", -0.9) for i in range(1, 8)])
    assert sp.auto_loss_block("ETH-USDT", trades_path=path, now=now)[0] is False
    monkeypatch.delenv("ZEUS_SYMBOL_AUTOBLOCK_MIN_N")
    # missing file → never blocks
    assert sp.auto_loss_block("ETH-USDT", trades_path=tmp_path / "none.jsonl", now=now) == (False, None)
    # digest helper
    cands = sp.auto_block_candidates(trades_path=path, now=now)
    eth = next(c for c in cands if c["symbol"] == "ETH-USDT")
    assert eth["n"] == 7 and eth["would_block"] is True


def test_feed_symbols_dynamic(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert feed_symbols() == FEED_SYMBOLS  # no profile file → static universe
    now = time.time()
    _write_profiles(tmp_path, {
        "BTC-USDT": {"profile": "blocked", "until": now + 3600, "reason": "x"},
        "NEWA-USDT": {"profile": "trail_only", "universe": True, "risk_scale": 0.5},
        "NEWB-USDT": {"profile": "blocked", "until": None, "universe": True},  # blocked wins
    })
    syms = feed_symbols()
    assert "BTC-USDT" not in syms and "NEWA-USDT" in syms and "NEWB-USDT" not in syms
    assert len(syms) == len(FEED_SYMBOLS)


class _MockClient:
    def __init__(self):
        self._balance = Decimal("100000")
        self._positions: list = []
        self._orders: list = []
        self.placed: list = []

    async def get_balance_usdt(self):
        return self._balance

    async def get_positions(self):
        return list(self._positions)

    async def get_available_margin(self):
        return self._balance

    async def get_open_orders(self, symbol=None):
        return list(self._orders)

    async def place_order(self, **kwargs):
        self.placed.append(kwargs)
        o = SimpleNamespace(id=f"o{len(self.placed)}", symbol=kwargs.get("symbol"),
                            order_type=str(kwargs.get("order_type", "")).lower())
        self._orders.append(o)
        if str(kwargs.get("order_type", "")).upper() == "MARKET" and not kwargs.get("reduce_only"):
            self._positions.append(SimpleNamespace(symbol=kwargs["symbol"], quantity=kwargs["quantity"], side="long"))
        return o

    async def cancel_order(self, *a, **k):
        return True

    async def cancel_all_orders(self, *a, **k):
        return 0

    async def set_leverage(self, *a, **k):
        return None

    async def set_margin_isolated(self, *a, **k):
        return None

    async def close_position(self, *a, **k):
        return True


def _row(symbol: str, sid: str) -> dict:
    return {"signal_id": sid, "symbol": symbol, "side": "long", "entry": 100.0, "stop": 97.0,
            "tp": 110.0, "ts": time.time(), "confidence": 0.95}


def _run(tmp_path: Path, symbol: str):
    async def _():
        entries = tmp_path / "models" / "zeus_live_entries.jsonl"
        entries.parent.mkdir(parents=True, exist_ok=True)
        entries.write_text("", encoding="utf-8")
        c = _MockClient()
        res, sk = await run_arm_entries(
            LiveBroker(c), [_row(symbol, f"s-{symbol}")], max_entries=1, entries_path=entries)
        return c, res, sk
    return asyncio.run(_())


def test_arm_skips_blocked_symbol(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    import astra_bot.decision.live_arm as _la

    _la._COOLDOWN.clear()
    now = time.time()
    _write_profiles(tmp_path, {"BLK-USDT": {"profile": "blocked", "until": now + 3600, "reason": "zai test"}})
    c, res, sk = _run(tmp_path, "BLK-USDT")
    assert res == [] and sk["symbol_blocked"] == 1 and c.placed == []
    journal = (tmp_path / "models" / "zeus_live_journal.jsonl").read_text(encoding="utf-8")
    assert '"reason": "symbol_blocked"' in journal and "zai test" in journal


def test_arm_trail_only_entry_has_no_tp_legs(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    import astra_bot.decision.live_arm as _la

    _la._COOLDOWN.clear()
    _write_profiles(tmp_path, {"TRD-USDT": {"profile": "trail_only", "universe": True, "risk_scale": 0.5}})
    c, res, sk = _run(tmp_path, "TRD-USDT")
    assert len(res) == 1, sk
    tps = [o for o in c.placed if "TAKE_PROFIT" in str(o.get("order_type", "")).upper()]
    assert tps == [], f"trail-only must place no TP legs, got {tps}"
    assert any("STOP" in str(o.get("order_type", "")).upper() for o in c.placed), "stop must still be placed"
    journal = (tmp_path / "models" / "zeus_live_journal.jsonl").read_text(encoding="utf-8")
    assert '"event": "trail_only_entry"' in journal and '"risk_scale": "0.5"' in journal
    assert "runner TP skipped" not in journal  # logged, not journaled — just ensure no failure event
    assert '"event": "entry_protect_failed"' not in journal


def test_arm_default_entry_keeps_tp_legs(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    import astra_bot.decision.live_arm as _la

    _la._COOLDOWN.clear()
    monkeypatch.setenv("ZEUS_RUNNER_TP_RR", "2.0")
    _write_profiles(tmp_path, {})
    c, res, sk = _run(tmp_path, "DEF-USDT")
    assert len(res) == 1, sk
    assert any("TAKE_PROFIT" in str(o.get("order_type", "")).upper() for o in c.placed), "default profile keeps TP1"


def test_listing_scan_selection() -> None:
    import importlib.util
    spec = importlib.util.spec_from_file_location("zls", Path(__file__).resolve().parent.parent / "scripts" / "zai_listing_scan.py")
    zls = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(zls)
    now = 1_700_000_000_000.0
    day = 86_400_000.0
    contracts = [
        {"symbol": "FRESH-USDT", "launchTime": now - 0.5 * day, "status": "1", "apiStateOpen": "true"},
        {"symbol": "GOOD-USDT", "launchTime": now - 20 * day, "status": "1", "apiStateOpen": "true"},
        {"symbol": "THIN-USDT", "launchTime": now - 20 * day, "status": "1", "apiStateOpen": "true"},
        {"symbol": "WIDE-USDT", "launchTime": now - 20 * day, "status": "1", "apiStateOpen": "true"},
        {"symbol": "CLOSED-USDT", "launchTime": now - 20 * day, "status": "25", "apiStateOpen": "true"},
        {"symbol": "OLD-USDT", "launchTime": now - 60 * day, "status": "1", "apiStateOpen": "true"},
        {"symbol": "BTC-USDT", "launchTime": now - 20 * day, "status": "1", "apiStateOpen": "true"},
        {"symbol": "BLK-USDT", "launchTime": now - 20 * day, "status": "1", "apiStateOpen": "true"},
        {"symbol": "NCX-USDT", "launchTime": now - 20 * day, "status": "1", "apiStateOpen": "true"},
        {"symbol": "ETH-USD", "launchTime": now - 20 * day, "status": "1", "apiStateOpen": "true"},
    ]
    tickers = [
        {"symbol": "FRESH-USDT", "quoteVolume": 5e7, "bidPrice": 1.0, "askPrice": 1.001},
        {"symbol": "GOOD-USDT", "quoteVolume": 3e7, "bidPrice": 2.0, "askPrice": 2.004},
        {"symbol": "THIN-USDT", "quoteVolume": 2e6, "bidPrice": 1.0, "askPrice": 1.001},
        {"symbol": "WIDE-USDT", "quoteVolume": 3e7, "bidPrice": 1.0, "askPrice": 1.01},
        {"symbol": "CLOSED-USDT", "quoteVolume": 3e7, "bidPrice": 1.0, "askPrice": 1.001},
        {"symbol": "OLD-USDT", "quoteVolume": 3e7, "bidPrice": 1.0, "askPrice": 1.001},
        {"symbol": "BTC-USDT", "quoteVolume": 9e9, "bidPrice": 1.0, "askPrice": 1.001},
        {"symbol": "BLK-USDT", "quoteVolume": 3e7, "bidPrice": 1.0, "askPrice": 1.001},
        {"symbol": "NCX-USDT", "quoteVolume": 0, "bidPrice": 1.0, "askPrice": 1.001},
    ]
    p = {"min_age_d": 14, "max_age_d": 45, "min_vol_usd": 8e6, "max_spread": 0.003, "max_active": 2, "risk_scale": 0.5, "new_hours": 24}
    res = zls.select_listings(contracts, tickers, now_ms=now, base_symbols={"BTC-USDT"}, blocked={"BLK-USDT": "x"}, p=p)
    assert [r["symbol"] for r in res["new"]] == ["FRESH-USDT"]
    assert [r["symbol"] for r in res["candidates"]] == ["GOOD-USDT"], res["candidates"]
    assert res["rejected"]["too_young"] == 1 and res["rejected"]["illiquid"] == 2
    assert res["rejected"]["wide_spread"] == 1 and res["rejected"]["not_trading"] == 1
    assert res["rejected"]["base_or_blocked"] == 2
    assert all(r["symbol"].endswith("-USDT") for r in res["new"] + res["candidates"])


def test_listing_scan_base_symbols_without_package_import() -> None:
    """The daily job has no project deps: FEED_SYMBOLS must be readable from source."""
    import ast
    from pathlib import Path as _P

    src = (_P(__file__).resolve().parent.parent / "astra_bot" / "decision" / "live_arm_feed.py").read_text(encoding="utf-8")
    values = [ast.literal_eval(n.value) for n in ast.parse(src).body
              if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "FEED_SYMBOLS" for t in n.targets)]
    assert values and "BTC-USDT" in set(values[0]) and len(values[0]) >= 20
    import importlib.util
    spec = importlib.util.spec_from_file_location("zls2", _P(__file__).resolve().parent.parent / "scripts" / "zai_listing_scan.py")
    zls = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(zls)
    assert zls._base_symbols_ast() == set(values[0])
