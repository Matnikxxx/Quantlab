# QuantLab setup and operations

Everything here runs on free tiers (checked December 2026; re-check the linked pricing pages, they change).
Nothing in QuantLab connects to a broker. No step below asks for trading credentials, and none should ever be added.

## 1. Accounts you need

| Service | Used for | Plan |
|---|---|---|
| GitHub | code, Actions runners for data/research/paper passes | Free (public repo recommended, see costs) |
| Cloudflare | Worker API, D1 database (records and file storage), Pages dashboard | Free, no payment method needed |
| Anthropic (optional) | AI analyst review of research results | Pay as you go; skipped entirely if no key |

## 2. GitHub repository

1. Create a repository and push this code to `main`.
2. Create a **fine-grained personal access token** for the Worker, restricted to this one repository, with
   only **Actions: Read and write** (Metadata: read is added automatically). This is the only GitHub
   permission the platform needs: it lets the Worker dispatch, read and cancel workflow runs. It lives only in
   the Worker as a secret, never in the browser.

## 3. Cloudflare resources

Run these from `worker/` after `npm ci` and `npx wrangler login`:

```bash
npx wrangler d1 create quantlab
```

Copy the printed `database_id`. Keep it for the `D1_DATABASE_ID` variable below (deploy writes it into
`wrangler.toml`; for manual deploys, paste it there yourself).

```bash
npx wrangler pages project create quantlab --production-branch main
```

Generate two long random tokens (one for the dashboard, one for the engine):

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Store the Worker secrets (each command prompts for the value):

```bash
npx wrangler secret put ADMIN_TOKEN
```

```bash
npx wrangler secret put ENGINE_TOKEN
```

```bash
npx wrangler secret put GITHUB_TOKEN
```

`ADMIN_TOKEN` is what you type into the dashboard. `ENGINE_TOKEN` is what GitHub Actions uses. `GITHUB_TOKEN`
is the fine-grained token from step 2. The two QuantLab tokens grant different routes: the dashboard token
cannot write engine data, and the engine token cannot change configuration or approve strategies.

Create a Cloudflare API token for deployments (My Profile, API Tokens, Create Token) with:
Account / Workers Scripts: Edit, Account / D1: Edit, Account / Cloudflare Pages: Edit, Account / Account Settings: Read.

## 4. GitHub secrets and variables

Repository Settings, Secrets and variables, Actions.

Secrets:

| Name | Value |
|---|---|
| `QUANTLAB_ENGINE_TOKEN` | the `ENGINE_TOKEN` value |
| `TWELVEDATA_API_KEY` | free Twelve Data key (twelvedata.com, Basic plan): the market-data source |
| `CLOUDFLARE_API_TOKEN` | deployment token from step 3 |
| `CLOUDFLARE_ACCOUNT_ID` | optional; defaults to this deployment's account |
| `ANTHROPIC_API_KEY` | optional; omit to run research without the AI analyst |

Variables (optional): the workflows default to this deployment's values, so set these only if you move it.

| Name | Default |
|---|---|
| `QUANTLAB_API_URL` | `https://quantlab-api.nicholasmathebula95.workers.dev` |
| `DASHBOARD_ORIGIN` | `https://quantlab-qdm.pages.dev` (CORS allow-list, comma-separate several) |
| `PAGES_PROJECT` | `quantlab` |

The D1 database id is committed in `worker/wrangler.toml`; change it there if you recreate the database.

## 5. Deploy

Run the **Deploy** workflow (Actions tab, or push to `main`). It applies D1 migrations, deploys the Worker,
checks that `/api/health` answers with `paper_only: true`, writes the API URL into `dashboard/config.js` and
deploys the dashboard to Pages. The first deploy prints the `workers.dev` URL; if it differs from
`QUANTLAB_API_URL`, fix the variable and re-run.

Open the Pages URL, go to **Settings**, enter the API URL and the dashboard token.

## 6. First data load

Dashboard, **Workflow Monitor**, *Collect data* (or run the *Data collection* workflow). The default history
start is `research.history_start` in the configuration (2023-01-01). The collector is incremental: completed
months are skipped, and a failed or rate-limited run resumes where it stopped. Coverage and data-quality counts
appear on the Overview page.

Data sources:

- **Twelve Data** (default, `data.provider = "twelvedata"`). Free Basic plan: 800 requests/day, 8/minute,
  1-minute bars for US ETFs with real exchange volume, verified back to December 2023. **Regular US hours only
  (09:30-16:00 New York)**; pre-market data is a paid plan. The ETFs stand in for the indices and are scaled to
  index-like levels: NAS100 = QQQ x 41, US30 = DIA x 100, US500 = SPY x 10. This is proxy data, not CFD quotes:
  levels differ slightly from the real index and drift by under 1% a year (ETF fees and dividends), which does not
  affect intraday research. Because there is no data outside US hours, research and paper trading default to the
  New York session; London-session and Asian/London-range features are mostly empty. One month of one instrument
  costs 2 requests, so 3 years of 3 instruments is about 220 requests (about 30 minutes at the free rate).
  EURUSD, GBPUSD and XAUUSD are the spot pairs EUR/USD, GBP/USD and XAU/USD: 24 hours a day, 5 days a week, no
  volume, not scaled. They cost about 7 requests per month each (about 31,000 bars), so 4 years of the three pairs
  is about 1,000 requests: more than one day's 800-request quota. The collector stops cleanly when the daily
  quota runs out and the next run (the daily schedule, or a manual run after 00:00 UTC) continues.
- **High-impact news ("red folder")**: the research engine marks news days and a window from 15 minutes before to
  30 minutes after each release, and every deep-research candidate skips entries inside it. Non-Farm Payrolls use a
  first-Friday rule (approximate). FOMC and CPI dates are NOT built in: the official calendars (federalreserve.gov,
  bls.gov) could not be reached from the build environment and dates are not invented. Add official dates to
  `shared/news_calendar.csv` (`date,time_ny,event`, e.g. `2026-12-16,14:00,FOMC`) and commit; the next run uses them.
  A date-independent `release_window` feature (08:30, 10:00 and 14:00 New York) is always available.
- **Dukascopy public datafeed** (`data.provider = "dukascopy"`). Public CFD candles, but it answered HTTP 429 to
  every automated request tested, from this build container and from GitHub's runners. Kept for reference only.
- **Your own CSV export** (e.g. from your platform's history centre). Import it locally with the engine
  pointed at the API:

```bash
cd engine && QUANTLAB_API_URL=https://... QUANTLAB_ENGINE_TOKEN=... python -m quantlab import-csv --symbol NAS100 --path nas100_m1.csv --tz UTC --volume-type tick
```

  Header or MT4-style headerless files are detected. Set `--tz` to the export's timezone.

## 7. Operating the platform

1. **Research**: AI Research Lab, *Run research*. Runs all three categories by default. Overrides on that form
   apply to that run only. Results: candidate strategies with status `validated` or `rejected` (with reasons),
   and a downloadable research report.
2. **Review**: Strategy Centre. Out-of-sample results are shown first. Compare strategies; ranking uses
   out-of-sample expectancy, then Sharpe, never win rate alone.
3. **Approve**: on a strategy page, *Approve for paper trading*. Only `validated` strategies can be approved
   unless you explicitly acknowledge that a strategy failed validation. A new research result never replaces an
   approved strategy: a changed spec becomes a new version that needs its own approval.
4. **Paper trade**: Paper Trading, *Start paper trading*. Passes run every 15 minutes, 13:00 to 21:59 UTC on
   weekdays (US regular hours across both DST periods) (`.github/workflows/paper.yml`). *Stop* disables new entries; open positions are still managed until
   they close. If data is stale, the pass records a `data_stale` event and makes no decisions.
5. **Replay** any session (Historical Replay) to see bar by bar why a strategy did or did not trade.
6. **Monthly cycle** runs on the 1st of each month: updates data, re-runs research (skipping experiments already
   tested on the same window unless *force fresh*), and checks approved strategies for deterioration against
   their validated out-of-sample expectancy. It never changes approvals by itself.
7. **Settings**: every change is validated server-side and saved as a new configuration version. Restore any
   earlier version from the history table.

If you change `trading.monitoring_interval_min`, also change the cron in `paper.yml`; the setting is used for
the staleness check and display, the schedule itself lives in the workflow.

## 8. Costs (free-tier limits, December 2026)

| Service | Free allowance | Expected QuantLab use |
|---|---|---|
| Workers | 100,000 requests/day, 10 ms CPU/request, 50 subrequests/request | dashboard + engine calls: a few thousand/day |
| D1 | 5 M rows read/day, 100 k rows written/day, 500 MB per database, 5 GB per account | paper: ~10 writes per pass (~640/day); a research run: up to a few thousand rows |
| D1 storage | 500 MB per database on the free plan | candles are stored base64-encoded Parquet: about 15 MB per instrument-year (measured on synthetic data), so 4 years of 3 instruments is about 180 MB; trade files and reports are small. R2 is deliberately not used because enabling it requires a payment method. |
| Pages | free static hosting | one small static site |
| GitHub Actions | public repo: free standard runners; private repo on the Free plan: 2,000 min/month | see below |

**Actions minutes are the only real constraint.** Each paper pass is a separate job of roughly 1 to 2 billed
minutes. 36 passes/day × 22 weekdays ≈ 800 to 1,600 min/month, close to the 2,000 free minutes of a
private repository once data and research runs are added. Options: make the repository public (code only; data and results stay in your Cloudflare
account), or change the paper cron to every 30 minutes. With GitHub's default $0 spending limit, an exhausted
allowance stops workflows; it does not bill you. Research runs are 10 to 60 minutes each, depending on history
length and candidate count.

The optional AI analyst uses `claude-opus-5-5` (USD 4 per million input tokens, 20 per million output tokens);
one review per research run sends only summary statistics, never raw candles. Without `ANTHROPIC_API_KEY` this
step is skipped and research is fully deterministic.

Pricing pages: developers.cloudflare.com/workers/platform/pricing, developers.cloudflare.com/d1/platform/pricing,
developers.cloudflare.com/r2/pricing, docs.github.com/billing (Actions), anthropic.com/pricing.

## 9. Backup and recovery

- **D1**: Time Travel restores the database to any minute in the retention window (7 days on the Workers Free plan, 30 on paid):
  `npx wrangler d1 time-travel restore quantlab --timestamp <ISO time>`. For an offline copy:
  `npx wrangler d1 export quantlab --remote --output backup.sql`.
- **Files** (candles, trade lists, reports) live in the D1 `objects` table, so the D1 backups above cover them.
  Candles can always be re-collected.
- **Configuration**: every version is kept in `config_versions`; restore from the Settings page.
- **Paper state**: one row with a version number. A pass that crashes before saving is simply repeated: trade
  ids are deterministic, so re-runs cannot duplicate trades.

## 10. Troubleshooting

| Symptom | Fix |
|---|---|
| Dashboard says *unauthorised* | Wrong dashboard token, or `ADMIN_TOKEN` not set on the Worker. |
| Browser console shows a CORS error | Add the dashboard origin to `DASHBOARD_ORIGIN` and redeploy. |
| *GitHub dispatch failed: HTTP 401/403/404* | `GITHUB_TOKEN` secret missing, expired, not scoped to this repository, or lacks Actions: Read and write; or `GITHUB_OWNER/REPO` wrong. |
| A run stays *dispatched* | The Worker reconciles status when you open Workflow Monitor; check the GitHub link. |
| Data collection errors with a Twelve Data rate limit | The free plan allows 8 requests/minute and 800/day; the collector waits and retries per minute, and stops at once when the daily quota is used up ("run out of API credits for the day"). Re-run after 00:00 UTC; completed months are kept. |
| `TWELVEDATA_API_KEY is not set` | Add the GitHub secret (section 4). |
| Research finds 0 validated strategies | That is a valid result: no candidate passed the gates. Read the rejection reasons in the report. Do not loosen gates to get a green result. |
| Paper pass reports `data_stale` | The data source did not return fresh candles (market closed, holiday, or provider outage). No trades are opened on stale data. |
| *paper state version conflict* | Two passes overlapped; the later one stopped safely. The next pass continues normally. |
