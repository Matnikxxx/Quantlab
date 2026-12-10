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
| Engine unit and integration (`engine/tests`) | 90 passed, 8 skipped (the 8 are the Worker E2E tests, which run under the script below) |
| Worker E2E against wrangler dev with a local D1 (`scripts/e2e.sh`) | 8 passed |
| Real CLI replay through the Worker | ran, produced an explained `no_trade` result |
| Dashboard Playwright smoke (10 pages × desktop and mobile, plus approve, simulate, replay and settings flows) | passed, no console errors |
| JS vs Python simulator parity | 5 passed |

Positive and negative controls: a planted edge in synthetic data is found and validated. Pure noise is
rejected (190 candidates, 0 validated).

## 2. Deployment status

- Deployed and verified: Worker API (https://quantlab-api.nicholasmathebula95.workers.dev, health returns
  `paper_only: true`, protected routes return 401 without a token), D1 migrations applied, dashboard on Pages
  (https://quantlab-qdm.pages.dev) via the Deploy workflow. R2 is not used (it needs a payment method); files are
  stored in D1.
- Code: private GitHub repository Matnikxxx/Quantlab; tests pass on GitHub Actions.
- Still needed: the `TWELVEDATA_API_KEY` GitHub secret for data and paper runs.
- Optional `ANTHROPIC_API_KEY` for the AI analyst review. Never called during development.

## 3. Partial or unverified

- **Market data.** Dukascopy refused every automated request (HTTP 429), from this container and from GitHub's
  runners, so the default source is now Twelve Data's free plan with ETF proxies (QQQ/DIA/SPY scaled to index
  levels), regular US hours only. Real 1-minute bars were fetched and validated for November 2026. A full
  multi-year collection and any research on real data are still to run. Results seen so far come from synthetic
  test data.
- GitHub `return_run_details` response field names are handled defensively; tested only against a mock.
- Dispatch from the dashboard through the Worker to GitHub is not yet exercised live (direct dispatch works).

## 4. Not implemented

- Real-money trading of any kind (by design).
- Continuous (streaming) monitoring. Paper trading polls every 15 minutes during sessions.

## 5. Costs

All free tiers. The one constraint is GitHub Actions minutes for paper passes on a private repo. See
docs/SETUP.md section 8.
