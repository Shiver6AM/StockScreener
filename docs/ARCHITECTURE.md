# StockScreener: Architecture

> Status: **draft for review**. Based on `docs/SPEC.md` (see Section 1a, Decisions So Far). Free-tier limits quoted here change often. Verify them when each component is built.

## 1. Goals that drive the design

1. **Honest backtests.** Live scoring and backtesting run **the same scoring code** against a point-in-time data layer, so the backtest can't see anything the live system couldn't have seen.
2. **Free to run.** One Oracle Cloud Always Free ARM server, free data sources, local ML. Paid services are optional plug-ins.
3. **Swappable everything.** Data vendors, sentiment models, brokers and alert channels all sit behind interfaces.
4. **Small but multi-user.** Real logins and per-user settings from day one (me, plus possibly 2 family members). Market data is shared.
5. **Batch-first.** Swing and long-term horizons only need daily bars and periodic news pulls, so nothing needs real-time streaming.

## 2. System overview

```
                         ┌───────────────────── Oracle Cloud Always Free (ARM, Ubuntu) ─────────────────────┐
                         │                                                                                  │
 Free data sources       │   ┌──────────────┐     ┌──────────────────────────┐     ┌──────────────────────┐ │
 ─────────────────       │   │  Scheduler   │────▶│  Workers (ARQ + Redis)   │────▶│  PostgreSQL          │ │
 Prices (yfinance,       │   │ (ARQ cron)   │     │  • ingest prices / FX    │     │  + TimescaleDB       │ │
  Tiingo, Alpha Vantage) │──▶└──────────────┘     │  • ingest EDGAR filings  │     │  + pgvector          │ │
 SEC EDGAR               │                        │  • ingest news / Reddit  │     │                      │ │
 Finnhub / Marketaux     │                        │  • FinBERT sentiment     │◀───▶│  prices, filings,    │ │
 Outlet RSS feeds        │                        │  • indicators, patterns  │     │  news, signals,      │ │
 Reddit API              │                        │  • scoring, alerts       │     │  scores, configs,    │ │
 Bank of Canada (FX)     │                        │  • backtests             │     │  users, backtests    │ │
 FRED (macro)            │                        └──────────────────────────┘     └──────────┬───────────┘ │
                         │                                     │                              │             │
                         │                                     ▼                              │             │
                         │                        ┌──────────────────────────┐                │             │
                         │                        │  FastAPI (REST + auth)   │◀───────────────┘             │
                         │                        └────────────┬─────────────┘                              │
                         │                                     │                                            │
                         │                        ┌────────────▼─────────────┐                              │
                         │                        │  Streamlit dashboard     │  (Next.js PWA later)         │
                         │                        └────────────┬─────────────┘                              │
                         └─────────────────────────────────────┼────────────────────────────────────────────┘
                                                               │  Tailscale (private network only)
                                          ┌────────────────────┼───────────────────┐
                                          ▼                    ▼                   ▼
                                     My laptop            My phone          Family devices
                                                                                    
   Outbound: Discord webhooks (alerts) · IBKR API (late phase, paper first) · Claude API (optional, off by default)
```

All services run under **Docker Compose** on one server. The dashboard is **not exposed to the public internet**. Access is only through Tailscale.

## 3. Hosting: Oracle Cloud Always Free

| Resource | Always Free allowance (verify) | Our use |
|---|---|---|
| Ampere A1 (ARM64) compute | Up to 4 OCPUs / 24 GB RAM in total | One VM with all of it: Postgres ~6 GB, FinBERT ~2 GB, workers, API, UI |
| Block storage | ~200 GB in total | Boot volume + data volume for Postgres |
| Object Storage | ~20 GB | Nightly database backups and Parquet exports |
| Outbound data | Generous monthly allowance | Negligible for us |

**Things to know:**
- **ARM64:** every Docker image and Python wheel must support `linux/arm64`. PyTorch CPU, TA-Lib, TimescaleDB and pgvector all do, but check each new dependency.
- **Account type:** **Pay-As-You-Go** (upgraded 2026-12-02). Usage within Always Free limits is free. A **quota policy** (`infra/oracle/README.md` §1a) blocks anything beyond the free Arm server (4 OCPU / 24 GB) and 200 GB of storage, and a $1 budget alert emails on any spend. Upgraded accounts get Arm capacity more easily and are **not subject to idle reclamation**.
- **Idle reclamation (free accounts only):** Oracle treats an Always Free VM as idle when, over 7 days, 95th-percentile CPU, network **and** (A1) memory use are all under ~20%. No longer applies to us, but the `resource_monitor` job and status page still record utilization (useful for sizing).
- **Capacity:** "Out of host capacity" only happens when creating, starting a stopped, or resizing an Arm VM. Never *Stop* the server (use Reboot). `infra/oracle/retry-create.sh` retries creation from Cloud Shell. The first server may start at 1 OCPU / 6 GB and be resized later; the Phase 1 workload fits (incremental nightly signal run ≈ 40 s, < 250 MB RAM).
- **If an instance is stopped anyway:** nightly backups to Object Storage plus an infrastructure-as-code rebuild script (`infra/oracle/`) let the stack be restored on a new VM, or any other server, within an hour.
- **Region:** **Toronto** (ca-toronto-1). The home region can't be changed later. Free accounts sometimes get "out of host capacity" errors when creating A1 VMs. Retry over a few days, or start with a smaller shape (e.g., 2 OCPU / 12 GB) and resize later.
- **Local development:** the same Docker Compose stack runs on a laptop, so Oracle is only needed for always-on use.

**Private access:** Tailscale on the server and on each user's devices. Tailscale's free Personal plan covers a small number of users (verify the current limit; 3 users fits me plus 2 family members). Optionally, use Tailscale Serve to give the dashboard an HTTPS URL inside the private network.

## 4. Components

### 4.1 Data providers (adapter layer)

Every external source implements a typed interface:

```python
class PriceProvider(Protocol):
    def daily_bars(self, symbols: list[Symbol], start: date, end: date) -> pl.DataFrame: ...

class FundamentalsProvider(Protocol): ...
class NewsProvider(Protocol):
    def fetch(self, since: datetime, symbols: list[Symbol] | None) -> list[RawContentItem]: ...
class SocialProvider(Protocol): ...
class FxProvider(Protocol): ...
class Broker(Protocol):        # CSV import, PaperBroker, IBKRBroker (later)
class AlertChannel(Protocol):  # Discord webhook now, push later
```

Shared behaviour for all providers: rate limiting (token bucket stored in Redis), retries with backoff, response caching, per-provider health metrics, and quota tracking against free-tier limits.

**Initial free provider choices:**

| Data | Primary | Fallback / notes |
|---|---|---|
| US daily prices | yfinance (Tiingo with `TIINGO_DAILY=true`) | yfinance |
| Former S&P 500 members' prices (R7) | yfinance, then Tiingo free tier | — |
| TSX daily prices (`.TO`) | yfinance | Alpha Vantage free tier. yfinance is unofficial and may break, so cache aggressively and alert when it fails. |
| US fundamentals, insider trades, filings | **SEC EDGAR** (company facts XBRL, submissions, Form 4) | n/a |
| Canadian fundamentals | EDGAR for interlisted companies (40-F/6-K) | yfinance / free-tier vendor for others, with a lower coverage score |
| Earnings dates and surprises | Finnhub free tier | Derived from filings |
| News | Finnhub company news, Marketaux, outlet RSS (US + Canadian outlets) | Archived from day one |
| Social | Reddit Data API (OAuth, app approved by Reddit, personal use) | Reddit's public RSS feeds when no keys (no votes/account age). StockTwits closed sign-ups; X, Facebook and Instagram deferred (ADR 0013). |
| FX (USD/CAD) | Bank of Canada Valet API | n/a |
| Macro | FRED | n/a |
| Exchange calendars | `exchange_calendars` / `pandas_market_calendars` (XNYS, XTSE) | n/a |
| Index membership | S&P 500, S&P/TSX 60 and S&P/TSX Composite lists, with history of membership changes where available | Used to reduce survivorship bias |

### 4.2 Storage (PostgreSQL 16 + TimescaleDB + pgvector)

- **Time-series tables** (TimescaleDB hypertables with compression): `price_bars`, `signals`, `scores`, `fx_rates`.
- **Point-in-time columns everywhere:** `published_at` / `filed_at` / `available_at` (when we could first have known it) and `ingested_at`. Backtests filter on `available_at`.
- **pgvector** embeddings on `content_items`, used for near-duplicate detection and semantic search.
- **Multi-user tables:** `users`, and per-user `watchlists`, `model_configs`, `portfolios`, `alerts`, `journal_entries`. Market data tables are shared and have no user column.
- **Migrations:** Alembic. **ORM:** SQLAlchemy 2.0 (typed). Heavy analytics read straight into Polars.

The full table list is in `SPEC.md` Section 6. Additions: `securities.exchange`, `securities.currency`, `securities.country`, `fx_rates`, `users`, `universe_lists` / `universe_members(valid_from, valid_to)`.

### 4.3 Workers and schedule (ARQ on Redis)

| Job | When (Eastern Time) | Notes |
|---|---|---|
| `ingest_news` | Every 30–60 min, 6:00–22:00 | Watchlist tickers plus market-wide feeds |
| `social_ingest` | Hourly at :50 | Configured subreddits → posts about tracked stocks (spam checks, tone, links) → `social.*` signals |
| `social_credibility` | Sundays 12:15 | Track record per account and community → `social_credibility` snapshots, leaderboard |
| `analyze_content` | After each ingest | Entity linking → dedup → FinBERT sentiment → event classification (rules, or Claude if enabled) |
| `ingest_prices` | ~18:00 on NYSE/TSX trading days | Incremental. Handles splits and dividends. `PRICE_HISTORY_YEARS` (default 20) sets the backfill; raising it re-downloads each history once (`securities.history_from`). |
| `ingest_fx` | Daily | Bank of Canada publishes daily rates (legacy noon rate fills 2007-05 to 2016) |
| `analyst_snapshots` | Weekdays 22:20 | Yahoo estimates, revisions, recommendations, targets, short interest → `analyst_snapshots`, `estimate_snapshots` (no free history exists, so the app keeps its own) |
| `ingest_filings` | Every 2–4 h | EDGAR submissions and Form 4 for the universe |
| `compute_technicals` | After `ingest_prices` | Indicators and patterns → `signals` |
| `compute_fundamentals` | After `ingest_filings` | Metrics → `signals` |
| `score_universe` | After technicals | For each active model profile × security → `scores` |
| `paper_trading` | After scoring (cron fallback 23:05 weekdays) | Paper account fills, stops, model decisions → `paper_*` |
| `autopilot_tick` | After `paper_trading` (cron 23:40 daily, 13:05 Saturdays) | Autopilot: challengers through the gates, next experiment, summaries → `autopilot_*`, `alert_events` |
| `evaluate_alerts` | After scoring, and after news analysis for event alerts | → Discord |
| `update_credibility` | Weekly | Source and author track-record scores |
| `backup` | Nightly | `pg_dump` → Oracle Object Storage. Keep 14 daily + 8 weekly. |
| `run_backtest` | On demand from the UI | Queued, with progress reported back to the UI |
| `research_job` | On demand (Research page or CLI) | Builds the research dataset (Parquet in `RESEARCH_DIR`), scorecard, walk-forward model comparison; one at a time, 12 h timeout |
| `optimizer_job` | On demand (Optimizer page or CLI) | Searches weightings and trading rules on design years, runs the overfitting checks on validation years; one at a time, 24 h timeout |

### 4.4 NLP pipeline

```
raw item → normalize → ticker linking (cashtags, company-name dictionary, ambiguity rules)
        → embedding (small local model, e.g., all-MiniLM) → near-duplicate grouping
        → FinBERT sentiment per (item, ticker) → event type (keyword rules first; Claude optional)
        → relevance + novelty → content_ticker_links
```

- FinBERT runs on CPU in a worker. It handles a few thousand items a day easily on 4 ARM cores.
- **Claude API (optional):** behind a `LLMClient` interface. Off by default, with a monthly spend cap and response caching. Used for event classification, summaries and the daily briefing once enabled.

### 4.5 Technical and fundamental engines

- Indicators via TA-Lib (C library, arm64 build in the Docker image), with pandas-ta for anything TA-Lib lacks.
- Chart pattern detection (head & shoulders, triangles, flags and so on) is custom code on pivot points. Each pattern gets a confidence score, and hit rates are tracked over time.
- Fundamentals: metrics computed from XBRL facts **as of each filing date**, plus peer and own-history percentiles.

### 4.6 Scoring engine (the core)

One **pure function** is used by both live scoring and backtests:

```python
def score(security: Security, as_of: datetime, data: PointInTimeView, config: ModelConfig) -> ScoreResult
```

- `PointInTimeView` returns only data with `available_at <= as_of`. It's the **only** way scoring code can read data.
- `ModelConfig` is a versioned JSON document (validated with Pydantic) with this structure:
  - weight tree: category → sub-signal → source → author
  - decay half-lives
  - normalization method
  - rules / filters
  - rating thresholds
- `ScoreResult` contains the composite (0–100), rating, confidence, and a **contribution breakdown** (each signal's weighted contribution, with links to the evidence).
- Two seeded profiles: **Swing (days–weeks)** and **Long-term (~18 months)**.
- Each user has their own profiles. Config changes create new versions and never overwrite old ones.
- **Implemented (Phase 4)** in `backend/src/stockscreener/scoring/` (rather than the `domain/` + `pit/` folders sketched in §5). Details and formulas: `docs/decisions/0005-scoring-phase4.md`.

### 4.7 Backtesting engine

- **Event-driven loop:** for each trading day (per exchange calendar): build a `PointInTimeView(as_of = close)` → `score()` → strategy rules → orders → simulated fills at the **next day's open**, with costs and slippage → portfolio update.
- Handles CAD/USD positions using historical FX rates. Reports in the chosen base currency.
- Universe membership is taken *as of each date*, so stocks that were added to or dropped from an index are handled correctly. Delisting coverage is limited on free data, and the UI shows a warning about it.
- Outputs: equity curve, trades, metrics, per-component attribution, and data coverage for each component over the period.
- Parameter sweeps and walk-forward analysis run as batch jobs (vectorbt can be added later for fast sweeps on technical-only signals).
- **Look-ahead-bias test suite:** synthetic datasets where any leak of future data changes results in a known, detectable way. These tests must pass in CI.
- **Implemented (Phase 5)** in `backend/src/stockscreener/backtest/`. Signals are rebuilt from full history (stored signals only cover ~400 days); runs are ARQ jobs stored in `backtest_runs`. Parameter sweeps are not built. Details: `docs/decisions/0006-backtesting-phase5.md`.
- **Research kit** (`backend/src/stockscreener/research/`): the same causal rebuild and `score()` produce a dataset of every signal's reading and the returns that followed; a signal scorecard and a yearly walk-forward model comparison (linear and gradient-boosted, scikit-learn) run on it with no database, so `stockscreener research analyze` also works on another computer. Runs are stored in `research_runs`. See `docs/MODEL_OPTIMIZATION.md` §10a and ADR 0007.
- **Optimizer** (`backend/src/stockscreener/optimize/`): two scoring passes in worker processes (every candidate weighting on sample days for IC; the chosen weights daily for simulation), then a grid of `simulate` runs in a process pool, a plateau choice, and checks (deflated Sharpe, PBO, bootstrap, random portfolios, costs doubled). Stored in `optimizer_runs`; the suggestion becomes a new model version only on request. See `docs/MODEL_OPTIMIZATION.md` §10b and ADR 0008. With `deep`, pass 1 also captures every technical and fundamental reading and `optimize/deep.py` searches thousands of weightings with a fast re-scoring (`optimize/fast.py`, checked against `score()` each run); see §12 and ADR 0009. With `deep_indicators`, indicator settings (`ModelConfig.technicals`, `technicals/settings.py`) are searched too, from one extra signal history per option (ADR 0010).
- **Indicator settings** (`technicals/settings.py`): part of each model version. Nightly signals use the defaults; backtests/optimizer rebuild signals with the model's settings, and live scoring recomputes technical signals from prices for non-default settings (`scoring/data.technical_signals`).

### 4.8 API and UI

- **FastAPI** provides REST endpoints with OpenAPI docs and session-cookie login (argon2-hashed passwords). An admin (me) creates user accounts.
- **Streamlit** is a multi-page app that **only talks to the FastAPI service**, never to the database directly. That way the later Next.js PWA can reuse the same API.
- Charts use Plotly in Streamlit, with candlesticks and event/pattern markers. TradingView Lightweight Charts comes with the Next.js UI later.

### 4.9 Brokers and portfolios

- `CsvImportBroker`: parses TD Direct Investing and Wealthsimple holdings and activity exports. Formats are mapped per broker and can be updated as the export formats change.
- `PaperBroker`: built-in simulator used for forward-testing and paper trading.
- Built (ADR 0015): `paper/` (engine = one session at a time with the Backtest Lab's fill/stop/slot rules, service = accounts, orders, the session runner, portfolio view, performance, journal), `api/routers/paper.py`, `ui/streamlit/page_paper.py`. Tables `paper_accounts`, `paper_positions`, `paper_orders`, `paper_equity`, `journal_entries`. Job `paper_trading` after `score_universe_job` (then `autopilot_tick`, then `evaluate_alerts`) plus cron fallbacks. CSV import skipped by the owner's choice: the real portfolio stays out of the app.
- `IBKRBroker` (late phase): uses the IBKR API with a paper account first. Hard limits: max order size, max daily loss, max positions, an allowed-symbols list, a **global kill switch**, and an audit log of every decision and order. Live trading needs an explicit per-user opt-in.

### 4.10 Alerts

- Rules: score crosses a threshold, rating changes, a pattern triggers, insider buying, a high-impact news event, a holding gets a sell signal.
- Delivered through `DiscordWebhookChannel`, with one webhook per user. Alerts are deduplicated, rate-limited, and support quiet hours.
- Built (ADR 0014): `alerts/` (rules = kinds + evaluation, delivery = quiet hours/limit/expiry/messages, briefing = template, channels = `AlertChannel` + `DiscordWebhookChannel`, service = DB). Tables `alert_settings`, `alert_rules`, `alert_events` (unique `(user_id, key)`: one alert per fact). Job `evaluate_alerts` every 15 minutes and after `score_universe_job`; the daily briefing is queued at each user's local hour. Rules read only facts public at `now` and at most 4 days old.

### 4.11 Autopilot

- Plan: `docs/AUTOPILOT.md`; ADR 0016. A champion model profile ("Autopilot", append-only versions) and challengers made by ordinary optimizer/research runs that Autopilot starts itself (one a night, never while another run is going; weekends full runs).
- Built (A1): `autopilot/` (gates = validation checks, news/social cap, block-bootstrap luck test, paper verdict, readiness; plan = source rotation, weeknight/weekend sizes, classic recipes; explain = weights in plain words; summary = Discord texts; service = DB), `api/routers/autopilot.py`, `ui/streamlit/page_autopilot.py`. Tables `autopilot_settings`, `autopilot_candidates`, `autopilot_log`. Summaries are `alert_events` of kind `autopilot`, sent whole like the briefing.

- Built (A2, ADR 0017): risk rules in `backtest/risk.py`, used by backtests, paper trading and the optimizer's risk-rule stage.
- Built (A3, ADR 0018): machine-learning models. Trees are stored in `ModelConfig.ml` (`scoring/ml.py`) and run by `score()`; they are trained by the optimizer's `ml` mode (`optimize/ml.py`) on the design years; Autopilot source `ml`.

## 5. Repository layout (proposed)

```
stockscreener/
├── CLAUDE.md
├── README.md
├── docs/            SPEC.md, ARCHITECTURE.md, PLAN.md, decisions/ (ADRs)
├── backend/
│   ├── pyproject.toml          (uv-managed)
│   ├── src/stockscreener/
│   │   ├── config.py           (pydantic-settings, reads .env)
│   │   ├── db/                 (models, session, alembic migrations)
│   │   ├── domain/             (Security, Signal, ModelConfig, ScoreResult …)
│   │   ├── providers/          (prices/, fundamentals/, news/, social/, fx/, calendars/)
│   │   ├── ingestion/          (jobs that call providers and store results)
│   │   ├── nlp/                (linking, dedup, sentiment, events, llm/)
│   │   ├── technicals/         (indicators, patterns)
│   │   ├── fundamentals/
│   │   ├── pit/                (PointInTimeView)
│   │   ├── scoring/
│   │   ├── backtest/
│   │   ├── portfolio/          (brokers/, paper, csv import)
│   │   ├── alerts/
│   │   ├── api/                (FastAPI app, routers, auth)
│   │   └── workers/            (ARQ settings, cron schedule)
│   └── tests/                  (unit/, integration/, lookahead/, fixtures/)
├── ui/streamlit/               (app.py, pages/)
├── infra/
│   ├── docker-compose.yml      (+ docker-compose.dev.yml)
│   ├── docker/                 (Dockerfiles, arm64 + amd64)
│   └── oracle/                 (provisioning notes, cloud-init, backup scripts)
└── .github/workflows/          (CI: lint, type-check, tests incl. look-ahead suite)
```

## 6. Tech stack summary

Python 3.12 · uv · FastAPI · SQLAlchemy 2 + Alembic · Pydantic v2 · Polars (+ pandas where libraries need it) · TA-Lib + pandas-ta · PyTorch CPU + Hugging Face Transformers (FinBERT) · sentence-transformers · ARQ + Redis · PostgreSQL 16 + TimescaleDB + pgvector · Streamlit + Plotly · Docker Compose · Tailscale · GitHub Actions · pytest, ruff, mypy, pre-commit.

## 7. Security and secrets

- `.env` on the server only (never committed). `.env.example` is committed with placeholder values.
- No public ports apart from SSH (key-only), or SSH over Tailscale only.
- Passwords hashed with argon2. Sessions use secure cookies.
- Broker credentials (later) are encrypted at rest. Every order passes through the risk-limit layer.

## 7a. Phase 1 implementation notes

New signals (R3, ADR 0012): 12-1 momentum and 1-month reversal (technical, own groups), gross profitability, insider buying without routine traders, and valuation vs sector peers. The last is cross-sectional: `ingestion/sector_signals.py` ranks every stock's point-in-time valuation within its sector (nightly for the last 30 days, weekly for the full history) and stores it as a signal that backtests load like earnings events. Models saved before a signal existed load it at weight 0 (`ModelConfig.schema_version`, catalog `added_in`).

Finding a stock: `providers/search.py` (Yahoo Finance search, kept to US exchanges and the TSX, stocks and ETFs, cached for an hour) behind `GET /securities/lookup`, which merges it with securities already in the database and says which are tracked. The UI (`ui/streamlit/finder.py`) lists the matching listings, the user picks one, and adding it to a watchlist enqueues `backfill_security`: prices, technical signals, fundamentals (SEC CIK match for US, Yahoo otherwise), earnings, the stock's Yahoo news and its scores, each step independent of the others.

Past S&P 500 membership (R7, ADR 0011): `providers/index_history.py` (fja05680/sp500 snapshots + Wikipedia changes), `survivorship.py` (runs, ticker changes, coverage per year), `ingestion/membership_history.py` (weekly import into `universe_members` with `source = 'history'`, nightly price backfill for former members, `load_coverage` for reports). Tiingo is used for that backfill; as the daily US source only with `TIINGO_DAILY=true`.

See `docs/decisions/0002-market-data-phase1.md` for the market-data decisions (Yahoo/Tiingo, no Alpha Vantage, Wikipedia membership limits, `securities.market`, signal conventions). Measured on real data: first load of 564 securities × 10 years ≈ 11 minutes (prices 5.5 min, signals 6 min), ~1.4 M price rows, ~2.6 M signal rows, ~800 MB database. Nightly runs are incremental.

## 8. Known risks and mitigations

| Risk | Mitigation |
|---|---|
| yfinance breaks or is blocked | Provider fallbacks, local caching, failure alerts. A paid provider can be added later through the same adapter. |
| Thin free news history limits news backtests | Archive from day one. The UI shows data coverage. |
| Weak free fundamentals for non-interlisted TSX companies | Coverage and confidence shown in the UI. The adapter allows a paid source later. |
| Survivorship bias (no delisted data) | Point-in-time index membership where available. Warnings in the UI. |
| Oracle runs out of A1 capacity (create/resize) | Pay-As-You-Go account (better capacity), retry script, never stop the VM. Nightly backups to Object Storage and a scripted rebuild; the same Compose stack can move to any other server. |
| Overfitting when tuning weights | Walk-forward analysis, out-of-sample splits, warnings on suspiciously good results. |
| Data source terms of service | Official APIs first, respect rate limits, no paywall bypassing, personal use only. |
