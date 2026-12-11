# BingX USDT-M candle archive

This archive uses the public BingX swap v3 kline endpoint through the repository's
BingXClient. It is perpetual-futures OHLCV, not Binance spot candles.

## Scope

- Symbols: BTC-USDT, ETH-USDT, SOL-USDT, HYPE-USDT, INJ-USDT.
- Default archive timeframes: 5m, 15m, 30m, 1h, 4h, 1d, 1w. This is the downloader's
  historical research coverage set, not the active live signal stack. The current
  live VST feed uses closed 4h candles for `channel_boundary`; `multi_top_breakdown`
  evaluates 4h structure and falls back to 1h when 4h is silent. Do not interpret
  5m/15m archive coverage as active 5m/15m signal trading.
- 1m is supported by the downloader as an explicit workflow-dispatch override,
  but is not in the default archive: it appears in the generic project candle
  config, not the active Zeus decision timeframe tuple, and multiplies history
  size/API cost substantially. 3m and other exchange intervals are not in the
  active strategy config.
- Initial history request starts at 2021-01-01 UTC. Empty pages are skipped only
  while their entire requested range is before the verified contract listing
  timestamp. The first page crossing listing must contain every expected candle
  from listing onward; every later page must be complete. An empty page or missing
  candle after listing is treated as unavailable/incomplete BingX history and fails
  closed. The manifest records the verified launch and first listed candle times.
  The earliest returned candle is not automatically proof of complete history.
- Native weekly bars are aligned to Monday 00:00 UTC. The archive cursor and replay
  validator use that explicit weekly anchor rather than Unix-epoch multiples.
- Only closed candles are written. The current still-open candle is excluded.
- CSV rows are keyed by candle open_time (milliseconds UTC) and kept in ascending
  order. Existing values are immutable; a changed value for an existing timestamp
  is a hard error, not a silent overwrite.
- The manifest records actual coverage, last closed bar, gaps, and API page counts.
- The initial default set is intentionally paced at 0.6 requests/second (`BINGX_ARCHIVE_QPS`), below the documented 1 request/second kline endpoint limit. With a conservative 1,000-row request page and a 2021-01-01 start, the seven-timeframe, five-symbol default set is approximately 5,020 pages / 2 hours 20 minutes as of 2026-12-05; the workflow timeout is 6 hours. Actual runtime depends on listing dates, response latency, and cooldown retries. Sources: [BingX API kline reference](https://github.com/BingX-API/api-ai-skills/blob/main/skills/swap-market/api-reference.md#6-kline--candlestick-data), [BingX API rate-limit update](https://bingx.com/en/support/articles/31103871611289-bingx-api-rate-limitini-y%C3%BCkseltiyor).

## Operation

Workflow: .github/workflows/bingx-usdm-candle-archive.yml

The workflow explicitly sets `BINGX_ARCHIVE_QPS=0.6`. The downloader's local default
remains 0.2 requests/second for manual/local runs unless the environment overrides it.

GitHub scheduled workflows run only from the repository's default branch. On
`research/tu-indicator-reconstruction`, a push that changes the archive workflow or
downloader explicitly starts a daily incremental archive run. If the branch has no
committed manifest yet, the workflow first seeds it from the verified historical
BingX artifact `13881448651`. Existing symbol/timeframe files are updated
incrementally; each newly introduced native 5m symbol/timeframe is backfilled from
the configured start date through the latest closed candle. Only the known
pre-listing portion may be skipped; any unavailable history after listing stops the
archive instead of being silently labeled pre-listing. This does not re-download
the existing 15m/1h history. The pinned artifact
is a known BingX USDT-M candle archive; its bundled legacy funding data must not be used.
For later manual refreshes without a code change, the repository owner can use
**Actions → BingX USDT-M candle archive → Run workflow**, select this branch, and
choose `mode=daily`. The TU replay workflow then runs on the resulting archive push.
Its report lists the actual replay timeframes; if any of the five native 5m files
are missing, it emits a warning and excludes 5m rather than synthesizing it from 15m.

1. A scheduled run is strictly incremental. If the manifest exists, it appends
   only missing closed bars using the timeframe set recorded in the manifest,
   plus required native research intervals introduced later. The 5m interval is
   now added automatically even when an older manifest predates 5m coverage.
2. If the manifest is absent, the scheduled run exits before archive import or
   any BingX request. It never infers permission for a full historical backfill
   from an empty archive. A manual mode=daily dispatch without a manifest is
   rejected by both the workflow and downloader before client initialization.
3. A full initial archive requires an explicit workflow_dispatch with
   mode=initial by the repository owner. The workflow compares github.actor with
   github.repository_owner and rejects every other initiator before the downloader.
4. The initial default timeframe set is 5m/15m/30m/1h/4h/1d/1w; a manual initial
   dispatch can explicitly add 1m. Daily runs preserve every timeframe recorded
   in the manifest and add native 5m if it is absent. 5m is fetched directly from
   BingX; it is never synthesized from 15m candles.
5. If the manifest reports gaps or a data conflict, investigate and plan a
   controlled repair separately. Daily mode does not rewrite old bars or hide
   missing intervals.

The workflow uses only public market-data requests. It requires no API key and
has no trading, account, order, or position permissions.


### Legacy 5m archive validation

If a daily run finds an existing native 5m CSV whose manifest coverage lacks the verified contract-launch and first-listed-candle timestamps, it performs a full-history rebuild from the configured archive start. This handles a file created by an older queued workflow before strict post-listing checks were deployed. The rebuild fails closed on any missing post-listing candle; it does not silently retain or bless an incomplete legacy 5m series. Existing verified 15m/1h series remain incremental.


### Pre-listing request optimization

For a new or fully rebuilt series, the downloader now advances its first request directly to the first aligned candle at or after the verified contract launch timestamp. It records the skipped pre-listing bar count without issuing empty API requests for dates when the contract did not exist. Missing candles from the first listed candle onward still fail closed.


### Native 5m provider-retention discovery

A newly added or force-rebuilt native 5m series does not assume that the public
kline endpoint exposes history back to the contract launch or the general
2021-01-01 archive floor. Before downloading, the collector probes exact closed
5m timestamps and binary-searches the earliest contiguous candle exposed by
BingX. It verifies the immediately preceding timestamp is unavailable, then
downloads forward from the discovered boundary. Every candle from that boundary
to the latest closed candle is still validated; any missing post-boundary candle
fails closed. The manifest distinguishes contract pre-listing bars from bars
older than the provider's 5m history boundary and records the discovered UTC
start plus probe count. This is native BingX 5m data only; no 5m candles are
synthesized from 1m or 15m data. Existing verified 5m archives remain incremental
and are not re-probed on each daily run.
