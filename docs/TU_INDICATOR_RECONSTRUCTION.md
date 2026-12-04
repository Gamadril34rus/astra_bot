# TU indicator reconstruction (research only)

This module ports the indicator inventory from the Grok transfer package into ASTRA as a calculation library. It is not connected to the live signal path.

## Scope

- Input: caller-supplied BingX USDT-M perpetual OHLCV candles.
- Output: 27 indicator rows: 12 simple/exponential moving averages and 15 technical-indicator rows.
- Every row contains a value, a status, a group, and its parameters.
- The snapshot summary is explicitly a hypothesis. Traders Union's exact weights and Forecast aggregation are unpublished.
- No exchange fetch, credentials, order placement, signal routing, leverage, sizing, or REAL/VST setting is part of this module.

## Data contract

Pass candles in chronological or timestamp-sortable form. Each candle must contain positive `open`, `high`, `low`, and `close`; `volume` is optional. For a point-in-time decision, every candle must also contain `close_time`. A candle is included only when `close_time <= decision_time`.

At least 1,000 closed candles are required. This is deliberate: MA200 must be present and EMA200 needs roughly five periods of history to reduce initialization bias. Missing history raises an error instead of silently turning MA200 into Neutral.

## Indicator inventory

- Moving averages: SMA and EMA 5, 10, 20, 50, 100, 200.
- Oscillators / technical indicators: RSI(14), MACD(12,26,9), StochRSI(14,3,3), CCI(20), Williams %R(14), Momentum(20), Ultimate Oscillator(7,14,28), Awesome Oscillator(5,34), PPO(12,26,9), HMA(5), HMA(9), ADX(14), Bull Power(13), Bear Power(13), Ichimoku(9,26,52).

Wilder smoothing is used for RSI and directional movement. HMA uses weighted moving averages. The visible Ichimoku cloud at the decision candle uses spans calculated 26 candles earlier and projected forward; no future Chikou value is used.

## Status and aggregation caveats

Status thresholds are conventional approximations, not verified TU source code. For example, RSI uses 70/30 zones, StochRSI 80/20, CCI +100/-100, Williams %R -20/-80, and ADX below 20 is Neutral. Other indicators use directional comparisons.

The overall hypothesis counts Oversold with Buy and Overbought with Sell, then requires a lead greater than two votes. This is a transparent research baseline only; do not describe it as TU's official Forecast.

## Validation still required

1. Capture TU and BingX values/statuses at the same UTC decision instant for BTC, ETH, SOL, HYPE, and INJ across 15m, 1h, and 4h.
2. Compare raw indicator values separately from status labels and the final Forecast.
3. Investigate systematic differences caused by exchange price source, candle close boundaries, rounding, and formula conventions.
4. Only after calibration, run a walk-forward event-driven backtest with BingX fees, funding, slippage, and out-of-sample splits.

A successful unit test proves deterministic code behavior, not equivalence to TU or profitability. This module must remain research-only until those validation steps are complete.
