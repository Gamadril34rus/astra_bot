# TU calibration stand (manual snapshots)

Research-only tooling for comparing ASTRA's BingX-candle reconstruction of the
Traders Union technical panel with panels the owner captures by hand.

Nothing here collects data from the TU site automatically. The input is typed
by a human from the TU technical-analysis interface; the only network access
is read-only BingX USDT-M klines used to recompute ASTRA's side.

## What the stand does

1. Loads one manual snapshot (CSV or JSON).
2. Fetches BingX candles for the snapshot's symbol/timeframe.
3. Recomputes all 27 ASTRA values and the 13-row TU panel projection.
4. Reports per-row numeric agreement (absolute and percent error) and
   BUY/SELL/NEUTRAL agreement separately.
5. Marks synchronization **unconfirmed** whenever the capture does not state
   the TU candle-close time. No timestamp is invented.

A comparison is evidence for calibration only. It never changes calibration
state, never flips `entry_eligible`, and never creates signals.

## Manual snapshot formats

### JSON

Copy `docs/examples/tu_manual_snapshot_template.json` and fill in:

- `symbol`, `timeframe`: which TU page/interval you looked at.
- `observed_time_utc`: when you looked (UTC, with timezone offset).
- `last_closed_candle_time_utc`: leave `null` unless the TU page states the
  candle close time. With `null`, synchronization stays unconfirmed.
- `price`: last price visible on the page (optional).
- One row per moving average (12) and per technical indicator (13).
  `value` can be `null` if the page shows only the status.

### CSV

Copy `docs/examples/tu_manual_snapshot_template.csv` (25 rows). The meta
columns must repeat identically on every row. Empty `value` is allowed.

## Running a comparison

```bash
PYTHONPATH=. python scripts/tu_calibration_stand.py \
  --snapshot docs/examples/my_tu_capture_20261211.json \
  --bars 1100 \
  --out research_output/tu_calibration
```

`--bars 1100` covers full EMA200 warmup. The report is written as JSON; the
console summary prints alignment mode, row coverage, and match rates.

## Interpreting the report

- `alignment.verified` is `true` only when the capture's TU candle-close time
  is present, timezone-aware, and exactly matches ASTRA's last closed BingX
  candle. Otherwise the report explicitly says synchronization is
  unconfirmed and numeric agreement cannot prove formula equivalence.
- `status_match_rate` counts only rows where ASTRA's own status is not
  `Unverified`/`InsufficientData`; rows ASTRA cannot yet classify are
  excluded rather than guessed.
- Repeat captures across different symbols, timeframes, and market states
  accumulate via `aggregate_tu_panel_snapshots` in
  `astra_bot/research/tu_indicator_reconstruction.py` (only explicitly
  aligned pairs enter the aggregate metrics).

## Historical replay (adjacent tool)

`scripts/tu_replay_history.py` replays ASTRA's own indicator history on BingX
data for research; see `docs/TU_RECONSTRUCTION_REPORT.md`. It is an indicator
replay, not a TU backtest: no historical TU values exist in it.
