# BingX USDT-M funding archive

The downloader uses only the public BingX USDT-M endpoint:
`/openApi/swap/v2/quote/fundingRate`. No API key is required. It does not use spot or Binance data.

## Install / first run
1. Keep the workflow at `.github/workflows/bingx-usdm-funding-archive.yml`.
2. Keep the downloader at `scripts/archive_bingx_usdm_funding.py`.
3. On the research branch, open **Actions → BingX USDT-M funding archive → Run workflow**.
4. Select `initial` and start date `2025-11-20`. Initial mode is restricted to the repository owner.
5. Inspect the Actions log and artifact `bingx-usdm-funding-archive`.

A push that changes the workflow or downloader also triggers a run. It chooses initial mode if no manifest exists; the owner restriction fails closed if the actor is not the repository owner.

## Output
- `data/bingx_usdm/funding/funding_rates.csv`
- `data/bingx_usdm/funding/manifest.json`
- `data/bingx_usdm/funding/funding_conflicts.json` only when conflicting rates are detected.

Rows are unique by (symbol, funding_time_ms). Existing conflicting duplicates and new conflicts stop the run; no missing rate is replaced with zero. The manifest reports observed coverage and gaps greater than eight hours. A gap is a diagnostic, not proof of API retention.

## Refresh
Manual `daily` mode and scheduled mode append using a 48-hour overlap. The schedule is 02:47 UTC; GitHub scheduled workflows execute only from the default branch. Manual dispatch works on this research branch.

## Scope / limitations
Symbols: BTC-USDT, ETH-USDT, SOL-USDT, HYPE-USDT, INJ-USDT. Requests are divided into 30-day windows, with a conservative delay. If BingX returns a full 1000-row window, the loader aborts rather than silently accepting possible truncation. Actual historical retention is determined only by a successful live API response.

This research utility does not change trading logic, risk, leverage, VST/demo, order routing, or REAL.
