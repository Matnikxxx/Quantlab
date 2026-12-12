# Delivery report (2026-12-12)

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
- **Added 2026-12-11:** EURUSD, GBPUSD and XAUUSD (24h, no volume); top-down deep research (daily/4h/1h bias,
  midnight open, ADR, prior-day/Asia levels, liquidity taken, official FOMC/CPI/NFP dates in
  `shared/news_calendar.csv` with a no-trade window, 8 entry models, 1h/2h/6h horizons, a family-wise
  sign-flip null over the whole search, IS-only loss review, a research journal and cross-run lessons);
  selectable entry timeframe (1m to 1h).

Test results from this environment:

| Suite | Result |
|---|---|
| Engine unit and integration (`engine/tests`) | 96 passed, 8 skipped (the 8 are the Worker E2E tests, which run under the script below) |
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
  levels), regular US hours only.
- **Real data collected (2026-12-11):** 2023-01-03 to 2026-12-10, 1-minute bars: NAS100/QQQ 384,002,
  US30/DIA 381,811, US500/SPY 384,089 (missing in-session minutes 0.15%, 1.2%, 0.13%); 39 MB in D1.
- **First research run on real data (research-real-1, 6.5 min):** 1,149,902 candles; in-sample/out-of-sample split
  at 2025-10-05. ICT: 180 candidates, none with positive in-sample expectancy after costs; no ICT concept showed
  significant follow-through (largest |t| = 1.1). Independent: 40 candidates, 1 passed the in-sample screen and failed
  out-of-sample (167 trades, -0.45R expectancy, PF 0.50). Hybrid: 0 (it filters ICT setups that pass screening).
  **No strategy validated; nothing can be approved for paper trading yet.** Costs are modelled at CFD-like spreads
  (e.g. 1.5 NAS100 points), which are wider than the ETFs' own spreads.
- **Real data added (2026-12-12):** EURUSD, GBPUSD and XAUUSD, 2023-01-01 to 2026-12-11, 48 months each
  (EURUSD 1,520,839 one-minute rows). Collection took two days because of the 800-credit daily limit.
- **Deep research on all six instruments (deep-all-1, 40 min):** 5,688,133 candles; split at 2025-10-05.
  ICT 180 and independent 40 candidates: none passed the in-sample screen after costs. Deep top-down
  search: 2,200 to 2,600 contexts per instrument; the strongest fake pattern from the random-sign null
  reached |t| 4.75 to 5.70, and no real context beat it (strongest real: NAS100 |t| 4.43, US30 3.91,
  US500 3.69, EURUSD 4.50, GBPUSD 3.47, XAUUSD 4.15). So 0 hybrid candidates. **No strategy validated.**
- GitHub `return_run_details` response field names are handled defensively; tested only against a mock.
- Dispatch from the dashboard through the Worker to GitHub is not yet exercised live (direct dispatch works).

## 4. Not implemented

- Real-money trading of any kind (by design).
- Continuous (streaming) monitoring. Paper trading polls every 15 minutes during sessions.

## 5. Costs

All free tiers. The one constraint is GitHub Actions minutes for paper passes on a private repo. See
docs/SETUP.md section 8.
