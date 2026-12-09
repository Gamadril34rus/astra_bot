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

## Archive CSV adapter and CLI

The checked-in BingX archive uses columns `open_time`, `open_time_utc`, `open`,
`high`, `low`, `close`, plus volume fields. The adapter maps `open_time` to
`open_time_ms` and derives `close_time_ms = open_time_ms + 900000`; it then rejects
duplicate timestamps and any gap or overlap. It does not resample another timeframe.

Funding input is `data/bingx_usdm/funding/funding_rates.csv`, filtered by symbol.
External signal CSV must contain exactly these required columns:
`symbol,available_at_ms,side,status_calibrated,entry_eligible`.
Boolean fields accept only literal `true` or `false`. The adapter does not generate
signals or upgrade false calibration flags.

Example invocation (stop and target are research assumptions and must be explicitly chosen):

```bash
python scripts/backtest_tu_research_proxy.py \\
  --signals-csv /path/to/external_signals.csv \\
  --stop-pct 0.01 --take-profit-pct 0.02 \\
  --slippage-rate 0.001
```

The example values are illustrative CLI syntax, not recommended strategy parameters.
The report is written to `reports/tu_research_proxy.json` by default, with separate
results per symbol. No calibrated TU signal CSV currently exists in this branch, so
a meaningful TU strategy run remains blocked on provider capture and calibration.

## Current status

The engine is deliberately not wired to reconstructed TU votes. TU provider snapshots,
provider-bar alignment, formula/status calibration, and Forecast parity are still
missing. A mechanics test passing proves only that accounting and fill rules behave
as specified; it does not prove TU signal parity or profitability.

No runtime trading configuration is read or changed. `trading_enabled` is always
reported as false.
