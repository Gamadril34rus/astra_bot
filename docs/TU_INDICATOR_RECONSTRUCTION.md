# TU indicator reconstruction (research only)

This module implements the ASTRA TU research specification as a calculation library. It is an independent approximation, not a verified copy of TU's private implementation. It is not connected to the live signal path.

## Scope

- Input: caller-supplied BingX USDT-M perpetual OHLCV candles.
- Raw research output: 27 rows, preserving the 12 SMA/EMA values and 15 component calculations from the supplied Grok handoff.
- TU-comparable panel projection: 12 moving-average rows plus the 13 technical-indicator rows listed in TU's published methodology. HMA5/HMA9 and Bull Power/Bear Power are retained as components but collapsed into one HMA(5,9) row and one Bull Bear Power(13) row.
- Every row contains a value, a status, a group, its parameters, and a formula description. Multi-line indicators additionally expose their component values: MACD line/signal/histogram, PPO line/signal/histogram, StochRSI raw %K/%K/%D, ADX +DI/-DI, and Ichimoku lines plus the visible cloud bounds. The manifest includes the last closed candle timestamp and a SHA-256 hash over candle timestamps, close times, and OHLCV values.
- The snapshot summary is explicitly a hypothesis. Traders Union's exact weights and Forecast aggregation are unpublished. The separate `tu_panel` projection reflects the provider's published row inventory. Provider-facing status mapping is deliberately more conservative than the raw Grok handoff: RSI uses a 50 midline; Ultimate Oscillator uses extreme-only zones; StochRSI, Williams %R, CCI, AO, Momentum, HMA, PPO, MACD, Ichimoku, and Bull Bear Power remain Unverified where public observations do not establish a stable rule. These observed-consistent rules are not full calibration, and every provider row remains non-entry-eligible.
- No exchange fetch, credentials, order placement, signal routing, leverage, sizing, or REAL/VST setting is part of this module.

## Data contract

Pass candles in chronological or timestamp-sortable form. Each candle must contain a unique `timestamp` (or `open_time`), positive finite `open`, `high`, `low`, and `close`, and a `close_time` strictly later than `timestamp`; `volume` is optional but, when supplied, must be finite and non-negative. `analyse()` can derive `close_time` from a numeric `open_time` and the explicit timeframe. A candle is included only when `close_time <= decision_time` (or the current UTC time when no decision time is supplied). Duplicate timestamps and invalid numeric market data are rejected, not silently discarded.

There is no global candle-count gate. Each indicator reports `InsufficientData` independently when its own lookback is unavailable, so newer contracts and weekly charts remain inspectable. SMA/EMA200 first become calculable after 200 bars; the report separately flags whether EMA200 has the recommended 1,000-bar warm-up. A value with fewer than 1,000 bars is available but its initialization is less settled and must be treated cautiously.

## Replaying the BingX archive

The offline runner `scripts/replay_tu_indicator_archive.py` reads the append-only
archive produced by `scripts/archive_bingx_usdm_candles.py`, plus complete higher-timeframe bars derived from native 15m candles. The currently supported replay set is `5m`, `15m`, `30m`, `1h`, `4h`, and `1d` (e.g. `BTCUSDT_30m.csv`; the same pattern for ETH, SOL, HYPE, and INJ). The 5m, 15m, and 1h files are native BingX archives; 30m, 4h, and 1d are derived only from complete 15m constituents. Weekly (`1w`) data is not currently generated or included. The replay makes no network requests.

After the repository owner has explicitly run the archive workflow in
`mode=initial` and the CSVs are present, run:

```bash
python scripts/replay_tu_indicator_archive.py \
  --archive-dir data/bingx_usdm \
  --output data/bingx_usdm/tu_indicator_replay.json
```

The default run covers five symbols × six supported timeframes = 30 snapshots and
produces 810 raw indicator rows. Shorter histories are retained with per-indicator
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

The raw 27-row calculation layer preserves the supplied Grok handoff for reproducibility. The provider-facing 13-row projection does not blindly reuse its statuses. Public TU snapshots support a 50 midline for RSI (e.g. RSI 45.08 Sell and 76.56 Buy) and a conservative extreme-only hypothesis for Ultimate Oscillator (30/70), though neither is fully calibrated. StochRSI is Unverified: observed middle-band values have conflicting labels, so the former 20/80-plus-50-midline hypothesis was withdrawn. Williams %R remains Unverified: a BTC public snapshot showed -20.07 as Sell, while other observations support neutral/overbought zones but do not settle the boundary rule. CCI, Awesome Oscillator, Momentum, HMA(5,9), ADX, and Bull Bear Power(13) remain Unverified in the provider-facing projection because current observations do not establish their complete status rules or composite formula. The raw handoff statuses remain available separately and are not treated as calibrated TU votes.

A zero-width denominator in StochRSI, CCI, Williams %R, Ultimate Oscillator, or ADX remains undefined and is reported as Neutral in the raw calculation layer rather than inventing a midpoint value and manufacturing a Buy/Sell status.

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

The same check does not validate the oscillator formulas or the required 30m/1h confluence. ADX remains provider-facing `Unverified`: public examples include Neutral around 18–19 and Buy around 26–34, while separate higher readings have shown both Sell and Buy. The public panel does not expose +DI/-DI components, so the directional rule cannot be tested. Preserve the raw EWM/+DI/-DI calculation for reproducibility; do not promote its raw status to a TU vote. TU's page exposed the 5m detailed panel to the text fetcher, but URL query parameters did not select the 30m/1h tabs. Do not treat the 36/36 MA result as approval to trade the TU strategy.

## Provider panel projection and 30m/1h gate

The public TU methodology lists 12 moving-average outputs (SMA/EMA 5, 10, 20, 50, 100, 200) and 13 technical-indicator rows: PPO, Ultimate Oscillator, Stochastic RSI, MACD, CCI, Ichimoku, HMA(5,9), RSI, Williams %R, ADX, Awesome Oscillator, Momentum, and Bull Bear Power(13). The raw 27-row Grok parity output is retained unchanged for provenance, while `build_tu_panel()` projects it into this 12+13 provider-facing inventory.

HMA(5,9) and Bull Bear Power(13) are composite rows. The two HMA values and Bull/Bear components are preserved, but the composite displayed values and statuses are deliberately `Unverified`. RSI uses a 50 midline; Ultimate Oscillator uses conservative extreme-only zones. StochRSI is `Unverified` because observed middle-band labels conflict. Williams %R is `Unverified` because a BTC snapshot at -20.07 was labelled Sell, conflicting with a simple -20 boundary. PPO, StochRSI, MACD, CCI, Ichimoku, Williams %R, AO, Momentum, HMA, and Bull Bear Power remain `Unverified`. The panel therefore sets `status_calibrated=false` and `entry_eligible=false`.

`evaluate_tu_timeframe_agreement()` implements the intended research gate over the combined 25-row TU panel (12 moving averages + 13 technical indicators): the selected Buy or Sell count must be at least 62% of all votes, including Neutral, independently on both 30m and 1h, with the same direction on both timeframes. Directional-only share is reported as a diagnostic and never gates an entry. It fails closed unless both snapshots explicitly declare a calibrated, entry-eligible provider panel and contain no unverified or insufficient rows. This function is not connected to any trading or signal-routing path.

**Important distinction from the live TU consensus feed:** the live adapter reads TU's two published aggregate blocks (Moving Averages and Technical Indicators), and `tu_signal_consensus.py` combines those aggregate counts. It does not derive that aggregate from the 12+13 detailed table rows. The detailed 25-row projection above is a separate ASTRA reconstruction hypothesis. Its 62% denominator (25 rows) must not be described as a verified reproduction of the live feed's denominator or aggregation. The capture adapter stores aggregate counts and detailed rows separately; until synchronized provider evidence explains their relationship, they are not interchangeable. In particular, a test fixture where the aggregate technical-indicator block totals 25 while the detailed table contains 13 rows demonstrates that the two representations can have different cardinalities. Keep the reconstructed 25-row gate research-only; the live feed continues to use the provider's published aggregate counts and its own strict-share calculation.

Published methodology reference: https://tradersunion.com/market-analysis-methodology1/


## Provider price-source limitation

The published TU methodology names third-party market-data providers and crypto exchanges including Binance, MEXC, Bybit, OKX, and CoinMarketCap; BingX is not listed as a TU source. Consequently, a BingX USDT-M reconstruction cannot be expected to reproduce TU's exact indicator values or status labels even when formulas are identical. Differences in price feed, contract basis, candle boundaries, and source-specific history can move threshold-sensitive indicators across Buy/Neutral/Overbought boundaries. The 36/36 MA-direction spot-check is evidence for those three assets and that snapshot only; it is not evidence that the full oscillator panel is calibrated.

For Momentum, the live TU panel repeatedly displays values around 100 (for example 100, 101, and 102), which is consistent with a ratio/index-style Momentum display rather than the raw price-difference definition in TU's general educational article. This is a source-definition ambiguity, not a basis for silently changing the Grok golden fixture. Preserve the handoff implementation and mark provider status calibration incomplete until same-source observations settle the convention.


## Live status-rule spot-check (2026-12-05, 17:49 UTC)

The public detailed TU panels for ETH/USD and SOL/USD expose a current 17:49 UTC snapshot. Observed examples include RSI 76.56 Buy, Stochastic RSI 100.00 Overbought, Williams %R -4.46 Overbought, Ultimate Oscillator 72.03 Overbought, and Momentum 106.00 Neutral on ETH; SOL shows RSI 68.32 Buy, Stochastic RSI 81.49 Overbought, Williams %R -9.87 Overbought, Ultimate Oscillator 67.40 Neutral, and Momentum 105.00 Neutral. These observations contradict the handoff's directional-middle rules for UO/StochRSI/Williams and the >100 Momentum rule. The provider-facing projection uses extreme-only zones for UO (30/70), marks StochRSI Unverified because middle-band observations conflict, and uses a 50 midline for RSI. Momentum is Unverified rather than directionally classified. Williams %R is also Unverified because a BTC panel showed -20.07 as Sell, close to but not beyond the nominal -20 threshold. CCI, AO, HMA, PPO, MACD, and Ichimoku are Unverified pending enough synchronized examples. The raw Grok-parity layer remains unchanged.

Sources: https://tradersunion.com/currencies/forecast/ethusd/signals/ ; https://tradersunion.com/currencies/forecast/solana/signals/ ; https://tradersunion.com/market-analysis-methodology1/


A later BTC public panel snapshot at 17:16 UTC showed Williams %R -20.07 with Action=Sell. Since this sits just outside the conventional -20 overbought boundary, the provider-facing Williams status is now Unverified rather than forcing a threshold assumption. This is intentionally conservative: near-threshold behavior must be observed across synchronized snapshots before it can count as a vote.

Source: https://tradersunion.com/currencies/forecast/btc-usd/signals/


## Public TU panel refresh (2026-12-05, approximately 19:48 UTC)

A fresh fetch of the public BTC/USD, ETH/USD, and SOL/USD signal pages exposed the detailed technical-indicator table and a selected-timeframe FAQ identifying the detailed values as 1h. The displayed page refresh times were not synchronized: BTC showed 19:48, while ETH and SOL showed 17:49. These observations must therefore remain separate evidence records and must not be treated as one simultaneous cross-asset calibration batch.

Observed 1h examples:

- BTC/USD: RSI(14) 38.50 Sell; MACD(12,26) -195.97 Sell; Stochastic RSI(14) 9.82 Oversold; Williams %R(14) -92.50 Oversold; Ultimate Oscillator(7,14,28) 37.31 Neutral; ADX(14) 18.45 Neutral; Momentum(20) 97.00 Neutral.
- ETH/USD: RSI(14) 32.13 Sell; MACD(12,26) -8.57 Sell; Stochastic RSI(14) 0.00 Oversold; Williams %R(14) -94.61 Oversold; Ultimate Oscillator(7,14,28) 30.37 Neutral; ADX(14) 19.14 Neutral; Momentum(20) 96.00 Neutral.
- SOL/USD: RSI(14) 41.05 Sell; MACD(12,26) -0.17 Sell; Stochastic RSI(14) 31.34 Sell; Williams %R(14) -76.34 Neutral; Ultimate Oscillator(7,14,28) 34.21 Neutral; ADX(14) 17.79 Neutral; Momentum(20) 98.00 Neutral.

These examples support the common RSI direction rule (below 50 => Sell) but are not enough to establish full indicator formulas or status thresholds. Stochastic RSI examples now include conflicting middle-band labels: 31.34 Sell, 40.90 Buy, 48.13 Sell, 64.41 Neutral, and 77.51 Neutral. Extremes 81.49/82.20/100 were Overbought and 9.82/0 were Oversold, but these observations do not define a consistent full status rule. The provider projection therefore marks StochRSI Unverified and excludes it from directional votes. The Ultimate Oscillator values around 30-37 remain Neutral in these examples, consistent with the previously conservative extreme-only interpretation but insufficient to determine exact boundary inclusivity. Williams %R examples are consistent with oversold at deeply negative values, but do not resolve the near -20 contradiction. MACD values/statuses are directionally consistent here, but the public sample is too small to calibrate the complete MACD implementation. Keep all unproven rows Unverified for entry voting.

The page includes a 30 min selector, but the extracted detailed table and FAQ identify the selected 1h timeframe; presence of a 30 min selector is not proof that the extracted numeric table belongs to 30m. No 30m values are inferred from this fetch.

Sources:
- https://tradersunion.com/currencies/forecast/btc-usd/signals/
- https://tradersunion.com/currencies/forecast/ethusd/signals/
- https://tradersunion.com/currencies/forecast/solana/signals/


## Alignment is validated, not trusted

A batch pair marked `alignment_verified=true` must include the provider's
explicit asset symbol, timeframe, and last-closed-candle UTC timestamp. The
provider timestamp must be timezone-aware ISO-8601 (explicit `Z` or UTC offset);
timezone-naive timestamps are rejected rather than silently interpreted as UTC. The
aggregator checks that the provider and BingX symbols resolve to the same base
asset (for example BTC/USD and BTC-USDT), that the timeframe is identical, and
that both sources refer to the exact same closed-bar timestamp. Missing or
mismatched metadata is a hard error. An observation timestamp is not a
substitute for the candle timestamp. Pairs without the explicit verification
flag remain visible as evidence but do not enter aggregate metrics. This
prevents an accidental boolean from turning unsynchronized screenshots into
calibration data.


### StochRSI provider status withdrawn

The earlier 20/80 plus 50-midline hypothesis is withdrawn. Public middle-band observations are contradictory: 31.34 Sell, 40.90 Buy, 48.13 Sell, 64.41 Neutral, and 77.51 Neutral. Extreme examples (0/9.82 Oversold; 81.49/82.20/100 Overbought) do not establish the middle classification rule or confirm the exact provider formula. The raw Grok-compatible StochRSI calculation and raw handoff status remain intact for reproducibility, but the TU-facing 13-row projection now marks StochRSI `Unverified`, includes it in the unverified count, and excludes it from directional votes. This is a correction to the provider projection, not a change to the raw indicator calculation.


## Additional StochRSI spot-checks (2026-12-05)

A fresh public SOL/USD panel displayed Stochastic RSI 77.51 as Neutral (page showed Real-time Data 20:51). Additional public TU panels show Stochastic RSI 39.35 Neutral on IBKR and 44.07 Neutral on XBANK; a separate ETF panel showed 72.12 Neutral. These observations are from different assets and are not pooled as a synchronized crypto calibration batch. They reinforce that a simple directional 50-midline mapping is not safe. Earlier crypto observations at 31.34 Sell, 40.90 Buy, and 48.13 Sell still conflict with the neutral middle-band examples. Keep the provider-facing StochRSI row Unverified; retain raw calculation parity only.

Sources:
- https://tradersunion.com/currencies/forecast/solana/signals/
- https://tradersunion.com/currencies/forecast/ibkr-usd/signals/
- https://tradersunion.com/currencies/forecast/xbank-try/signals/
- https://tradersunion.com/etfs/exw1/signals/


## Additional public MACD/ADX observations (2026-12-06)

A fresh pass over the public TU signal pages found four separately refreshed panels. The page FAQ identifies the selected technical-analysis timeframe as 1h, but the page refresh times differ, so these are independent observations, not a synchronized calibration batch:

| Asset | TU panel refresh | MACD value/status | ADX value/status |
|---|---:|---:|---:|
| BTC/USD | 18:39 | 355.92 Buy | 38.47 Buy |
| ETH/USD | 09:06 | 2.01 Buy | 12.02 Neutral |
| SOL/USD | 20:51 | -0.62 Sell | 41.92 Sell |
| SIGN/USD | 05:11 | -0.00002 Sell | 23.66512 Sell |

Across these four examples, MACD's displayed value sign agrees with Buy/Sell. This strengthens a zero-line direction hypothesis, but none of the observations establishes the provider's treatment near zero or whether the underlying formula and candle source match ASTRA. Keep MACD provider-facing status `Unverified`; retain the raw MACD line, signal, and histogram.

ADX demonstrates why its status must not be derived from ADX magnitude alone: the public panels show Neutral at 12.02, Sell at 23.66512, Buy at 38.47, and Sell at 41.92. The direction is evidently not a simple strength threshold, and the public row does not expose +DI/-DI. Keep ADX provider-facing status `Unverified`, while preserving the raw directional components for later aligned comparisons.

Sources: [BTC/USD TU signals](https://tradersunion.com/currencies/forecast/btc-usd/signals/), [ETH/USD TU signals](https://tradersunion.com/currencies/forecast/ethusd/signals/), [SOL/USD TU signals](https://tradersunion.com/currencies/forecast/solana/signals/), [SIGN/USD TU signals](https://tradersunion.com/currencies/forecast/sign-usd/signals/).

## Additional public indicator observations (2026-12-06)

Four independently refreshed public TU panels (BTC/USD, ETH/USD, SOL/USD, SIGN/USD) provide more examples for the still-unverified indicators. The page FAQ identifies the detailed panel as 1h, but refresh times differ substantially (BTC 18:39, ETH 09:06, SOL 20:51, SIGN 05:11). These are evidence records, not a synchronized cross-asset calibration batch.

| Asset | CCI | PPO | Momentum | AO | HMA | BBP | Ichimoku |
|---|---|---|---|---|---|---|---|
| BTC/USD | 7.48 Neutral | 0.73 Buy | 103 Neutral | 864.12 Neutral | 43946.49 Buy | 58.72 Overbought | 43597.13 Buy |
| ETH/USD | 69.54 Buy | 0.11 Buy | 100 Neutral | 3.88 Buy | 1411.72 Sell | 3.97 Overbought | 1405.72 Buy |
| SOL/USD | -72.10 Sell | -0.82 Sell | 97 Sell | -1.16 Neutral | 61.62 Sell | -0.24 Sell | 61.87 Neutral |
| SIGN/USD | -63.44639 Sell | -0.14050 Sell | 99 Neutral | -0.00004 Sell | 0.00878 Buy | -0.00001 Sell | 0.00883 Sell |

Interpretation limits:

- CCI observations are compatible with zone-based classification but do not establish threshold inclusivity or the provider's middle-zone rule.
- PPO sign agrees with Buy/Sell in these four examples, but no near-zero Neutral example establishes whether TU uses the zero line, PPO-vs-signal, or another rule.
- Momentum values near 100 are often Neutral; 97 is Sell, but the sparse sample does not establish whether the provider uses a prior-value comparison, a ratio threshold, or a trend condition.
- AO is not sign-only: positive BTC AO is Neutral, positive ETH AO is Buy, negative SOL AO is Neutral, and near-zero negative SIGN AO is Sell. Its prior-bar/crossover behavior remains unknown.
- HMA values do not expose enough context to identify whether TU compares price to HMA, HMA(5) to HMA(9), slope, or a composite condition.
- BBP and Ichimoku likewise require their component values and trend context; a single displayed value cannot reveal the full status rule.
- The TU methodology publishes indicator names and parameter periods but does not publish these per-indicator classification formulas or final weighting. Similar-looking rules from another platform must not be substituted as TU rules.

All seven rows remain provider-facing `Unverified`. The raw 27-row handoff calculation is preserved; no status hypothesis is promoted into the 30m/1h gate. A valid calibration batch still requires explicit symbol, timeframe, and exact last-closed-candle UTC timestamp for both TU and BingX observations.

Sources:
- https://tradersunion.com/currencies/forecast/btc-usd/signals/
- https://tradersunion.com/currencies/forecast/ethusd/signals/
- https://tradersunion.com/currencies/forecast/solana/signals/
- https://tradersunion.com/currencies/forecast/sign-usd/signals/
- https://tradersunion.com/market-analysis-methodology1/



## Additional BTC 1h panel observation (2026-12-06)

A fresh public BTC/USD signal-page extraction showed the detailed technical-indicator panel refreshed at 20:45 (the page does not expose a timezone or the exact last-closed candle timestamp in the extracted text). The page FAQ identifies the detailed panel as the selected 1h timeframe. Observed values/statuses:

| Indicator | Value | TU action |
|---|---:|---|
| Ultimate Oscillator | 55.81 | Neutral |
| Bull Bear Power(13) | 35.63 | Overbought |
| Williams %R(14) | -29.75 | Neutral |
| RSI(14) | 49.04 | Sell |
| CCI(20) | 26.82 | Neutral |
| Momentum(20) | 99.00 | Neutral |
| Awesome Oscillator(5,34) | -247.48 | Neutral |
| ADX(14) | 12.78 | Neutral |
| PPO(12,26,9) | -0.12 | Sell |
| Stochastic RSI(14) | 79.28 | Buy |
| MACD(12,26) | -53.38 | Sell |
| Ichimoku(52) | 43390.60 | Sell |
| HMA(5,9) | 43301.78 | Buy |

This adds another counterexample to simplistic status mappings: StochRSI 79.28 is Buy while a prior SOL observation at 77.51 was Neutral; negative AO is Neutral; Williams %R at -29.75 is Neutral; and ADX 12.78 is Neutral. RSI 49.04 is Sell, consistent with the 50-midline hypothesis. PPO and MACD are directionally negative/Sell in this one observation, but the sample does not settle their exact formulas or near-zero handling.

The page also renders multi-timeframe selector labels (15m, 30m, 1h, 4h, 1d, 1w) and overview blocks. In the text extraction, those overview blocks show generic Neutral labels rather than timestamped per-timeframe indicator values. They are not usable as a synchronized 30m/1h numeric capture. The detailed table remains a single selected-timeframe observation, and its 20:45 page refresh time is not a substitute for the exact closed-candle timestamp required by the alignment validator. Keep all uncertain provider rows Unverified and keep the 30m/1h gate closed.

Source: https://tradersunion.com/currencies/forecast/btc-usd/signals/


## Additional BTC 1h panel observation (2026-12-06, page refresh 03:55)

A fresh extraction of the public BTC/USD signal page showed the detailed 1h technical-indicator panel refreshed at 03:55. The page FAQ identifies the detailed table as the selected 1h timeframe. The extracted page does not disclose the refresh-time timezone or the exact last-closed candle timestamp; therefore this record is not aligned to a BingX candle and must not enter the synchronized calibration batch.

| Indicator | Value | TU action |
|---|---:|---|
| PPO(12,26,9) | 0.53 | Buy |
| Ultimate Oscillator(7,14,28) | 42.95 | Neutral |
| Awesome Oscillator(5,34) | 627.04 | Neutral |
| Bull Bear Power(13) | 184.36 | Overbought |
| HMA(5,9) | 44349.87 | Neutral |
| Williams %R(14) | -28.67 | Neutral |
| CCI(20) | 79.83 | Buy |
| MACD(12,26) | 294.59 | Buy |
| Ichimoku(52) | 43950.49 | Buy |
| Stochastic RSI(14) | 60.94 | Neutral |
| RSI(14) | 66.65 | Buy |
| ADX(14) | 42.05 | Buy |
| Momentum(20) | 101.00 | Neutral |

The observation reinforces several cautions rather than calibrating new rules: positive AO at 627.04 is Neutral, so AO is not sign-only; CCI 79.83 is Buy, which does not establish a conventional +100 threshold; StochRSI 60.94 is Neutral and adds another middle-zone example; Williams %R -28.67 is Neutral; Momentum 101 remains Neutral. RSI 66.65 is Buy, consistent with the provisional 50-midline direction hypothesis. PPO and MACD are positive/Buy in this sample, but this alone does not establish their complete status rules or near-zero handling. Keep all unproven provider-facing rows Unverified and retain `status_calibrated=false`, `entry_eligible=false`.

The page also displays generic multi-timeframe overview labels, but not separate timestamped indicator values for each timeframe. The 30m selector is not a 30m numeric capture. Do not infer a 30m/1h confluence from this page.

Source: https://tradersunion.com/currencies/forecast/btc-usd/signals/

## Additional BTC 1h panel observation (2026-12-06, Russian page refresh 01:43)

A separate extraction of the Russian BTC/USD signal page showed the detailed 1h technical-indicator panel refreshed at 01:43. The page FAQ identifies the detailed table as the selected 1h timeframe. The extraction does not disclose the refresh-time timezone or the exact last-closed candle timestamp. This is therefore an unaligned observation: it remains visible as qualitative evidence but is excluded from synchronized TU/BingX calibration metrics.

| Indicator | Value | TU action |
|---|---:|---|
| CCI(20) | 165.11 | Overbought |
| Awesome Oscillator(5,34) | 406.06 | Buy |
| Ultimate Oscillator(7,14,28) | 53.37 | Neutral |
| PPO(12,26,9) | 0.21 | Buy |
| Williams %R(14) | -18.78 | Overbought |
| Bull Bear Power(13) | 259.45 | Overbought |
| HMA(5,9) | 43665.33 | Sell |
| MACD(12,26) | 136.26 | Buy |
| Ichimoku(52) | 43175.56 | Buy |
| Stochastic RSI(14) | 98.78 | Overbought |
| RSI(14) | 61.49 | Buy |
| ADX(14) | 20.53 | Buy |
| Momentum(20) | 101.00 | Neutral |

This capture adds further counterexamples to simple provider-status mappings. Williams %R -18.78 is Overbought, while a previous BTC observation at -20.07 was Sell and another at -28.67 was Neutral; the boundary and transition behavior remain unresolved. AO +406.06 is Buy, whereas another BTC capture showed the larger positive value +627.04 as Neutral, so AO cannot be classified by sign alone. ADX 20.53 is Buy while other observations around 18–19 were Neutral, but this is insufficient to identify a threshold and does not reveal the provider's directional inputs. HMA 43665.33 is Sell, further warning against inferring a composite status from a simplistic HMA5/HMA9 crossover. StochRSI 98.78 is Overbought, but its middle-band labels remain contradictory. These records are not timestamp-aligned and must not be pooled as a calibration batch.

No provider-facing status rule is promoted from this observation. Keep uncertain rows `Unverified`, with `status_calibrated=false` and `entry_eligible=false`. The 30m selector and generic multi-timeframe overview do not expose separate timestamped 30m/1h numeric rows; no confluence is inferred.

Source: https://tradersunion.com/ru/currencies/forecast/btc-usd/signals/


## Higher-timeframe archive derivation (research only)

The candle archive currently contains native BingX 15m and 1h candles for
BTC-USDT, ETH-USDT, SOL-USDT, HYPE-USDT and INJ-USDT. The replay workflow now
derives 30m, 4h and 1d bars from the 15m archive before calculating its
latest-closed-candle snapshots.

Derivation rules:

- UTC-aligned buckets only: 2 × 15m = 30m, 16 × 15m = 4h, 96 × 15m = 1d.
- Every constituent 15m candle must exist exactly once. Partial edge buckets
  and buckets with missing constituents are omitted, never interpolated.
- OHLC uses first open, maximum high, minimum low and last close. Volume,
  quote volume and trade count are summed. Taker-buy volume is left blank if
  any constituent value is unknown.
- The derivation manifest records source/output SHA-256, source/derived bar
  counts and skipped incomplete buckets. Derived files retain BingX source
  provenance but are not native exchange downloads.
- 5m cannot be derived from 15m. 1w is not synthesized because its exchange
  boundary must be established independently.

The snapshot runner above reports the latest closed state for each
symbol/timeframe. A separate vectorized historical runner is now available and
is executed by the same research workflow; see "Per-candle historical indicator
replay" below. Neither runner performs a strategy backtest. The TU provider
parity gate remains closed: all TU rows are uncalibrated and entry-ineligible.


## Per-candle historical indicator replay

The separate research module `astra_bot/research/tu_indicator_history.py` computes the
27 raw indicator value/status series in one vectorized pass over the closed candle
history. It emits one row per eligible candle, rather than recalculating the entire
prefix for every historical timestamp. Every row includes the candle open/close UTC
timestamps, close price, 27 `value__*` columns, 27 raw `status__*` columns, and
provider-facing `tu_status__*` columns. The provider projection includes the 12
moving-average rows and 13 technical rows; unsupported TU status mappings remain
`Unverified`. All rows explicitly set `tu_status_calibrated=false` and
`entry_eligible=false`.

Run it after the candle archive and complete higher-timeframe derivation are
available:

```bash
python scripts/replay_tu_indicator_history.py \
  --archive-dir data/bingx_usdm \
  --output-dir data/bingx_usdm/indicator_history \
  --manifest data/bingx_usdm/indicator_history_manifest.json \
  --timeframes 15m,30m,1h,4h,1d
```

The runner rejects missing source files and any detected source candle gaps. It
respects the closed-candle guard and accepts an optional UTC `--decision-time`.
Compressed CSV output contains the historical indicator state for each candle;
the JSON manifest records source coverage, row counts, output SHA-256 hashes, and
the explicit non-calibrated/non-entry-eligible status.

The replay is a deterministic indicator-history dataset, **not a strategy
backtest**. It does not simulate entries, exits, fees, slippage, funding, leverage,
liquidation, position sizing, or portfolio drawdown. It also does not establish
numerical or status parity with Traders Union. A later strategy backtest must use
only information available at each decision timestamp and separately apply the
BingX USDT-M execution-cost and funding model.

## Live detailed TU panel capture

The read-only adapter now reads the visible page tables rather than relying on the old data-* selectors: six MA periods are expanded into 12 SMA/EMA rows, and the technical table is parsed into its 13 named indicator rows, each with the displayed numeric value and status. The aggregate MA/technical vote counts and Forecast are retained separately. Unknown or duplicate row labels, non-finite values, missing rows, and unsupported statuses fail closed.

Run locally in an environment that can access Traders Union:

```bash
pip install playwright PyYAML
python -m playwright install chromium
python scripts/capture_tu_indicator_panels.py --output data/tu_panel_captures/latest.json
```

The optional GitHub Actions capture workflow is manual-only. A direct Playwright attempt from GitHub-hosted runners was blocked by Cloudflare for all five TU pages; the failure is recorded as an access limitation, not missing market data. Public rendered page fetches can expose the default active timeframe, but they do not prove that the 30m/1h controls were switched.

Each capture stores its own UTC fetch time and the page's displayed Real-time Data clock label. TU does not expose a provider candle-close UTC timestamp in this table, so provider_bar_close_time_utc remains null and alignment_verified=false. A fetch timestamp is not a substitute for a bar-close timestamp. These captures can be used to investigate formulas and status labels, but they cannot yet pass the synchronized TU/BingX calibration gate or feed strategy votes. status_calibrated=false and entry_eligible=false remain hard-coded.
