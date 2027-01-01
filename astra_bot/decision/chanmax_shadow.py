"""CHANMAX: gate on the width of the regression channel (Z AI 02.01.2027).

Owner hypothesis (via Grok dialogue): estimate the expected move from the
chart figure (channel). Measured on 2.6y x 8 pairs (Z AI sandbox,
verify_pattern_target.py): the projection itself does NOT predict the move
(MFE is flat across projection quintiles), but the INVERSE signal works —
entries where the 96-bar channel is anomalously wide relative to the stop
(proj > 4x stop) are the worst quintile (avg -0.006R, WR 37%): a volatility
spike at signal time means the breakout exhausts. Skipping them:
PF 1.28 -> 1.32, equity +527% -> +559% (threshold robust 3.0-4.5, works for
both sides, neutral-or-better in 7/8 pairs). Live validation 16.12-01.01:
the gate would have cut 4/59 entries including the LINK (-1057) and NEAR
(-3.2..-4.6k) December losers.

Modes (env ``ZEUS_CHANMAX_MODE``):
* ``shadow`` (default) — journal ``chanmax_shadow`` and let the entry pass;
* ``live``            — journal ``arm_skip reason=chanmax`` and block;
* ``off``             — disabled entirely.

Threshold: env ``ZEUS_CHANMAX_RATIO`` (default 4.0, clamped to [1, 20]).

The module is pure (no I/O) and fail-open: any defective input yields
``None`` and can never block or crash an entry.
"""

from __future__ import annotations

import math
import os
from collections.abc import Sequence
from typing import Any

DEFAULT_MODE = "shadow"
DEFAULT_RATIO = 4.0
WINDOW_BARS = 96
MIN_BARS = 20
VALID_MODES = ("off", "shadow", "live")


def chanmax_mode() -> str:
    """ZEUS_CHANMAX_MODE: off | shadow (default) | live. Unknown -> shadow."""
    raw = (os.environ.get("ZEUS_CHANMAX_MODE") or "").strip().lower()
    return raw if raw in VALID_MODES else DEFAULT_MODE


def chanmax_ratio() -> float:
    """ZEUS_CHANMAX_RATIO in stop multiples (default 4.0, clamp [1, 20])."""
    raw = (os.environ.get("ZEUS_CHANMAX_RATIO") or "").strip()
    try:
        val = float(raw)
    except ValueError:
        return DEFAULT_RATIO
    if not math.isfinite(val):
        return DEFAULT_RATIO
    return min(20.0, max(1.0, val))


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    k = max(0, min(len(sorted_vals) - 1, int(round(q * (len(sorted_vals) - 1)))))
    return sorted_vals[k]


def channel_proj_pct(
    closes: Sequence[float],
    ref: float,
    window: int = WINDOW_BARS,
) -> float | None:
    """Height of the regression channel in % of ``ref``.

    Linear regression of the last ``window`` closes; height = 2 x H90 of
    |residuals|. Same math as the 2.6y backtest. ``None`` when the input
    is unusable (too few bars, zero/negative ref, non-finite values).
    """
    try:
        ref_f = float(ref)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(ref_f) or ref_f <= 0.0:
        return None
    ys: list[float] = []
    for c in closes[-window:] if window > 0 else closes:
        try:
            v = float(c)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(v):
            return None
        ys.append(v)
    n = len(ys)
    if n < MIN_BARS:
        return None
    xs = range(n)
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den <= 0.0:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
    a = my - b * mx
    resids = sorted(abs(y - (a + b * x)) for x, y in zip(xs, ys))
    return 2.0 * _percentile(resids, 0.90) / ref_f


def chanmax_verdict(
    proj_pct: float | None,
    stop_pct: float | None,
    *,
    mode: str | None = None,
    threshold: float | None = None,
) -> dict[str, Any] | None:
    """``None`` = pass (below threshold or unusable input).

    Otherwise ``{"ratio", "proj_pct", "stop_pct", "threshold", "mode"}`` —
    the caller decides what to do (shadow: journal only; live: skip).
    """
    if proj_pct is None or stop_pct is None:
        return None
    try:
        proj = float(proj_pct)
        stop = float(stop_pct)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(proj) and math.isfinite(stop)) or stop <= 0.0:
        return None
    thr = chanmax_ratio() if threshold is None else float(threshold)
    ratio = proj / stop
    if ratio < thr:
        return None
    return {
        "ratio": round(ratio, 2),
        "proj_pct": round(proj, 6),
        "stop_pct": round(stop, 6),
        "threshold": thr,
        "mode": chanmax_mode() if mode is None else mode,
    }
