# Traders Union technical-vote integration

## Active data path

The branch also restores `astra_bot/research/tu_indicator_reconstruction.py`,
which is required by the existing TU indicator-history research tests and was
missing from the current master baseline.

The VST TU poller now reads the JSON informer endpoint used by the public
Traders Union technical-analysis page:

`https://quotes.tradersunion.com/api/v3/informer/technical-analysis/detailed/?symbol={slug}`

This is a read-only page-backed endpoint, not a documented or guaranteed
public developer API. Its availability and schema can change without notice.
The adapter does not bypass Cloudflare, rotate identities, use browser
automation, or access authenticated/private endpoints. If the endpoint denies
requests or its schema changes, the poller records per-symbol errors and the
existing VST position-management clock continues.

## Supported BingX USDT-M symbols

| BingX symbol | TU API slug | ticker_id |
|---|---|---:|
| BTC-USDT | `btc-usd` | 149 |
| ETH-USDT | `eth-usd` | 150 |
| SOL-USDT | `solana` | 201 |
| HYPE-USDT | `hype-usd` | 472 |
| INJ-USDT | `inj-usd` | 283 |

The adapter validates the returned `ticker_id`, both timeframe objects
(`m30` and `h1`), exactly 12 MA votes, exactly 13 technical-indicator votes,
and the expected inventory of 13 indicator types plus the moving-average
metadata row. Unsupported symbols or incomplete payloads fail closed.

## Vote model and decision gate

For each timeframe the adapter preserves two buckets:

- Moving Averages: Buy / Neutral / Sell (12 votes).
- Technical Indicators: Buy / Neutral / Sell (13 votes).

The consensus module combines these buckets while retaining the source
breakdown. Neutral votes remain in the denominator. A candidate requires the
same direction on both 30m and 1h, with strict share at least 0.62 on each
timeframe. Weekly AI commentary is not part of this gate.

The endpoint response contains both timeframes in one payload, so the two
snapshots are captured atomically from the same HTTP response. TU does not
publish an exact provider candle-close timestamp in this payload. The adapter
therefore records `provider_bar_close_time_utc=null` and
`alignment_verified=false`; it does not fabricate timestamp alignment.

## Poller and persistence

`scripts/poll_tu_signals.py`:
- polls the five supported symbols concurrently, isolating per-symbol errors;
- fingerprints normalized 30m/1h vote buckets and journals only changed
  snapshots;
- records each symbol's local UTC response-capture time separately;
- writes `models/tu_signal_latest.json`,
  `models/tu_signal_state.json`,
  `models/tu_signal_journal.jsonl`, and
  `models/tu_signal_poll_status.json`.

The VST workflow runs this poller as a bounded, best-effort step before the
live clock. The poller is read-only and cannot create or modify exchange
orders. `aiohttp` is already part of the core requirements; no browser
installation is needed for this data path.

## BingX candidate and execution path

`astra_bot/decision/tu_demo_feed.py` reads fresh TU snapshots and BingX
USDT-M 15m candles. It anchors entry, stop, and target calculations to the
latest confirmed 15m candle, never the currently forming candle. The existing
VST arm executor remains responsible for actual fill pricing, exchange
constraints, and order placement.

TU candidates are independent of ASTRA's 4h volume-zone trade filter. The
channel strategy retains its existing filter. TU still uses the existing
candidate risk/target rules and net reward-to-risk floor; this patch does not
change leverage, sizing, fees, funding handling, exit management, or order
execution semantics.

## Safety invariants

- Workflow flags remain `TU_DEMO_ENABLED=1`, `ZEUS_VST=1`,
  `ZEUS_MAINNET=0`; live-clock execution remains VST-only.
- No changes are made to exchange credentials, leverage, position sizing,
  global risk settings, or order routing.
- REAL/mainnet remains OFF.
- API failures produce no TU candidates; the existing channel feed and
  position-management path continue.
- The API payload's missing provider close timestamp remains explicitly
  unknown. No false alignment claim is written to the journal.
