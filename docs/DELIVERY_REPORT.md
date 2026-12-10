# Delivery report (2026-12-10)

## 1. Implemented and tested

- **Engine** (Python 3.13): data providers (Dukascopy decoder, CSV importer), validation (duplicates, gaps
  excluding weekend and daily breaks, invalid OHLC, outliers, future or incomplete candles, freshness), monthly
  Parquet store with manifest, resampling to 6 timeframes, ~280 causal features including all requested ICT
  concepts, JSON strategy specs, event-driven backtester, validation gates, three discovery categories, investment
  simulator, analytics, reports, replay, paper trading, CLI.
- **Worker API** (Cloudflare Workers + D1 + R2): separate dashboard and engine tokens with timing-safe
  comparison, server-side config validation with versioning, history and restore, strategy approval workflow,
  trades query and CSV with formula-injection guard, file downloads limited to report/backtest/replay prefixes,
  workflow dispatch with an input whitelist, a 1% risk cap, duplicate-run protection, real GitHub run ids,
  status reconciliation, cancel, audit log, CORS allow-list.
- **Dashboard**: overview, research lab, strategy centre with comparison and approval, investment simulator,
  paper trading, historical replay player, trade journal, reports, workflow monitor, settings. Works on mobile.
- **GitHub Actions**: data, research, monthly, backtest, replay, paper, reports, tests, deploy.

Test results from this environment:

| Suite | Result |
|---|---|
| Engine unit and integration (`engine/tests`) | 86 passed, 7 skipped (the 7 are the Worker E2E tests, which run under the script below) |
| Worker E2E against wrangler dev with local D1 and R2 (`scripts/e2e.sh`) | 7 passed |
| Real CLI replay through the Worker | ran, produced an explained `no_trade` result |
| Dashboard Playwright smoke (10 pages × desktop and mobile, plus approve, simulate, replay and settings flows) | passed, no console errors |
| JS vs Python simulator parity | 5 passed |

Positive and negative controls: a planted edge in synthetic data is found and validated. Pure noise is
rejected (190 candidates, 0 validated).

## 2. Waiting on your accounts or credentials

- Cloudflare deploy (Worker, D1, R2, Pages). There is no Cloudflare account in this environment, so **nothing
  has been deployed**.
- GitHub repository and secrets. This code exists only as a local git commit in this session.
- Optional `ANTHROPIC_API_KEY` for the AI analyst review. Never called during development.

## 3. Partial or unverified

- **Market data: none obtained.** `datafeed.dukascopy.com` returned HTTP 429 to every request from this
  container, including a final retry today. No real history has been downloaded or analysed. All research and
  backtest results seen so far come from **synthetic test data** and mean nothing about real markets. Collection
  from GitHub runners has not been verified. The CSV import path is the fallback.
- GitHub `return_run_details` response field names are handled defensively; tested only against a mock.
- Deploy workflow and real GitHub dispatch: written, not run.

## 4. Not implemented

- Real-money trading of any kind (by design).
- Continuous (streaming) monitoring. Paper trading polls every 15 minutes during sessions.

## 5. Costs

All free tiers. The one constraint is GitHub Actions minutes for paper passes on a private repo. See
docs/SETUP.md section 8.
