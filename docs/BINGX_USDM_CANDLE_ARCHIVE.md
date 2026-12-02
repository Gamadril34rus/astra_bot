# BingX USDT-M candle archive

This archive uses the public BingX swap v3 kline endpoint through the repository's
BingXClient. It is perpetual-futures OHLCV, not Binance spot candles.

## Scope

- Symbols: BTC-USDT, ETH-USDT, SOL-USDT, HYPE-USDT, INJ-USDT.
- Default archive timeframes: 5m, 15m, 1h, 4h, 1d. This is the downloader's
  historical research coverage set, not the active live signal stack. The current
  live VST feed uses closed 4h candles for `channel_boundary`; `multi_top_breakdown`
  evaluates 4h structure and falls back to 1h when 4h is silent. Do not interpret
  5m/15m archive coverage as active 5m/15m signal trading.
- 1m is supported by the downloader as an explicit workflow-dispatch override,
  but is not in the default archive: it appears in the generic project candle
  config, not the active Zeus decision timeframe tuple, and multiplies history
  size/API cost substantially. 3m and other exchange intervals are not in the
  active strategy config.
- Initial history request starts at 2021-01-01 UTC. The actual first bar is the
  earliest bar BingX returns for each contract.
- Only closed candles are written. The current still-open candle is excluded.
- CSV rows are keyed by candle open_time (milliseconds UTC) and kept in ascending
  order. Existing values are immutable; a changed value for an existing timestamp
  is a hard error, not a silent overwrite.
- The manifest records actual coverage, last closed bar, gaps, and API page counts.

## Optional fields and missingness

The documented BingX v3 kline payload contains OHLCV and candle time, but does not
provide quote-asset volume or trade count. The archive keeps compatibility columns
for these fields and writes them as blank when the client model only has its zero
defaults. Blank means unknown, not zero activity. Existing historical rows are
not rewritten; legacy zero-filled values remain unchanged under the immutable-bar
rule. Taker-buy fields are also blank unless the source actually supplies them.

## Operation

Workflow: .github/workflows/bingx-usdm-candle-archive.yml

1. A scheduled run is strictly incremental. If the manifest exists, it appends
   only missing closed bars using the timeframe set recorded in the manifest.
2. If the manifest is absent, the scheduled run exits before archive import or
   any BingX request. It never infers permission for a full historical backfill
   from an empty archive. A manual mode=daily dispatch without a manifest is
   rejected by both the workflow and downloader before client initialization.
3. A full initial archive requires an explicit workflow_dispatch with
   mode=initial by the repository owner. The workflow compares github.actor with
   github.repository_owner and rejects every other initiator before the downloader.
4. The initial default timeframe set is 5m/15m/1h/4h/1d; a manual initial
   dispatch can explicitly add 1m. Later daily runs inherit the timeframe set
   recorded in the manifest unless explicitly overridden.
5. If the manifest reports gaps or a data conflict, investigate and plan a
   controlled repair separately. Daily mode does not rewrite old bars or hide
   missing intervals.

The workflow uses only public market-data requests. It requires no API key and
has no trading, account, order, or position permissions.
