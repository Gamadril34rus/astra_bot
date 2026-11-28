# Traders Union technical-vote integration

## Current scope

This change introduces pure consensus primitives only. It does not fetch TU,
create orders, alter the existing Zeus execution path, or change leverage,
HALT, VST, or REAL flags.

The confirmed existing DEMO feed universe is BTC-USDT, ETH-USDT, SOL-USDT,
HYPE-USDT, and INJ-USDT.

## Vote model

For each symbol, preserve two independent source buckets on each timeframe:

- Moving Averages: Buy / Neutral / Sell counts.
- Technical Indicators: Buy / Neutral / Sell counts.

The entry gate combines the two buckets only after retaining both in the
journal payload. The strict share is direction votes divided by *all* votes,
including Neutral. Directional-only share is diagnostic and must not gate an
entry. Both 30m and 1h must point in the same direction and each strict share
must be at least 0.62.

A repeated poll with an identical vote payload is not a new signal. Use the
content fingerprint to suppress duplicate processing while still recording
poll timestamps/health separately.

## Verified TU page behavior

The Technical Indicators timeframe control changes the displayed counts
dynamically in JavaScript; the URL does not change when selecting 30m/1h.
Appending `?timeframe=30m` does not switch the selected timeframe.
A browser check of ETH/USD returned:

| Timeframe | Bucket | Buy | Neutral | Sell |
|---|---|---:|---:|---:|
| 30m | Moving Averages | 4 | 0 | 8 |
| 30m | Technical Indicators | 1 | 4 | 8 |
| 1h | Moving Averages | 3 | 0 | 9 |
| 1h | Technical Indicators | 3 | 5 | 5 |

No TP/SL prices were visible in the inspected signal panel. Do not invent
targets or assume the page always supplies them.

## Remaining integration work

1. Identify the exact public request/response used by the TU page's timeframe
   selector. The static page response is insufficient: it returns a default
   timeframe and query-string guesses do not change it.
2. Build a read-only adapter for the five existing symbols, with strict
   schema validation, timeouts, retry/backoff, and per-symbol error isolation.
3. Persist raw normalized counts, timestamps, fingerprints, source freshness,
   and parse failures in a TU-specific journal. Do not repeatedly count an
   unchanged snapshot.
4. Implement three isolated virtual portfolios (TU_ONLY, ASTRA_ONLY,
   ASTRA_TU) with separate positions, balance/equity, fees, funding, exits,
   and statistics. The existing channel feed remains unchanged during shadow
   validation.
5. Validate BingX USDT-M symbol mapping, liquidity, spreads, candle history,
   fees, and funding before adding any universe member beyond the five.
6. Only after the provider adapter and portfolio tests pass should the TU_ONLY
   signal be connected to the existing VST order path. REAL remains disabled.

## Risk and execution invariants

- Existing VST settings remain unchanged: leverage override 6x, max leverage 10x.
- Existing PF/day/week HALT bypass remains as explicitly configured by owner.
- No new global HALT is introduced by this module.
- REAL/mainnet must remain disabled.
- TU vote shares are indicator consensus, not calibrated win probabilities.
- All execution prices, candles, funding, fees, and fills come from BingX USDT-M.

## CI baseline repair discovered during implementation

The first quality-gates run exposed a pre-existing broken baseline: commit
`03f469ee` (24 Nov, strategy restriction) replaced
`astra_bot/decision/trading_engine.py` with the literal
`TOO_LARGE_USE_FILE`. This caused broad pytest collection failures and made
the module unimportable. The source was restored from the direct parent of
that commit. The already-merged `force_pattern_only.apply()` hook in
`scripts/run_bot.py` continues to restrict that legacy paper pipeline to
`Pattern4hRetestStrategy`; no strategy zoo is re-enabled by this restoration.

The separate `zeus-paper-clock.yml` workflow has `workflow_dispatch` only
and is not started by this PR. No paper or VST workflow was dispatched.
The live VST clock and its owner-configured settings are untouched.
