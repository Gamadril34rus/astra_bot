# Traders Union technical-vote integration

## Current implementation

This branch now contains:
- Pure 30m/1h consensus calculations and strict vote-share gating.
- A read-only Playwright adapter that selects the visible TU timeframe controls
  and reads the widget's count attributes.
- The five verified TU page slugs for the current BingX DEMO feed.
- A poll script that writes changed snapshots only, deduplicates unchanged
  content by fingerprint, and records per-symbol source errors.

The adapter and poller do not call BingX, create orders, or change the live
execution path. The poller is attached as a read-only step to the externally
dispatched VST workflow. The repository workflow itself is `workflow_dispatch`-
only; the owner-configured external scheduler currently dispatches it about every
10 minutes. Browser installation and polling are both continue-on-error, so a TU
failure cannot block the VST clock.

## Current provider availability

As of 2026-12-04 21:21 UTC (latest committed poll state), all five configured TU pages return a Cloudflare
access-denied page instead of the technical-analysis widget. The observed title
is `Attention Required! | Cloudflare`, and the page body states that access to
tradersunion.com has been blocked. This is a provider access block, not evidence
that the DOM selectors changed.

The latest poll state at `2026-12-04T21:21:38+00:00` records:
- `successful_symbols=[]`;
- `snapshots={}`;
- five per-symbol errors with page title, URL, and body excerpt.

There are no valid or stale cached vote snapshots available to the execution
path. TU consensus therefore fails closed and cannot produce a TU_ONLY entry.
Do not bypass Cloudflare, rotate identities, or probe undocumented private
endpoints. No documented public API for these raw 30m/1h Moving Average and
Technical Indicator vote counts was identified during this audit. Search-indexed
page snippets are not a live data source.

The separate TU Free Crypto Signals product is not an equivalent replacement
for this integration: it exposes a different signal product and its own
timeframe/target methodology, not the raw MA + indicator vote buckets required
by the 62% strict-share gate. Do not switch to it without explicit owner approval.

Resume TU_ONLY integration only when TU provides an approved API/allowlist or
another owner-approved source can supply verifiable raw 30m/1h vote counts.

## Supported symbols and official page slugs

| BingX USDT-M symbol | TU page slug | TU page |
|---|---|---|
| BTC-USDT | `btc-usd` | `/currencies/forecast/btc-usd/signals/` |
| ETH-USDT | `ethusd` | `/currencies/forecast/ethusd/signals/` |
| SOL-USDT | `solana` | `/currencies/forecast/solana/signals/` |
| HYPE-USDT | `hype-usd` | `/currencies/forecast/hype-usd/signals/` |
| INJ-USDT | `inj-usd` | `/currencies/forecast/inj-usd/signals/` |

The page slugs are not mechanically derived from BingX symbols. Keep the
explicit mapping in `tu_signal_source.py`; do not construct URLs from ticker
names.

## DOM adapter

The current Playwright adapter reads the rendered widget under
`#technical-analysis-detailed`. It locates timeframe controls through
`.timeframe-control > div`, verifies the active control by its visible label,
and reads the selected control's `data-tooltip` marker as an independent
30m/1h check.

When switching intervals, the adapter snapshots the rendered table text
before clicking. It then waits for both the requested control to become active
and the table contents to change before parsing. This avoids pairing a newly
active button with stale values from the previous interval. If the table text
does not change, the capture fails closed; it does not assume that the click
succeeded.

Aggregate counts are read from the visible
`.ta-wg-tables__item` sections titled `Moving Averages` and
`Technical Indicators`. The parser reads the displayed Buy / Neutral / Sell
labels and numeric text, validates all three counts, and preserves the two
buckets independently. It also requires both sections to expose a non-empty
`Real-time data` refresh label and rejects the snapshot unless the two labels
match after trimming whitespace and case-folding. The refresh label is only a
cross-block consistency check: it does not establish a provider candle-close
timestamp, candle alignment, or absolute data freshness. The parser does not
depend on `data-*count` attributes.

The detailed panel is read separately:
- `table.ta-wg-table-2`: six MA periods, each expanded into SMA and EMA rows.
- `table.ta-wg-table`: thirteen named technical-indicator rows.
- `.ta-wg__summary-body`: the displayed Forecast text, retained as evidence
  only and never treated as an extra vote.

Unknown or duplicate row names, missing rows, invalid/non-finite values,
unsupported statuses, timeframe mismatches, or missing/mismatched aggregate
refresh labels reject the detailed capture. The two published aggregate
sections must expose the same non-empty `Real-time data` label after trimming
whitespace and case-folding. This is only a cross-block consistency check; it
does not prove candle-close alignment or absolute freshness. Forecast text is
ancillary commentary: it is preserved when present but is optional and is
never counted as an indicator vote. Aggregate vote snapshots and detailed rows
are stored separately because the live published aggregate totals are not
assumed to be the sum of the reconstructed 12+13 rows.

## Candidate freshness and alignment gate

The poller writes each symbol snapshot with `capture_time_utc`,
`provider_bar_close_time_utc=null`, and `alignment_verified=false`.
Capture time is the local fetch time; it is not a provider candle-close time.

`build_tu_candidate()` reads `capture_time_utc` (with legacy
`fetched_at` fallback) for freshness, but it does not treat fetch time as
candle alignment. A candidate is rejected unless `alignment_verified` is
exactly true and a timezone-aware `provider_bar_close_time_utc` is present
and no later than the capture time. The current poller deliberately does not
satisfy this gate, so current TU snapshots cannot create VST candidates.
Do not set the flag manually or infer provider close time from the fetch
timestamp. Calibration and verified provider timing must precede any
candidate eligibility change.

## Vote model

For each symbol and timeframe, preserve two independent source buckets:

- Moving Averages: Buy / Neutral / Sell.
- Technical Indicators: Buy / Neutral / Sell.

The entry gate combines the two buckets only after retaining both in the
journal payload. The strict share is direction votes divided by *all* votes,
including Neutral. Directional-only share is diagnostic and must not gate an
entry. Both 30m and 1h must point in the same direction and each strict share
must be at least 0.62.

Vote counts are live data and change as each timeframe refreshes. Do not
hardcode sample values or count the same fingerprint repeatedly. A 5-minute
poll is a collection interval, not a claim that TU recalculates its 1h
indicators every five minutes.

## Poller output

`scripts/poll_tu_signals.py`:
- Reads the five symbols independently, so one page failure does not hide the
  other four.
- Writes changed snapshots and consensus decisions to
  `models/tu_signal_journal.jsonl`.
- Stores the last fingerprint and last poll time in
  `models/tu_signal_state.json`.
- Writes the latest normalized counts and consensus to
  `models/tu_signal_latest.json`.
- Writes latest poll health and per-symbol errors to
  `models/tu_signal_poll_status.json`.
- Does not emit a new signal event when the counts are unchanged.
- Persists all four files through the live workflow's state-save list.

The live workflow installs the optional browser dependency from
`requirements-tu.txt` and caches the matching Chromium headless shell.

## Remaining integration work

The isolated three-ledger replay harness is present in open PR #430 but is not
merged or connected to the exchange order path. Its intended roles remain:
- `TU_ONLY`: primary DEMO strategy once valid TU votes and BingX execution
  planning are available.
- `ASTRA_ONLY`: channel strategy, shadow only.
- `ASTRA_TU`: channel strategy with TU confirmation, shadow only.

The replay harness already keeps virtual positions, balance/equity, fees,
funding, exits, and statistics independent. Remaining work is the live TU
signal-to-BingX execution adapter, cost-aware stop/target construction,
persistent state, and lifecycle/protection tests. Because the provider currently
returns no valid votes, TU_ONLY must remain fail-closed and must not be wired to
VST yet. REAL remains OFF.

## Risk and execution invariants

- Existing VST settings remain unchanged: leverage override 6x, max leverage 10x.
- Existing PF/day/week HALT bypass remains as explicitly configured by owner.
- No new global HALT is introduced by this module.
- REAL/mainnet must remain disabled.
- All execution prices, candles, funding, fees, and fills come from BingX USDT-M.

## CI baseline repair discovered during implementation

The first quality-gates run exposed a pre-existing broken baseline: commit
`03f469ee` (24 Nov, strategy restriction) replaced
`astra_bot/decision/trading_engine.py` with the literal
`TOO_LARGE_USE_FILE`. This caused broad pytest collection failures and made
the module unimportable. The source was restored from the direct parent of
that commit. The already-merged `force_pattern_only.apply()` hook in
`scripts/run_bot.py` still restricts the legacy paper runner to
`Pattern4hRetestStrategy`; its invocation now occurs only when that runner
starts, so importing the module cannot monkey-patch every pipeline in tests.

The separate `zeus-paper-clock.yml` workflow has `workflow_dispatch` only
and is not started by this PR. No paper or VST workflow was dispatched.
The live VST clock and its owner-configured settings are untouched.
