# Alternating channel geometry — shadow candidate

Status: research-only. This detector is not wired into order generation and does
not change DEMO/VST signals. REAL remains OFF.

## Why this candidate exists

The active proxy channel in `zeus_channel_boundary.py` uses a fixed 48-bar
window, a parallel-clone assumption and independent touch counts. It can count
several same-side touches without proving the upper/lower sequence alternates.
That differs from the requested channel construction: sloped and asymmetric
boundaries are allowed, and confirmation comes from alternating reactions at
both sides.

## Candidate mechanics

- Scan every closed candle supplied by the caller; no internal fixed 48-bar
  cutoff. The current feed supplies a finite 4h snapshot, so this is not a claim
  of unlimited exchange history.
- Detect confirmed local swing highs/lows with a two-bar pivot radius.
- Fit upper and lower boundaries independently with Theil-Sen median pairwise
  slopes and median intercepts; slopes need not match. This reduces sensitivity
  to one extreme pivot compared with ordinary least squares.
- Require the two boundaries to remain ordered at the start and end.
- Count only a longest strictly alternating sequence of upper/lower swing
  touches. Repeated same-side taps restart the sequence.
- Tolerance is the larger of 0.25 ATR(14) and 0.15% of price. These are
  explicit bot research assumptions, not numbers attributed to Zeus.
- Return geometry and diagnostics only. No entry, stop, target, sizing or order.

## Current limitations / next research gate

This is a geometry detector, not a validated trading edge. The robust fit can still be distorted by multiple outliers or regime changes;
a later iteration should compare pivot-selection rules and alternative
near-miss tolerances. Synthetic
unit tests prove only the detector's stated mechanics. Before any signal-path
use, run a timestamp-safe BingX USDT-M candle replay with fees, funding,
slippage, walk-forward splits and symbol/direction breakdown. No live setting
is changed by this PR.
