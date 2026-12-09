# TU backtest mechanics: research only

This engine is an execution/accounting harness, not a TU strategy implementation.
It does not fetch TU data, infer Forecast votes, create signals, or enable orders.

## Signal contract

A signal must contain:
- `available_at_ms`: UTC epoch milliseconds when all source candles are closed and the signal is known;
- `side`: `long` or `short`;
- `status_calibrated`: must be exactly `true`;
- `entry_eligible`: must be exactly `true`.

Uncalibrated or ineligible signals are rejected. The current reconstructed TU history
still sets both eligibility fields to false, so it cannot produce accepted trades.
Do not override those fields merely to obtain backtest results.

## Market data contract

The engine consumes native BingX USDT-M perpetual swap 15m candles only. Every bar must be
exactly 15 minutes and the series must be gap-free; incomplete candle sequences are rejected.
The candle fields are
`open_time_ms`, `close_time_ms`, `open`, `high`, `low`, and `close`.
Funding rows use `funding_time_ms` and `funding_rate` from the BingX funding archive.
Signal availability is matched to the first 15m candle opening at or after that time.
This avoids entering on the candle that generated the signal.

## Execution and accounting assumptions

- One unit of base quantity per trade; PnL and costs are reported per unit.
- This is not a leveraged account simulator: margin, liquidation, order-book depth,
  partial fills and position sizing are not modeled. Do not interpret its returns as
  account-equity returns or use them to approve a live strategy.
- Stop and take-profit distances are explicit config inputs, not inferred TU levels.
- If stop and target are both touched in one OHLC candle, stop is filled first.
- Stop gaps fill at the worse opening price; target gaps fill at the better opening price.
- Maximum hold must be a whole number of 15m bars and cannot exceed nine hours.
- Fees default to 0.05% per side, matching the operator-provided BingX taker fee.
  Change this only when the tested maker/taker execution mix is documented.
- Slippage defaults to zero because no measured slippage series has been supplied.
  Zero is a neutral placeholder, not a claim that execution has no slippage.
- Positive funding is paid by longs and received by shorts. Funding is charged only
  when the funding timestamp falls strictly after entry and at or before exit.
  The mark is the latest completed candle close at or before the funding timestamp;
  missing marks stop the run rather than silently dropping a funding charge.
- Concurrent positions are not opened. A later signal is skipped until the prior
  trade exits. Same-candle duplicate entries are also skipped.
- PF, expectancy and drawdown use each trade's net return on entry notional; monthly
  summaries group trades by UTC exit month. Per-unit quote PnL and costs are also retained.

## Current status

The engine is deliberately not wired to reconstructed TU votes. TU provider snapshots,
provider-bar alignment, formula/status calibration, and Forecast parity are still
missing. A mechanics test passing proves only that accounting and fill rules behave
as specified; it does not prove TU signal parity or profitability.

No runtime trading configuration is read or changed. `trading_enabled` is always
reported as false.
