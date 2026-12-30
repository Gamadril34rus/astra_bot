"""Owner 30.12: ZEUS_RISK_SCALE multiplies the CONF_RISK_LADDER tiers.

Degraded-edge brake: the live 7d PF sat at 0.43 (n=21) after the December
chop — per-trade risk is scaled down via env until the edge re-proves.
"""
from __future__ import annotations

from decimal import Decimal

from astra_bot.decision.conf_risk_ladder import conf_risk_pct
from astra_bot.decision.live_arm import CONF_RISK_LADDER, risk_ladder_for_sizing


def _top_tier_pct(conf: float = 0.95) -> Decimal:
    return conf_risk_pct(conf, risk_ladder_for_sizing(), Decimal("0.01"))


def test_scale_unset_keeps_full_ladder(monkeypatch):
    monkeypatch.delenv("ZEUS_RISK_SCALE", raising=False)
    assert risk_ladder_for_sizing() == tuple(
        (thr, Decimal(str(pct))) for thr, pct in CONF_RISK_LADDER
    )
    assert _top_tier_pct() == Decimal("0.022")


def test_scale_060_cuts_top_tier(monkeypatch):
    monkeypatch.setenv("ZEUS_RISK_SCALE", "0.6")
    assert _top_tier_pct() == Decimal("0.0132")
    # mid tier 0.85 conf → 1.7 * 0.6 = 1.02
    assert conf_risk_pct(0.85, risk_ladder_for_sizing(), Decimal("0.01")) == Decimal(
        "0.0102"
    )


def test_scale_clamped_to_bounds(monkeypatch):
    monkeypatch.setenv("ZEUS_RISK_SCALE", "5")
    assert _top_tier_pct() == Decimal("0.022")
    monkeypatch.setenv("ZEUS_RISK_SCALE", "0.01")
    assert _top_tier_pct() == Decimal("0.0022")


def test_scale_garbage_falls_back_to_full(monkeypatch):
    monkeypatch.setenv("ZEUS_RISK_SCALE", "мусор")
    assert _top_tier_pct() == Decimal("0.022")
