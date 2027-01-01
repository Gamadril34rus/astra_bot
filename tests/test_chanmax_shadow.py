"""Z AI 02.01: CHANMAX channel-width gate (shadow by default, never blocks)."""

from __future__ import annotations

import math
import random

from astra_bot.decision.chanmax_shadow import (
    chanmax_mode,
    chanmax_ratio,
    chanmax_verdict,
    channel_proj_pct,
)


def _linear_closes(n: int = 96, start: float = 100.0, step: float = 0.5) -> list[float]:
    return [start + step * i for i in range(n)]


def _noisy_closes(n: int = 96, amp: float = 2.0, seed: int = 7) -> list[float]:
    rng = random.Random(seed)
    return [100.0 + 0.3 * i + rng.uniform(-amp, amp) for i in range(n)]


def test_channel_proj_zero_on_perfect_line():
    assert channel_proj_pct(_linear_closes(), 100.0) == 0.0


def test_channel_proj_grows_with_noise():
    tight = channel_proj_pct(_noisy_closes(amp=0.2), 100.0)
    wide = channel_proj_pct(_noisy_closes(amp=5.0), 100.0)
    assert tight is not None and wide is not None
    assert wide > 5 * tight


def test_channel_proj_uses_only_last_window():
    full = _noisy_closes(200, amp=2.0)
    assert channel_proj_pct(full, 100.0) == channel_proj_pct(full[-96:], 100.0)


def test_channel_proj_fail_open():
    assert channel_proj_pct([], 100.0) is None
    assert channel_proj_pct([100.0] * 10, 100.0) is None  # too few bars
    assert channel_proj_pct(_linear_closes(), 0.0) is None
    assert channel_proj_pct(_linear_closes(), float("nan")) is None
    # bad values INSIDE the last-96 window must fail open too
    assert channel_proj_pct([100.0] * 95 + ["x"], 100.0) is None
    assert channel_proj_pct([100.0] * 95 + [float("inf")], 100.0) is None


def test_verdict_pass_below_threshold():
    assert chanmax_verdict(0.03, 0.01) is None  # ratio 3.0 < 4.0


def test_verdict_hit_at_and_above_threshold():
    v = chanmax_verdict(0.04, 0.01, threshold=4.0)
    assert v is not None and v["ratio"] == 4.0
    assert chanmax_verdict(0.09, 0.01, threshold=4.0)["ratio"] == 9.0


def test_verdict_fail_open_on_bad_input():
    assert chanmax_verdict(None, 0.01) is None
    assert chanmax_verdict(0.05, None) is None
    assert chanmax_verdict(0.05, 0.0) is None
    assert chanmax_verdict("x", 0.01) is None
    assert chanmax_verdict(float("nan"), 0.01) is None


def test_mode_env_parsing(monkeypatch):
    monkeypatch.delenv("ZEUS_CHANMAX_MODE", raising=False)
    assert chanmax_mode() == "shadow"  # default
    monkeypatch.setenv("ZEUS_CHANMAX_MODE", "live")
    assert chanmax_mode() == "live"
    monkeypatch.setenv("ZEUS_CHANMAX_MODE", "OFF")
    assert chanmax_mode() == "off"
    monkeypatch.setenv("ZEUS_CHANMAX_MODE", "yolo")  # unknown -> safe shadow
    assert chanmax_mode() == "shadow"


def test_ratio_env_parsing(monkeypatch):
    monkeypatch.delenv("ZEUS_CHANMAX_RATIO", raising=False)
    assert chanmax_ratio() == 4.0
    monkeypatch.setenv("ZEUS_CHANMAX_RATIO", "3.5")
    assert chanmax_ratio() == 3.5
    monkeypatch.setenv("ZEUS_CHANMAX_RATIO", "0")  # clamp low
    assert chanmax_ratio() == 1.0
    monkeypatch.setenv("ZEUS_CHANMAX_RATIO", "99")  # clamp high
    assert chanmax_ratio() == 20.0
    monkeypatch.setenv("ZEUS_CHANMAX_RATIO", "abc")
    assert chanmax_ratio() == 4.0


def test_verdict_mode_field_defaults_to_env(monkeypatch):
    monkeypatch.setenv("ZEUS_CHANMAX_MODE", "shadow")
    v = chanmax_verdict(0.05, 0.01, threshold=4.0)
    assert v["mode"] == "shadow"
    assert v["threshold"] == 4.0
    assert math.isclose(v["proj_pct"], 0.05)
