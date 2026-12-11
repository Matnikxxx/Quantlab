# QuantLab: AI quantitative strategy research and paper trading

Research, validate and **paper-trade** intraday strategies on the NAS100, US30 and US500 index CFDs, EURUSD, GBPUSD and gold (XAUUSD).

> **Paper trading only.** QuantLab has no broker integration, no order-placement code, no live-trading
> credentials and no switch to enable real trading. All orders are simulated. A test
> (`engine/tests/test_cli_safety.py`) scans the code base and fails if order-placement code or unexpected
> network hosts appear.

## What it does

| Area | Where |
|---|---|
| Historical and live 1-minute data: Twelve Data free plan, with ETF proxies QQQ/DIA/SPY scaled to NAS100/US30/US500 (US hours only) and spot EUR/USD, GBP/USD, XAU/USD (24h, no volume), or your CSV export; validated, stored as monthly Parquet in D1 object storage, incremental | `engine/quantlab/data/` |
| Resampling to 5m/15m/30m/1h/4h/1d (daily bars anchored at 17:00 New York, DST-aware) | `data/resample.py` |
| ~280 causal features: trend, volatility, sessions, kill zones, and ICT concepts (liquidity, sweeps, FVG/iFVG, BOS/CHOCH/MSS, displacement, order/breaker/mitigation blocks, premium/discount, PDH/PDL, PWH/PWL, session and opening ranges) on every higher timeframe | `features/` |
| Three research categories: ICT concepts, independent AI discovery (condition mining with FDR control, clustering), and deep top-down research: per instrument, mine higher-timeframe/day-context biases (1d/4h/1h bias, midnight open, previous-day and Asian range, ADR used, news days, kill zones) against a sign-flip null, try 8 entry models inside each bias, learn filters from in-sample losses, and write a research journal | `research/discovery.py`, `research/deep.py`, `features/context.py`, `news.py` |
| Strategies as a JSON spec (whitelisted features and operators, no code execution), versioned | `strategy/spec.py` |
| Event-driven backtester: market/limit entries, partial targets, spread, slippage, commission, delay, margin, max positions, max total risk, intrabar ambiguity resolved with 1m data or conservatively | `backtest/engine.py` |
| Validation gates: in/out-of-sample, walk-forward with re-selection, regimes, sessions, instruments, cost stress, parameter stability, Bonferroni and Benjamini–Hochberg | `research/validation.py` |
| Analytics, investment simulator (replays the actual trade sequence), comparison, CSV/Markdown reports | `analytics/`, `reports.py`, `dashboard/simulator.js` |
| Historical replay with no-trade explanations and near misses | `replay.py` |
| Paper trading: periodic passes, idempotent trade ids, crash recovery, optimistic state locking, stale-data guard | `paper.py` |
| Cloudflare Worker API + D1 (config versions, records, workflow runs, audit, and chunked object storage for candles, trades and reports; R2 is not used, so no payment method is needed) | `worker/` |
| Dashboard (Cloudflare Pages, static, no build step) | `dashboard/` |
| GitHub Actions: data, research, monthly, backtest, replay, paper, reports, tests, deploy | `.github/workflows/` |

Risk per trade is capped at **1%** in the engine (`AccountRules`, `simulate`, config validation), in the
Worker (config validation and workflow input rules) and in the dashboard.

## Run it locally

```bash
cd engine && pip install -r requirements-dev.txt
```

```bash
cd engine && python -m pytest -q tests
```

```bash
cd worker && npm ci && cd .. && bash scripts/e2e.sh
```

`scripts/e2e.sh` starts the Worker with a local D1, a GitHub API mock and the dashboard, then runs the
API end-to-end tests, a real CLI replay, and a Playwright smoke test of every dashboard page (desktop and mobile).

Engine without the cloud (stores everything under `engine/.quantlab/`):

```bash
cd engine && python -m quantlab collect --instruments NAS100 --start 2024-01-01
```

```bash
cd engine && python -m quantlab research --research-type all
```

## Deploy

See [docs/SETUP.md](docs/SETUP.md): GitHub repository, Cloudflare (Workers, D1, Pages), secrets,
first data load, operating the platform, costs, backup and troubleshooting.

## Honest limits

- Paper passes run on a GitHub Actions schedule (every 15 minutes during sessions by default). This is periodic
  polling, not continuous monitoring, and GitHub can start scheduled runs late.
- Market data are ETF proxies (QQQ, DIA, SPY) scaled to index levels, during US regular hours only
  (09:30-16:00 New York). They are not CFD quotes; the engine adds a configured spread and slippage. London-session
  research needs a data source with pre-market hours.
- Backtests and simulations are historical. They are not a promise of future results.
