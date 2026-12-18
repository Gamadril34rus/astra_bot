"""astra_flow v5.1: load_positions disarms the legacy 1.5R runner-TP heal in v5 mode.

Under ZEUS_TP1_RR >= 2.0 (v5: early TP1 scale-out OFF) every loaded plan is
marked runner_tp_healed_v1=True so zeus_live_clock's legacy runner-heal can
never place a full-qty 1.5R TAKE_PROFIT cap (first observed on WLD 18.12
19:11:57 UTC — BingX get_open_orders returned 0 TPs seconds after a
parity/repair replace). Legacy mode (knob < 2.0 or unset/garbage) keeps the
old behaviour byte-for-byte. BE/stop/ratchet/parity/repair/scale-out are not
touched by the vaccine.
"""
from __future__ import annotations

from astra_bot.decision import live_positions
from astra_bot.decision.live_positions import load_positions, save_positions

PLAN = {
    "symbol": "SOL-USDT",
    "side": "long",
    "entry": "100",
    "stop": "90",
    "initial_stop": "90",
    "tp": "130",
    "qty": "10",
    "tp_frac": 0.3,
    "be_moved": False,
}


def _write(tmp_path, plans):
    path = tmp_path / "models" / "zeus_live_positions.json"
    save_positions(plans, path)
    return path


def test_vaccine_marks_plans_when_early_tp1_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEUS_TP1_RR", "3")
    path = _write(tmp_path, {"SOL-USDT|long": dict(PLAN)})
    plans = load_positions(path)
    assert plans["SOL-USDT|long"].get("runner_tp_healed_v1") is True


def test_vaccine_boundary_at_2_0(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEUS_TP1_RR", "2.0")
    path = _write(tmp_path, {"SOL-USDT|long": dict(PLAN)})
    plans = load_positions(path)
    assert plans["SOL-USDT|long"].get("runner_tp_healed_v1") is True


def test_vaccine_off_in_legacy_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEUS_TP1_RR", "1.2")
    path = _write(tmp_path, {"SOL-USDT|long": dict(PLAN)})
    plans = load_positions(path)
    assert "runner_tp_healed_v1" not in plans["SOL-USDT|long"]


def test_vaccine_off_when_env_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("ZEUS_TP1_RR", raising=False)
    path = _write(tmp_path, {"SOL-USDT|long": dict(PLAN)})
    plans = load_positions(path)
    assert "runner_tp_healed_v1" not in plans["SOL-USDT|long"]


def test_vaccine_off_on_garbage_env(tmp_path):
    # fail-safe direction: invalid knob → legacy mode (heal stays armed)
    import os

    old = os.environ.get("ZEUS_TP1_RR")
    os.environ["ZEUS_TP1_RR"] = "garbage"
    try:
        assert live_positions._early_tp1_disabled() is False
    finally:
        if old is None:
            os.environ.pop("ZEUS_TP1_RR", None)
        else:
            os.environ["ZEUS_TP1_RR"] = old


def test_vaccine_marks_every_plan_but_changes_nothing_else(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEUS_TP1_RR", "3")
    plans_in = {
        "SOL-USDT|long": dict(PLAN),
        "ETH-USDT|short": dict(PLAN, symbol="ETH-USDT", side="short"),
    }
    path = _write(tmp_path, plans_in)
    plans = load_positions(path)
    for key, plan in plans.items():
        assert plan.get("runner_tp_healed_v1") is True
        # everything else preserved as saved
        assert plan["symbol"] == plans_in[key]["symbol"]
        assert plan["tp"] == plans_in[key]["tp"]
        assert plan["initial_stop"] == plans_in[key]["initial_stop"]
        assert plan["be_moved"] is False
