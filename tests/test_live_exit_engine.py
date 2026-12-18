from decimal import Decimal

from astra_bot.decision.exit_controller import _atr
from astra_bot.decision.exit_plan import ADVERSE_REGIMES as PAPER_ADVERSE
from astra_bot.decision.exit_plan import (
    clamp_take_rr,
    structural_tighten,
    trailing_target,
)
from astra_bot.decision.live_exit_engine import (
    ADVERSE_REGIMES,
    PLAN_TP_FRACTIONS,
    be_gate_mfe_allows,
    engine_mode,
    max_hold_hit,
    qty_leg_fractions,
    qty_split,
    ratchet_e_stop_candidate,
    take_levels,
    take_price_clamped,
    trail_stop_candidate,
    would_mae_cut,
    would_regime_exit,
)


def test_contract_same_functions():
    assert ADVERSE_REGIMES is PAPER_ADVERSE or ADVERSE_REGIMES == PAPER_ADVERSE
    assert PLAN_TP_FRACTIONS == (0.3, 0.7)
    # same callables imported
    assert trailing_target is not None
    assert structural_tighten is not None
    assert clamp_take_rr is not None
    assert _atr is not None


def test_default_shadow_cleared_env(monkeypatch):
    monkeypatch.delenv("ZEUS_LIVE_EXIT_ENGINE", raising=False)
    assert engine_mode() == "shadow"


def test_tp1_price_equals_clamped_take():
    e, s = Decimal("100"), Decimal("90")
    # raw 3R → clamp 2.3
    clamped = clamp_take_rr(e, s, Decimal("130"), "long", 2.0, 2.3)
    tp1, tp = take_levels(e, s, "long", take=Decimal("130"))
    assert tp1 == clamped
    assert tp == clamped
    assert take_price_clamped(e, s, "long", Decimal("130")) == clamped


def test_clamp_both_sides():
    e, s = Decimal("100"), Decimal("90")
    # rr 1.0 -> 2.0
    low = take_price_clamped(e, s, "long", Decimal("110"))
    assert abs(float(low) - 120.0) < 1e-6
    # rr 3.0 -> 2.3
    hi = take_price_clamped(e, s, "long", Decimal("130"))
    assert abs(float(hi) - 123.0) < 1e-6


def test_qty_30_70():
    q1, q2 = qty_split(Decimal("10"))
    assert q1 + q2 == Decimal("10")
    assert abs(float(q1 / Decimal("10")) - 0.3) < 1e-9
    assert qty_leg_fractions() == (0.3, 0.7)


def test_trail_only_tightens():
    class B:
        def __init__(self, h, l, c):
            self.high, self.low, self.close = h, l, c
    # need 15 bars
    bars = [B(100, 99, 99.5) for _ in range(14)] + [B(110, 100, 105)]
    cur = Decimal("95")
    # long trail from high 110 - k*atr should be > 95 or None
    out = trail_stop_candidate("long", cur, Decimal("110"), Decimal("99"), bars, k=2.0)
    if out is not None:
        assert out > cur
    # short only tighter
    out_s = trail_stop_candidate("short", Decimal("120"), Decimal("110"), Decimal("100"), bars, k=2.0)
    if out_s is not None:
        assert out_s < Decimal("120")
    # guard short bars
    assert trail_stop_candidate("long", cur, Decimal("110"), None, bars[:5]) is None


def test_max_hold_boundary():
    now = 1_000_000_000_000
    # 8h 59m: still inside the live holding window.
    opened = now - ((9 * 3600 - 60) * 1000)
    assert max_hold_hit(opened, now) is False
    # Exactly 9h: mandatory live exit.
    opened2 = now - (9 * 3600 * 1000)
    assert max_hold_hit(opened2, now) is True


def test_mae_leverage_scale():
    # without lev: threshold -0.9R
    assert would_mae_cut("long", 100, 90, 91.0, leverage=1) is True   # -0.9R: paper uses <=
    assert would_mae_cut("long", 100, 90, 91.1, leverage=1) is False  # -0.89R above threshold
    # with lev>1 scale 0.75 → -0.675R
    # r_now = (99-100)/10 = -0.1 — not enough
    assert would_mae_cut("long", 100, 90, 99, leverage=3) is False
    # r_now = (93.25-100)/10 = -0.675
    assert would_mae_cut("long", 100, 90, 93.25, leverage=3) is True
    assert would_mae_cut("long", 100, 90, 93.25, leverage=1) is False  # needs -0.9


def test_regime_exit_same_field_inactive():
    """R1: entry==current → regime_exit does not fire (historical bug)."""
    assert would_regime_exit("long", "PANIC", "PANIC") is False
    assert would_regime_exit("long", "TREND_UP", "TREND_UP") is False


def test_regime_exit_fires_when_current_adverse_differs():
    adverse = next(iter(ADVERSE_REGIMES.get("long", set()) or {"PANIC"}))
    assert would_regime_exit("long", "TREND_UP", adverse) is True
    assert would_regime_exit("long", None, adverse) is True
    assert would_regime_exit("long", adverse, "") is False


# --- Owner 28.10 anti-scratch BE gate ---

def test_be_gate_mfe_threshold() -> None:
    assert be_gate_mfe_allows(0.0) is False
    assert be_gate_mfe_allows(0.49) is False
    assert be_gate_mfe_allows(0.5) is True
    assert be_gate_mfe_allows(1.2) is True
    assert be_gate_mfe_allows(0.9, be_moved=True) is False


def test_ratchet_no_be_below_half_r() -> None:
    """MFE 0.3R → no BE candidate (anti-scratch)."""
    entry = Decimal("100")
    init_stop = Decimal("99")  # 1R = 1.0
    # long: high = 100.3 → mfe 0.3R
    cand = ratchet_e_stop_candidate(
        "long", entry, init_stop,
        highest_price=Decimal("100.3"), lowest_price=Decimal("99.5"),
        initial_stop=init_stop, be_moved=False,
    )
    assert cand is None


def test_ratchet_be_at_half_r() -> None:
    """MFE 0.5R → BE at entry."""
    entry = Decimal("100")
    init_stop = Decimal("99")
    cand = ratchet_e_stop_candidate(
        "long", entry, init_stop,
        highest_price=Decimal("100.5"), lowest_price=Decimal("99.5"),
        initial_stop=init_stop, be_moved=False,
    )
    assert cand == entry


def test_ratchet_step_lock_still_on_be_moved() -> None:
    entry = Decimal("100")
    init_stop = Decimal("99")
    cur = Decimal("100")  # already at BE
    cand = ratchet_e_stop_candidate(
        "long", entry, cur,
        highest_price=Decimal("101.5"), lowest_price=Decimal("99.5"),
        initial_stop=init_stop, be_moved=True,
    )
    # mfe 1.5R → locked 1.0R → stop 101
    assert cand == Decimal("101")


# --- astra_flow v5 env knobs (max hold / trail k / MAE cut) ------------------


def test_max_hold_env_override(monkeypatch):
    monkeypatch.delenv("ZEUS_LIVE_MAX_HOLD_H", raising=False)
    now = 1_000_000_000_000
    # default (unset) → v4 9h boundary preserved
    assert max_hold_hit(now - (9 * 3600 * 1000), now) is True
    assert max_hold_hit(now - ((9 * 3600 - 60) * 1000), now) is False
    # env 48h → 9h no longer forces exit, 48h does
    monkeypatch.setenv("ZEUS_LIVE_MAX_HOLD_H", "48")
    assert max_hold_hit(now - (9 * 3600 * 1000), now) is False
    assert max_hold_hit(now - (48 * 3600 * 1000), now) is True
    # invalid / out-of-range values fall back to 9h (fail-safe)
    monkeypatch.setenv("ZEUS_LIVE_MAX_HOLD_H", "abc")
    assert max_hold_hit(now - (9 * 3600 * 1000), now) is True
    monkeypatch.setenv("ZEUS_LIVE_MAX_HOLD_H", "0.5")
    assert max_hold_hit(now - ((9 * 3600 - 60) * 1000), now) is False


def test_trail_k_env_override(monkeypatch):
    from astra_bot.decision.live_exit_engine import live_trail_k

    monkeypatch.delenv("ZEUS_LIVE_TRAIL_K", raising=False)
    assert live_trail_k() == 2.0
    monkeypatch.setenv("ZEUS_LIVE_TRAIL_K", "3.0")
    assert live_trail_k() == 3.0
    monkeypatch.setenv("ZEUS_LIVE_TRAIL_K", "-1")
    assert live_trail_k() == 2.0
    monkeypatch.setenv("ZEUS_LIVE_TRAIL_K", "not-a-number")
    assert live_trail_k() == 2.0


def test_trail_candidate_uses_env_k(monkeypatch):
    class B:
        def __init__(self, h, l, c):
            self.high, self.low, self.close = h, l, c

    bars = [B(100, 99, 99.5) for _ in range(14)] + [B(110, 100, 105)]
    monkeypatch.delenv("ZEUS_LIVE_TRAIL_K", raising=False)
    k2 = trail_stop_candidate("long", Decimal("95"), Decimal("110"), Decimal("99"), bars)
    monkeypatch.setenv("ZEUS_LIVE_TRAIL_K", "3.0")
    k3 = trail_stop_candidate("long", Decimal("95"), Decimal("110"), Decimal("99"), bars)
    if k2 is not None and k3 is not None:
        # wider k → trail sits lower (long side), never tighter than k=2
        assert k3 <= k2


def test_mae_cut_env_effective_r(monkeypatch):
    monkeypatch.delenv("ZEUS_LIVE_MAE_CUT_R", raising=False)
    # entry 100 / stop 90 → R = 10; close 93.2 → r = -0.68
    # default at leverage 6: threshold 0.9×0.75 = 0.675 → -0.68 <= -0.675 cuts
    assert would_mae_cut("long", 100, 90, 93.2, leverage=6) is True
    # env sets effective 0.95R → -0.68R no longer cuts
    monkeypatch.setenv("ZEUS_LIVE_MAE_CUT_R", "0.95")
    assert would_mae_cut("long", 100, 90, 93.2, leverage=6) is False
    # -0.95R boundary cuts with the env value
    assert would_mae_cut("long", 100, 90, 90.5, leverage=6) is True
    # invalid env → fallback to v4 behaviour (0.675R at lev 6)
    monkeypatch.setenv("ZEUS_LIVE_MAE_CUT_R", "banana")
    assert would_mae_cut("long", 100, 90, 93.2, leverage=6) is True
