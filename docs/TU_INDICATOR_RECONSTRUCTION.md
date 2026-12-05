# TU indicator reconstruction (research only)

This module implements the ASTRA TU research specification as a calculation library. It is an independent approximation, not a verified copy of TU's private implementation. It is not connected to the live signal path.

## Scope

- Input: caller-supplied BingX USDT-M perpetual OHLCV candles.
- Output: 27 indicator rows: 14 moving averages (SMA/EMA/HMA) and 13 technical-indicator rows.
- Every row contains a value, a status, a group, its parameters, and a formula description. The manifest includes the last closed candle timestamp and a hash of the exact OHLCV snapshot.
- The snapshot summary is explicitly a hypothesis. Traders Union's exact weights and Forecast aggregation are unpublished.
- No exchange fetch, credentials, order placement, signal routing, leverage, sizing, or REAL/VST setting is part of this module.

## Data contract

Pass candles in chronological or timestamp-sortable form. Each candle must contain positive `open`, `high`, `low`, and `close`; `volume` is optional. For a point-in-time decision, every candle must also contain `close_time`. A candle is included only when `close_time <= decision_time`.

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

- Moving averages: SMA and EMA 5, 10, 20, 50, 100, 200.
- Impulse: MACD(12,26,6), Momentum(20), PPO(6,9), Awesome Oscillator(5,34).
- Oscillators: RSI(14), Williams %R(14), StochRSI(14), CCI(20), Ultimate Oscillator(7,14,28).
- Trend strength: ADX(14), Bull Power(13), Bear Power(13).
- Cloud/context: Ichimoku(9,26,52).
- Trend / averages: SMA and EMA 5, 10, 20, 50, 100, 200; HMA 5 and 9.

Wilder smoothing is used for RSI and directional movement. It is initialized with the SMA of the first 14 valid observations, then updated with the classic recurrence: previous × 13/14 + current / 14. ADX preserves the directional-indicator warm-up and does not feed artificial zero values into its initial DX average. HMA uses weighted moving averages. The visible Ichimoku cloud at the decision candle uses spans calculated 26 candles earlier and projected forward; no future Chikou value is used.

Formula conventions are recorded on every output row. Momentum is implemented as `100 * Close / Close[20]` (100 is neutral), not the alternate raw-difference Momentum definition. MACD uses EMA(12/26) with EMA(6) signal; PPO uses EMA(6/9). Bull/Bear Power use EMA(13). These are explicit reconstruction choices and must be checked against a contemporaneous TU panel before claiming equivalence.

## Status and aggregation caveats

The periods above follow the ASTRA TU research specification. StochRSI is calculated as raw %K over RSI(14), then %K=SMA(raw %K,3) and displayed %D=SMA(%K,3). The 3/3 smoothing, indicator status thresholds, and some signal interpretations remain explicit assumptions until verified against TU's displayed settings. Status thresholds are conventional approximations, not verified TU source code. For example, RSI uses 70/30 zones, StochRSI 80/20, CCI +100/-100, Williams %R -20/-80, and ADX below 20 is Neutral. Other indicators use directional comparisons.

No combined Forecast is produced. Correlated impulse indicators (MACD, PPO, Momentum, and AO) are not independent votes; counts are reported by TU-comparable panel only. Market direction, risk, sentiment, and structure must remain separate blocks.

## Validation still required

1. Capture TU and BingX values/statuses at the same UTC decision instant for BTC, ETH, SOL, HYPE, and INJ across 5m, 15m, 30m, 1h, 4h, 1d, and 1w.
2. Compare raw indicator values separately from status labels and the final Forecast.
3. Investigate systematic differences caused by exchange price source, candle close boundaries, rounding, and formula conventions.
4. Only after calibration, run a walk-forward event-driven backtest with BingX fees, funding, slippage, and out-of-sample splits.

A successful unit test proves deterministic code behavior, not equivalence to TU or profitability. This module must remain research-only until those validation steps are complete.
