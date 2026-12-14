# Channel structure v2: initial BingX screening (2026-12-03)

## Decision

**Research only. Do not promote to the DEMO signal path.** The first body-based,
alternating-touch candidate reduces trade count substantially, but the frozen
OOS screen is negative after conservative execution costs. No tested variant
has demonstrated a robust, cross-symbol edge.

## What was screened

- Exchange data: BingX USDT-M perpetual 30m OHLCV archive from the
  research/positioning-data branch; available dates vary by contract.
- Channel timeframe: 4h bars aggregated from closed 30m candles.
- Geometry: candle bodies, independent upper/lower regression lines, at least
  four confirmed alternating pivots (H-L-H-L), two-bar pivot confirmation,
  ATR-scaled touch tolerance. No fixed bar lookback; use the latest alternating
  confirmed touches from the supplied history.
- Entry proxy: next 30m candle open after a boundary touch; 1h EMA20/EMA50 and
  close alignment required. This is a 30m proxy, not the desired 15m execution.
- Exit proxy: opposite channel boundary target, stop beyond the touched boundary
  with a 1% minimum price distance, 2R minimum reward/risk, 9h maximum hold.
  If stop and target occur in the same 30m candle, stop is assumed first.
- Costs: 0.14% round trip for BTC/ETH and 0.20% for SOL/HYPE/INJ, representing
  0.10% taker fees plus symbol-tier slippage proxies. Funding is not included.
- Splits: IS through 2025-12-31, validation 2026-01-01 through 2026-05-31,
  OOS 2026-06-01 through 2026-11-15.

## OOS result: four alternating body touches + 1h alignment

| Contract | Trades | Win rate | Gross sum of trade returns | Net sum after cost |
|---|---:|---:|---:|---:|
| BTC-USDT | 33 | 39.4% | +7.11% | +2.49% |
| ETH-USDT | 46 | 47.8% | +19.09% | +12.65% |
| SOL-USDT | 54 | 44.4% | +16.71% | +5.91% |
| HYPE-USDT | 62 | 24.2% | -10.47% | -22.87% |
| INJ-USDT | 70 | 25.7% | -15.17% | -29.17% |
| **Total** | **265** | **34.7%** | **+17.27%** | **-30.99%** |

Returns are unweighted sums of per-trade percentage returns, not compounded
portfolio equity or account PnL. The positive BTC/ETH/SOL subset does not rescue
the full universe and may reflect symbol selection; it is not a deployment
recommendation.

## Six-touch variant

The six-touch + 1h-alignment variant produced only 21 OOS trades across the
five contracts and a combined net sum of approximately -11.25%. The sample is
too small to infer an edge.

## Interpretation

1. Body-based, non-parallel lines and alternating touches are closer to the
   requested chart structure than the current wick/parallel 48-bar proxy.
2. The 1h alignment filter materially reduced frequency, but did not make the
   full five-contract universe profitable.
3. HYPE and INJ remain the dominant negative contributors in this screen.
   Do not solve that by hard-coding symbol exclusions from one OOS sample.
4. The test does not include 15m execution, historical spread/BBO, verified
   fills, funding, or portfolio-level position overlap. It is a screening
   experiment, not a production backtest.

## Next research step

Test the same geometry with a genuine 15m execution tape and independent 1h
context, then compare (a) boundary bounce, (b) first breakout retest only, and
(c) no-trade when the nearest opposing volume zone leaves less than the planned
net reward after costs. Freeze all thresholds before the next OOS run.

## OOS result: first breakout retest + 1h alignment

A separate variant was screened: a confirmed 4h close beyond the body-channel line,
then the first 30m retest within 0.15 ATR, a directional reaction candle, and
1h EMA20/EMA50 alignment. The setup expires after 12 half-hour bars or if price
runs more than half a channel width away before the retest. Entry is the next
30m open; stop is beyond the retest candle extreme with the 1% minimum; target
is 2R; maximum hold is 9h. The same cost assumptions and stop-first intrabar
rule apply.

| Contract | Trades | Win rate | Gross sum | Net sum after cost |
|---|---:|---:|---:|---:|
| BTC-USDT | 9 | 33.3% | -2.32% | -3.58% |
| ETH-USDT | 11 | 18.2% | -5.00% | -6.54% |
| SOL-USDT | 21 | 38.1% | +3.04% | -1.16% |
| HYPE-USDT | 29 | 41.4% | +9.90% | +4.10% |
| INJ-USDT | 45 | 35.6% | +5.73% | -3.27% |
| **Total** | **115** | **35.7%** | **+11.35%** | **-10.45%** |

The six-touch retest variant generated only 22 OOS trades and a combined net
sum of approximately -1.85%; that sample is too small to support an edge claim.
The retest-only variant is less negative than the boundary-bounce screen, but
still loses across the full universe after costs. Do not activate it.
