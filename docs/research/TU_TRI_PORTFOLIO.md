# TU / ASTRA Three-Portfolio Replay

## Status

This module is a virtual portfolio ledger and research harness. It is not connected
to the BingX order path and does not submit, amend, or cancel exchange orders.

The three ledgers are deliberately isolated:

| Portfolio | Entry rule | Intended role |
|---|---|---|
| `TU_ONLY` | TU-native signal plus TU 30m and 1h consensus in the same direction, each at least 62% strict vote share | Candidate main DEMO strategy after validation |
| `ASTRA_ONLY` | Existing `zeus_channel_boundary` signal, without TU gating | Shadow baseline |
| `ASTRA_TU` | Existing channel signal plus same-direction TU consensus | Shadow confirmation experiment |

A channel signal is identified by `strategy == "zeus_channel_boundary"`.
A TU-native signal must use `strategy == "tu_technical_consensus"`; a channel
signal cannot enter TU_ONLY even if the TU votes happen to agree. All three
ledgers fail closed on stale or malformed market-signal timestamps.
TU consensus is supplied as a `ConsensusDecision` from
`astra_bot.decision.tu_signal_consensus`. The module does not independently
fetch TU or BingX data.

## Ledger behavior

Each portfolio owns its own:

- cash/equity, open and closed positions;
- entry and exit fills, commissions and funding;
- mark-to-market, high-water mark and maximum drawdown;
- event deduplication and attempt history.

Default initial capital is 100,000 USDT **synthetic research capital**, matching
the pre-existing isolated replay convention. It is not the BingX wallet balance.
The constructor accepts a different initial capital for controlled experiments.

The initial replay configuration retains the existing virtual sizing assumptions
(1% risk fraction, up to 5 positions, 6x model leverage ceiling, 50,000 USDT
position-value cap, taker fee assumption 0.05%). The legacy session-time gate is
disabled so it cannot silently suppress one of the three strategy populations. These are simulation settings,
not a request or authorization to change live leverage or risk.

Legacy PF/day/week performance halts are disabled for these three virtual
portfolios. Each portfolio instead has its own 10% high-water-mark drawdown
stop: once a complete synchronized mark reaches 10%, new entries are blocked
for that portfolio. Existing positions remain open and can still be managed
through stop/TP/max-hold exits. There is no automatic resume.

A 9-hour max holding period is configured. The preferred enforcement is
`apply_clock_event()` on every external clock tick: at the 9-hour deadline it
creates an exit intent and requires a later executable-side BingX quote to model
the fill. Closed 15m bars remain the intended stop/TP resolution. A bar that
straddles the entry timestamp is rejected by the existing replay safeguards.

## Execution and accounting caveats

- Entry/exit fills require later timestamped executable-side quotes and
  displayed quantity; OHLC trigger prices are not silently treated as fills.
- Fees use the existing configured taker assumption. This is conservative but
  not a substitute for actual fee tier and maker/taker fill records.
- Funding must be reconciled from BingX. Unknown funding deliberately makes
  complete performance metrics unavailable and blocks new virtual entries
  until coverage is reconciled.
- A supplied signal target becomes a full-position target unless an explicit
  `metadata.take_profit_levels` schedule is supplied. Stop/target construction
  from BingX structure and ATR is an upstream responsibility and is not yet
  implemented here.
- The TU poller currently provides vote counts and consensus only. It does not
  provide verified executable stop/target levels.
- The three portfolio engine is not yet wired to the five-minute VST workflow,
  the DEMO live-arm signal path, or a persistent runtime state file.

## Next integration gates

1. Build a BingX market-data adapter for fresh 15m execution bars, BBO quotes,
   funding history and mark snapshots.
2. Build independent signal construction:
   - TU_ONLY: derive entry direction from confirmed TU consensus, then calculate
     stop/target from BingX structure/ATR and verify net reward/risk after costs.
   - ASTRA_ONLY: ingest the current channel candidate without TU confirmation.
   - ASTRA_TU: ingest that same channel candidate only when TU confirms its side.
3. Persist `TriPortfolioReplay.export_state()` atomically and restore it before
   processing each externally dispatched clock tick.
4. Add lifecycle tests covering partial exits, funding reconciliation, 9h
   expiry, 10% drawdown freeze and restart/deduplication.
5. Only after these gates pass, connect TU_ONLY to VST DEMO. ASTRA_ONLY and
   ASTRA_TU remain shadow-only. REAL must remain OFF.
