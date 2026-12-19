"""astra_flow v6 exit tuning — env gates (owner 19.12).

Covers: ZEUS_VOL_EXP_MODE (full/adverse/off), ZEUS_RATCHET_APPLY,
ZEUS_RATCHET_STEP staircase density, ZEUS_RUNNER_TP_RR + heal vaccine.
All gates fail-safe: unset/invalid → legacy behaviour.
"""
import os
import time
from decimal import Decimal
from types import SimpleNamespace

import pytest

from astra_bot.decision.live_exit_engine import (
    evaluate_plan_actions,
    ratchet_apply_enabled,
    ratchet_e_stop_candidate,
    ratchet_step,
    vol_exp_direction_required,
    vol_exp_mode,
    vol_expansion_adverse,
    would_vol_expansion,
)
from astra_bot.decision.live_positions import (
    _apply_v5_runner_vaccine,
    runner_tp_v2_enabled,
)
from astra_bot.decision.runner_tp_v1 import place_runner_tp, runner_tp_rr


def make_bars(n=80, last_red=True, expansion=True):
    bars = []
    px = 100.0
    for _ in range(n - 1):
        bars.append(SimpleNamespace(
            open_time=0, open=px, high=px + 0.5, low=px - 0.5,
            close=px, volume=10.0))
    if expansion:
        hi, lo = px + 12.0, px - 12.0  # TR 24 vs median ~1 → >= 2x median
    else:
        hi, lo = px + 0.5, px - 0.5
    close = px - 8.0 if last_red else px + 8.0
    bars.append(SimpleNamespace(
        open_time=n, open=px, high=hi, low=lo, close=close, volume=10.0))
    return bars


def actions_for(direction, bars):
    return evaluate_plan_actions(
        symbol="TEST-USDT", direction=direction,
        entry=Decimal("100"), stop=Decimal("90"), mark=Decimal("102"),
        highest=Decimal("103"), lowest=Decimal("99"),
        closed_bars=bars,
        opened_at_ms=int(time.time() * 1000),
        regime="RANGE", pos_regime="RANGE", leverage=1.0,
    )


def vol_exp_actions(direction, last_red):
    return [a for a in actions_for(direction, make_bars(last_red=last_red))
            if a["action"] == "vol_expansion"]


@pytest.fixture(autouse=True)
def _clean_env():
    for name in ("ZEUS_VOL_EXP_MODE", "ZEUS_VOL_EXP_DIRECTION",
                 "ZEUS_RATCHET_APPLY", "ZEUS_RATCHET_STEP",
                 "ZEUS_RUNNER_TP_RR", "ZEUS_TP1_RR"):
        os.environ.pop(name, None)
    yield
    for name in ("ZEUS_VOL_EXP_MODE", "ZEUS_VOL_EXP_DIRECTION",
                 "ZEUS_RATCHET_APPLY", "ZEUS_RATCHET_STEP",
                 "ZEUS_RUNNER_TP_RR", "ZEUS_TP1_RR"):
        os.environ.pop(name, None)


def test_vol_expansion_base_condition():
    assert would_vol_expansion(make_bars(expansion=True))
    assert not would_vol_expansion(make_bars(expansion=False))


def test_vol_exp_mode_full_default():
    assert vol_exp_mode() == "full"
    assert not vol_exp_direction_required()
    assert vol_exp_actions("long", last_red=False)  # green bar closes long
    assert vol_exp_actions("long", last_red=True)   # red bar closes long


def test_vol_exp_mode_adverse():
    os.environ["ZEUS_VOL_EXP_MODE"] = "adverse"
    assert vol_exp_direction_required()
    assert vol_exp_actions("long", last_red=True)
    assert not vol_exp_actions("long", last_red=False)
    assert vol_exp_actions("short", last_red=False)
    assert not vol_exp_actions("short", last_red=True)


def test_vol_exp_mode_off():
    os.environ["ZEUS_VOL_EXP_MODE"] = "off"
    assert vol_exp_mode() == "off"
    assert not vol_exp_actions("long", last_red=True)
    assert not vol_exp_actions("short", last_red=False)


def test_vol_exp_mode_garbage_failsafe():
    os.environ["ZEUS_VOL_EXP_MODE"] = "garbage"
    assert vol_exp_mode() == "full"  # legacy


def test_vol_expansion_adverse_unreadable_bar_failsafe():
    assert vol_expansion_adverse("long", [SimpleNamespace(open=None, close=None)])


def test_ratchet_apply_env():
    assert ratchet_apply_enabled()  # default legacy
    os.environ["ZEUS_RATCHET_APPLY"] = "0"
    assert not ratchet_apply_enabled()
    os.environ["ZEUS_RATCHET_APPLY"] = "false"
    assert not ratchet_apply_enabled()
    os.environ["ZEUS_RATCHET_APPLY"] = "garbage"
    assert ratchet_apply_enabled()  # fail-safe


def test_ratchet_step_env():
    assert ratchet_step() == 0.5  # default legacy
    os.environ["ZEUS_RATCHET_STEP"] = "0.25"
    assert ratchet_step() == 0.25
    os.environ["ZEUS_RATCHET_STEP"] = "abc"
    assert ratchet_step() == 0.5
    os.environ["ZEUS_RATCHET_STEP"] = "9"
    assert ratchet_step() == 0.5  # out of range


def test_ratchet_staircase_legacy_and_dense():
    entry, stop0 = Decimal("100"), Decimal("90")  # risk 10
    # legacy: mfe 1.24 → +0.5R; 1.5 → +1.0R
    assert ratchet_e_stop_candidate(
        "long", entry, stop0, Decimal("112.4"), None,
        initial_stop=stop0, be_moved=True) == Decimal("105")
    assert ratchet_e_stop_candidate(
        "long", entry, stop0, Decimal("115"), None,
        initial_stop=stop0, be_moved=True) == Decimal("110")
    os.environ["ZEUS_RATCHET_STEP"] = "0.25"
    # dense: mfe 1.24 → +0.5R; 1.3 → +0.75R; 1.75 → +1.25R
    assert ratchet_e_stop_candidate(
        "long", entry, stop0, Decimal("112.4"), None,
        initial_stop=stop0, be_moved=True) == Decimal("105")
    assert ratchet_e_stop_candidate(
        "long", entry, stop0, Decimal("113"), None,
        initial_stop=stop0, be_moved=True) == Decimal("107.5")
    assert ratchet_e_stop_candidate(
        "long", entry, stop0, Decimal("117.5"), None,
        initial_stop=stop0, be_moved=True) == Decimal("112.5")


def test_ratchet_only_tighten_invariant():
    entry, stop0 = Decimal("100"), Decimal("90")
    assert ratchet_e_stop_candidate(
        "long", entry, Decimal("108"), Decimal("112.4"), None,
        initial_stop=stop0, be_moved=True) is None


def test_ratchet_be_gate():
    entry, stop0 = Decimal("100"), Decimal("90")
    # not be_moved, mfe 0.6 → BE candidate = entry
    assert ratchet_e_stop_candidate(
        "long", entry, stop0, Decimal("106"), None,
        initial_stop=stop0, be_moved=False) == Decimal("100")


def test_runner_tp_v2_env():
    assert not runner_tp_v2_enabled()  # default off
    os.environ["ZEUS_RUNNER_TP_RR"] = "2.0"
    assert runner_tp_v2_enabled()
    os.environ["ZEUS_RUNNER_TP_RR"] = "0"
    assert not runner_tp_v2_enabled()
    os.environ["ZEUS_RUNNER_TP_RR"] = "9"
    assert not runner_tp_v2_enabled()  # out of range
    os.environ["ZEUS_RUNNER_TP_RR"] = "abc"
    assert not runner_tp_v2_enabled()


class _MockBroker:
    def __init__(self):
        self.orders = []

    class _Client:
        pass

    @property
    def client(self):
        return self

    async def place_order(self, **kwargs):
        self.orders.append(kwargs)
        return SimpleNamespace(id="123")


def test_runner_tp_rr_parse():
    assert runner_tp_rr() is None  # default off
    os.environ["ZEUS_RUNNER_TP_RR"] = "2.0"
    assert runner_tp_rr() == Decimal("2.0")
    os.environ["ZEUS_RUNNER_TP_RR"] = "0"
    assert runner_tp_rr() is None
    os.environ["ZEUS_RUNNER_TP_RR"] = "9"
    assert runner_tp_rr() is None
    os.environ["ZEUS_RUNNER_TP_RR"] = "abc"
    assert runner_tp_rr() is None


def test_place_runner_tp_long():
    os.environ["ZEUS_RUNNER_TP_RR"] = "2.0"
    broker = _MockBroker()
    out = {}
    import asyncio
    out = asyncio.run(place_runner_tp(
        broker, symbol="WLD-USDT", side="long",
        entry=Decimal("100"), initial_stop=Decimal("90"),
        qty=Decimal("1000")))
    assert out["status"] == "placed"
    assert len(broker.orders) == 1
    order = broker.orders[0]
    assert order["order_type"] == "TAKE_PROFIT_MARKET"
    assert order["stop_price"] == Decimal("120")  # entry + 2.0R x 10
    assert order["side"] == "SELL" and order["position_side"] == "LONG"
    assert order["close_position"] is True


def test_place_runner_tp_short_and_off():
    os.environ["ZEUS_RUNNER_TP_RR"] = "2.0"
    broker = _MockBroker()
    import asyncio
    out = asyncio.run(place_runner_tp(
        broker, symbol="ETH-USDT", side="short",
        entry=Decimal("100"), initial_stop=Decimal("110"),
        qty=Decimal("5")))
    assert out["status"] == "placed"
    assert broker.orders[0]["stop_price"] == Decimal("80")  # entry - 2.0R x 10
    assert broker.orders[0]["side"] == "BUY" and broker.orders[0]["position_side"] == "SHORT"
    # env off → no-op
    os.environ.pop("ZEUS_RUNNER_TP_RR")
    out = asyncio.run(place_runner_tp(
        broker, symbol="ETH-USDT", side="short",
        entry=Decimal("100"), initial_stop=Decimal("110"), qty=Decimal("5")))
    assert out["status"] == "off" and len(broker.orders) == 1


def test_place_runner_tp_non_fatal_on_reject():
    os.environ["ZEUS_RUNNER_TP_RR"] = "2.0"

    class _BadBroker:
        @property
        def client(self):
            return self

        async def place_order(self, **kwargs):
            raise RuntimeError("api down")

    import asyncio
    out = asyncio.run(place_runner_tp(
        _BadBroker(), symbol="WLD-USDT", side="long",
        entry=Decimal("100"), initial_stop=Decimal("90"), qty=Decimal("1")))
    assert out["status"] == "failed"  # never raises


def test_runner_heal_vaccine_v6():
    plans = {"WLD-USDT|long": {"symbol": "WLD-USDT", "side": "long"}}
    # v5 mode (TP1_RR >= 2.0) vaccinates — unchanged behaviour
    os.environ["ZEUS_TP1_RR"] = "3"
    _apply_v5_runner_vaccine(plans)
    assert plans["WLD-USDT|long"]["runner_tp_healed_v1"] is True

    plans = {"WLD-USDT|long": {"symbol": "WLD-USDT", "side": "long"}}
    # v6 mode (runner TP set) also vaccinates even with TP1_RR < 2.0
    os.environ["ZEUS_TP1_RR"] = "1.2"
    os.environ["ZEUS_RUNNER_TP_RR"] = "2.0"
    _apply_v5_runner_vaccine(plans)
    assert plans["WLD-USDT|long"]["runner_tp_healed_v1"] is True

    plans = {"WLD-USDT|long": {"symbol": "WLD-USDT", "side": "long"}}
    # legacy mode (no v5/v6 markers) — byte-for-byte unchanged
    os.environ["ZEUS_TP1_RR"] = "1.2"
    os.environ.pop("ZEUS_RUNNER_TP_RR")
    _apply_v5_runner_vaccine(plans)
    assert "runner_tp_healed_v1" not in plans["WLD-USDT|long"]
