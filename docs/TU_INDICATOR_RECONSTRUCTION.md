# TU indicator reconstruction (research only)

This module implements the ASTRA TU research specification as a calculation library. It is an independent approximation, not a verified copy of TU's private implementation. It is not connected to the live signal path.

## Scope

- Input: caller-supplied BingX USDT-M perpetual OHLCV candles.
- Raw research output: 27 rows, preserving the 12 SMA/EMA values and 15 component calculations from the supplied Grok handoff.\n- TU-comparable panel projection: 12 moving-average rows plus the 13 technical-indicator rows listed in TU's published methodology. HMA5/HMA9 and Bull Power/Bear Power are retained as components but collapsed into one HMA(5,9) row and one Bull Bear Power(13) row.
- Every row contains a value, a status, a group, its parameters, and a formula description. Multi-line indicators additionally expose their component values: MACD line/signal/histogram, PPO line/signal/histogram, StochRSI raw %K/%K/%D, ADX +DI/-DI, and Ichimoku lines plus the visible cloud bounds. The manifest includes the last closed candle timestamp and a SHA-256 hash over candle timestamps, close times, and OHLCV values.
- The snapshot summary is explicitly a hypothesis. Traders Union's exact weights and Forecast aggregation are unpublished. The separate `tu_panel` projection reflects the provider's published row inventory, but HMA(5,9) and Bull Bear Power(13) composite values/statuses are not verified; all provider-panel statuses remain non-entry-eligible until calibrated against contemporaneous TU snapshots.
- No exchange fetch, credentials, order placement, signal routing, leverage, sizing, or REAL/VST setting is part of this module.

## Data contract

Pass candles in chronological or timestamp-sortable form. Each candle must contain a unique `timestamp` (or `open_time`), positive finite `open`, `high`, `low`, and `close`, and a `close_time` strictly later than `timestamp`; `volume` is optional but, when supplied, must be finite and non-negative. `analyse()` can derive `close_time` from a numeric `open_time` and the explicit timeframe. A candle is included only when `close_time <= decision_time` (or the current UTC time when no decision time is supplied). Duplicate timestamps and invalid numeric market data are rejected, not silently discarded.

There is no global candle-count gate. Each indicator reports `InsufficientData` independently when its own lookback is unavailable, so newer contracts and weekly charts remain inspectable. SMA/EMA200 first become calculable after 200 bars; the report separately flags whether EMA200 has the recommended 1,000-bar warm-up. A value with fewer than 1,000 bars is available but its initialization is less settled and must be treated cautiously.

## Replaying the BingX archive

The offline runner `scripts/replay_tu_indicator_archive.py` reads the append-only
archive produced by `scripts/archive_bingx_usdm_candles.py`. Expected filenames cover `5m`, `15m`, `30m`, `1h`, `4h`, `1d`, and `1w`
(e.g. `BTCUSDT_30m.csv` and `BTCUSDT_1w.csv`; the same pattern for ETH, SOL,
HYPE, and INJ). Weekly bars use Monday 00:00 UTC alignment. The replay makes no
network requests.

After the repository owner has explicitly run the archive workflow in
`mode=initial` and the CSVs are present, run:

```bash
python scripts/replay_tu_indicator_archive.py \
  --archive-dir data/bingx_usdm \
  --output data/bingx_usdm/tu_indicator_replay.json
```

The default run covers five symbols × seven timeframes = 35 snapshots and
produces 945 indicator rows. Shorter histories are retained with per-indicator
`InsufficientData` statuses; the manifest marks whether EMA200 received its
full 1,000-bar warm-up. Missing files, duplicate or interval-misaligned open times, invalid
OHLCV values, and data gaps fail the run rather than being silently accepted.
`--allow-gaps` is an explicit research-only override; the report retains gap
counts and samples. It does not repair or interpolate candles.

The replay runner does not create historical data. The repository's archive
workflow requires an owner-dispatched initial backfill; an empty archive is not
evidence that collection has started. The runner also does not establish TU
parity: it only applies the documented ASTRA approximation consistently to
the archived BingX candles.

## Indicator inventory

- Moving averages: SMA and EMA 5, 10, 20, 50, 100, 200 (12 rows).
- Impulse: MACD(12,26,9), Momentum(20), PPO(12,26,9), Awesome Oscillator(5,34).
- Oscillators: RSI(14), Williams %R(14), StochRSI(14), CCI(20), Ultimate Oscillator(7,14,28), HMA(5,9).
- Trend strength: ADX(14), Bull Power(13), Bear Power(13).
- Cloud/context: Ichimoku(9,26,52).

RSI and ADX smoothing now mirrors the supplied Grok transfer code: pandas EWM with alpha=1/14, adjust=False, and min_periods=14. This is Wilder-style recursive smoothing, but it does not explicitly seed the first output with an SMA; values can therefore differ from textbook SMA-seeded Wilder implementations. ADX also follows the transfer's zero-valued first directional-movement observation and leaves a zero +DI/-DI denominator undefined. HMA uses weighted moving averages. The visible Ichimoku cloud at the decision candle uses spans calculated 26 candles earlier and projected forward; no future Chikou value is used.

Formula conventions are recorded on every output row. Momentum is implemented as `100 * Close / Close[20]` (100 is neutral), not the alternate raw-difference Momentum definition. MACD uses EMA(12/26) with EMA(9) signal; PPO uses EMA(12/26) with an EMA(9) signal line. The StochRSI displayed value is smoothed %K; smoothed %D is retained in the formula definition as an auxiliary line. Bull/Bear Power use EMA(13). These settings follow the supplied TU reconstruction handoff but remain unverified against the live provider panel.

## Status and aggregation caveats

The periods above follow the supplied ASTRA TU research handoff. StochRSI is calculated as raw %K over RSI(14), then %K=SMA(raw %K,3) and %D=SMA(%K,3); the reported panel value is smoothed %K. RSI, StochRSI, CCI, Williams %R, and Ultimate Oscillator retain overbought/oversold labels at their conventional boundaries and use directional classification in the middle range. Midpoint and equality handling follows the handoff's strict comparisons: RSI/StochRSI/UO use >=50 for Buy, CCI uses >0 for Buy, Williams %R uses >-50 for Buy; MA/MACD/PPO/AO/Momentum use strict greater-than for Buy and otherwise Sell. ADX below 20 is Neutral; otherwise +DI must be strictly greater than -DI for Buy. Bull Power is Buy only above zero; Bear Power is Sell only below zero. A zero-width denominator in StochRSI, CCI, Williams %R, Ultimate Oscillator, or ADX remains undefined and is reported as Neutral, rather than inventing a midpoint value and manufacturing a Buy/Sell status. These are handoff-matched assumptions until verified against a contemporaneous TU panel.

No combined Forecast is produced. Correlated impulse indicators (MACD, PPO, Momentum, and AO) are not independent votes; counts are reported by TU-comparable panel only. Market direction, risk, sentiment, and structure must remain separate blocks.

## Golden parity fixture

The test suite includes a 27-row golden fixture generated by executing the supplied
Grok handoff file `indicators_tu.py` against the deterministic 1,100-candle test
series used by the reconstruction tests. The exact handoff source SHA-256 is
`1fc66ca006d5ab298caf78988f6a15007cfd2e19026170015a161cab8bcee27b`.
The fixture checks every indicator's numeric output and status, not merely the
presence of a row. This establishes parity with that specific transferred Python
file for the fixture dataset. It does **not** establish parity with Traders Union's
live/private calculations, other market histories, or the provider's final
Forecast aggregation.

## Validation still required

1. Capture TU and BingX values/statuses at the same UTC decision instant for BTC, ETH, SOL, HYPE, and INJ across 5m, 15m, 30m, 1h, 4h, 1d, and 1w.
2. Compare raw indicator values separately from status labels and the final Forecast.
3. Investigate systematic differences caused by exchange price source, candle close boundaries, rounding, and formula conventions.
4. Only after calibration, run a walk-forward event-driven backtest with BingX fees, funding, slippage, and out-of-sample splits.

A successful unit test proves deterministic code behavior, not equivalence to TU or profitability. This module must remain research-only until those validation steps are complete.


## Live moving-average spot-check (2026-12-05)

Public TU 5m panel values were compared with the latest closed BingX USDT-M 5m candles for BTC, ETH, and SOL. Across all three assets, all 12 SMA/EMA directional labels matched TU (36/36). The comparison is a spot-check, not proof of identical price feeds: raw MA levels differed by up to approximately 0.86%, with the largest differences on MA200. Snapshot times and the last closed BingX bar were close but not identical, so this evidence supports directional parity only.

The same check does not validate the oscillator formulas or the required 30m/1h confluence. TU's page exposed the 5m detailed panel to the text fetcher, but URL query parameters did not select the 30m/1h tabs. Do not treat the 36/36 MA result as approval to trade the TU strategy.

## Provider panel projection and 30m/1h gate

The public TU methodology lists 12 moving-average outputs (SMA/EMA 5, 10, 20, 50, 100, 200) and 13 technical-indicator rows: PPO, Ultimate Oscillator, Stochastic RSI, MACD, CCI, Ichimoku, HMA(5,9), RSI, Williams %R, ADX, Awesome Oscillator, Momentum, and Bull Bear Power(13). The raw 27-row Grok parity output is retained unchanged for provenance, while `build_tu_panel()` projects it into this 12+13 provider-facing inventory.

HMA(5,9) and Bull Bear Power(13) are composite rows. The two HMA values and Bull/Bear components are preserved, but the composite displayed values and statuses are deliberately `Unverified` rather than guessed. The remaining statuses are still marked as handoff-derived and unverified against TU. The panel therefore sets `status_calibrated=false` and `entry_eligible=false`.

`evaluate_tu_timeframe_agreement()` implements the intended research gate: a directional share of at least 62% among non-neutral Buy/Sell votes on both 30m and 1h, with the same direction on both timeframes. It fails closed unless both snapshots explicitly declare a calibrated, entry-eligible provider panel and contain no unverified or insufficient rows. This function is not connected to any trading or signal-routing path.

Published methodology reference: https://tradersunion.com/market-analysis-methodology1/


## Provider price-source limitation

The published TU methodology names third-party market-data providers and crypto exchanges including Binance, MEXC, Bybit, OKX, and CoinMarketCap; BingX is not listed as a TU source. Consequently, a BingX USDT-M reconstruction cannot be expected to reproduce TU's exact indicator values or status labels even when formulas are identical. Differences in price feed, contract basis, candle boundaries, and source-specific history can move threshold-sensitive indicators across Buy/Neutral/Overbought boundaries. The 36/36 MA-direction spot-check is evidence for those three assets and that snapshot only; it is not evidence that the full oscillator panel is calibrated.

For Momentum, the live TU panel repeatedly displays values around 100 (for example 100, 101, and 102), which is consistent with a ratio/index-style Momentum display rather than the raw price-difference definition in TU's general educational article. This is a source-definition ambiguity, not a basis for silently changing the Grok golden fixture. Preserve the handoff implementation and mark provider status calibration incomplete until same-source observations settle the convention.
