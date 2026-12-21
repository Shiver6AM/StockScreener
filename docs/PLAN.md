# StockScreener: Implementation Plan

> Status: **draft for review**. Each phase ends with working, tested, demo-able software. Tasks are sized for roughly one Claude Code session each. Tick boxes as work is merged.

## Phase 0: Foundations

**Goal:** an empty but running stack, locally and on Oracle.

- [x] Repo scaffolding per `ARCHITECTURE.md` §5; `uv` project; ruff, mypy, pytest, pre-commit
- [x] `config.py` (pydantic-settings) + `.env.example`
- [x] Docker Compose: Postgres (TimescaleDB + pgvector), Redis, api, worker, ui. Multi-arch images (amd64 + arm64).
- [x] Alembic setup + first migration: `users`, `securities`, `universe_lists`, `universe_members`
- [x] FastAPI skeleton: health endpoint, login/logout, admin command to create a user
- [x] Streamlit skeleton: login page + empty dashboard calling the API
- [x] ARQ worker + cron skeleton with a heartbeat job
- [x] `resource_monitor` job (CPU/memory use history; warns before Oracle's idle thresholds)
- [x] GitHub Actions CI: lint, type-check, tests
- [x] `infra/oracle/README.md`: step-by-step guide for me to create the account (Toronto region, free account type), provision the A1 VM (with retry tips for capacity errors), install Docker + Tailscale, deploy, configure backups

**Status:** built and verified locally (full stack in Docker, browser login, 23 tests). Remaining: owner deploys to Oracle by following `infra/oracle/README.md`.

**Done when:** `docker compose up` runs locally, I can log in, CI is green, and the same stack runs on the Oracle VM over Tailscale.

## Phase 1: Prices + technicals

**Goal:** see technical signals on real US and TSX stocks.

- [x] Securities master: load S&P 500 and S&P/TSX 60 membership (with change history where available); exchange, currency and sector
- [x] Exchange calendars (NYSE, TSX); timezone handling (store UTC)
- [x] `PriceProvider` adapters: Tiingo (US, optional key), yfinance (US + `.TO`) with fallback routing, rate limits, retries and usage tracking. *Alpha Vantage deliberately not implemented (ADR 0002).*
- [x] `ingest_prices` job: 10-year backfill + daily incremental; split/dividend adjustment; data-quality checks (gaps, spikes)
- [x] `FxProvider`: Bank of Canada USD/CAD daily
- [x] Indicator library (trend, momentum, volatility, volume, relative strength vs. SPY / XIU)
- [x] Candlestick patterns (TA-Lib) + first chart patterns (support/resistance breakouts, golden/death cross, 52-week highs/lows, gaps, volume spikes)
- [x] `signals` hypertable; signals normalized to a common scale
- [x] Per-user watchlists (API + UI; any ticker can be added)
- [x] UI: watchlist table, stock page with candlestick chart, indicator overlays and pattern markers
- [x] Data freshness / job status page

**Status:** built and verified against live data (Wikipedia, Yahoo, Bank of Canada): 564 securities loaded, watchlists, charts, signals and status page working; 71 backend tests. S&P 500 membership history before the first sync is incomplete (Wikipedia no longer lists removed members).

**Done when:** I add `AAPL` and `RY.TO` to my watchlist and see charts, indicators and detected patterns, refreshed automatically each evening.

## Phase 2: Fundamentals + filings

- [x] EDGAR client (company facts XBRL, submissions, Form 4); CIK ↔ ticker mapping, including interlisted Canadian companies (40-F/6-K)
- [x] Fallback fundamentals adapter for non-interlisted TSX companies, with a coverage flag
- [x] Point-in-time fundamentals (`period_end` + `filed_at`/`available_at`)
- [x] Metrics: growth, margins, FCF, leverage, ROE/ROIC, valuation ratios; percentiles vs. own history and peers
- [x] Earnings events (dates, surprise where available) and earnings calendar
- [x] Insider transactions (Form 4) signals
- [x] UI: fundamentals panel, insider activity, upcoming earnings

**Status:** built; 88 backend tests (synthetic SEC fixtures in the exact EDGAR formats, recorded Yahoo samples). Yahoo paths verified against live data. **SEC paths have not yet run against live SEC data** (needs `SEC_USER_AGENT`, which is set on the server); first live run happens on deployment. Insider trades: SEC filers only (Canadian SEDI data isn't freely available).

**Done when:** each stock page shows fundamentals as they were known on any chosen date, and fundamental signals are stored.

## Phase 3: News ingestion + sentiment

- [x] `content_items`, `content_ticker_links`, `sources`, `authors` tables
- [x] Source registry + UI (add/edit/mute/weight outlets, authors, feeds); seed a default US + Canadian source set
- [x] Adapters: RSS/Atom (generic, configurable feeds) + Yahoo per-stock news. Finnhub/Marketaux not used (keys needed)
- [x] Ticker linking (cashtags, name dictionary, ambiguity rules, `.TO` handling)
- [x] Near-duplicate grouping (SimHash + word containment; pgvector embeddings deferred, ADR 0004)
- [x] FinBERT sentiment worker; event classification rules
- [ ] Optional `LLMClient` (Claude) behind a feature flag with a spend cap (off by default): **deferred to a follow-up**
- [x] UI: news feed per stock with sentiment and source; market-wide feed

**Status:** built; 101 backend tests (feed fixtures, linking, duplicates, events, sentiment, point-in-time signals, admin-only source edits). **Not yet run against the live feeds or real FinBERT** (blocked in the build session); first live run on the server. News history starts on the first run (free feeds carry recent items only).

**Done when:** news for watchlist stocks appears within an hour, deduplicated, with sentiment and event type, and the archive grows daily.

## Phase 4: Scoring model + model editor

- [x] `PointInTimeView`: the only data access path for scoring
- [x] `ModelConfig` schema (weight tree, decay, normalization, rules, thresholds) + versioning
- [x] Seed profiles: **Swing (days–weeks)** and **Long-term (~18 months)**
- [x] `score()` pure function with contribution breakdown and confidence
- [x] `score_universe` job; `scores` hypertable
- [x] UI: composite score + rating on watchlist and stock page; waterfall breakdown with evidence links; score history over price
- [x] UI: model editor (tree with sliders, live preview on a sample of stocks, save as new version, compare versions, roll back)
- [x] Screener page across the universe

**Status:** built; look-ahead suite in `tests/lookahead` (future data never changes a score; history = live score at each close). Verified on the demo data in the browser: scoring all 565 tracked stocks under both models takes ~13 s, a year of score history ~0.3 s. Design in ADR 0005.

**Done when:** spec §11 success criteria are met. I can change a weight and see scores update, then save a named profile.

## Phase 5: Backtesting

- [x] Look-ahead-bias test suite (written **before** the engine) + survivorship handling
- [x] Event-driven engine: daily loop, strategy rules (entry/exit thresholds, sizing, stops, max hold, long-only first), costs and slippage, next-open fills
- [x] Multi-currency portfolio accounting (CAD/USD)
- [x] Metrics, equity curve, trade list, per-component attribution, data coverage report
- [x] Modes: single stock, universe/portfolio, event study, "time machine" dashboard view
- [x] Compare runs; saved runs with config snapshots
- [x] Walk-forward / out-of-sample split + overfitting warnings
- [x] UI: Backtest Lab

**Status:** built. Signals are rebuilt from full history for backtests (proved causal in `tests/lookahead/test_signal_causality.py`; rebuilt scores equal live ones). S&P 500 × 5 years runs in ~2 minutes in the background. Walk-forward = earlier/later split + year-by-year table (weights are set by hand, so there's nothing to re-optimise). Design in ADR 0006.

**Done when:** I can backtest both default profiles on US and TSX stocks over 5+ years (technical + fundamental) and the most recent period for news, compare versions, and see attribution.

## Phase 6: Social + credibility

- [x] Reddit adapter (configurable subreddits, including r/CanadianInvestor); StockTwits if free access exists (it doesn't: sign-ups closed; ADR 0013)
- [x] Bot/spam/pump detection heuristics
- [x] Source and author credibility scoring (weekly job) + leaderboard UI
- [x] Social sentiment signals in the model (low default weight for Long-term)

## Phase 7: Alerts, paper trading, portfolio

- [x] Alert rules engine + `DiscordWebhookChannel` (per-user webhook, dedup, quiet hours):
  Alerts page, `evaluate_alerts` every 15 min + after scoring, ADR 0014 — 2026-12-05
- [x] Daily briefing (template-based; Claude-written once `LLMClient` exists) — 2026-12-05
- [ ] CSV import for TD Direct Investing and Wealthsimple holdings/activity: skipped by the
  owner's choice (2026-12-05: the real portfolio stays out of the app)
- [x] Portfolio view for paper accounts (CAD/USD), sell-signal flags on holdings — 2026-12-05
- [x] Paper trading (manual orders + a chosen model run forward with the Backtest Lab's rules):
  Paper trading page, `paper_trading` job after scoring, ADR 0015 — 2026-12-05
- [x] Trade journal (own notes + automatic "why the model traded" entries) — 2026-12-05

## Autopilot (self-improving champion/challenger) *(approved 2026-12-05; see docs/AUTOPILOT.md, ADR 0016)*

- [x] A1: orchestrator (`autopilot_tick`), candidates + gates + challenger paper accounts,
  promotion with the luck test, news/social cap, Discord daily/weekly/monthly, Autopilot page
  — 2026-12-05
- [x] A2: risk overlays (bad-market cash rule, per-stock/sector caps, cost-aware trades as a
  minimum hold, TFSA dividend withholding) in backtests, paper and the optimizer, ADR 0017
  — 2026-12-05
- [x] A3: ML challengers (gradient-boosted trees as a model kind, nightly scores, explanations; ADR 0018)
- [x] Review fixes after the first week (ADR 0019): trading pace and real costs, drawdown judged against the index, champion as the yardstick, fair random portfolios, steadier weight search
- [x] Continuous Autopilot (full runs back to back, clear of the nightly jobs) and automatic progress checks (ADR 0020)
- [x] Automatic review: compact review file to a private GitHub repo, read by a daily scheduled Claude session (ADR 0021)
- [x] Search memory: runs build on earlier runs' best weightings, broad to narrow, earlier trials counted in the deflated Sharpe (ADR 0022)
- [x] Lessons experiment: every weight at its best value alone, tested as it is, re-derived per judge year (ADR 0026)
- [x] Walk-forward judge: re-tune on the years before each year, test on that year; promotions rest on that record and paper (ADR 0023)
- [x] Autonomous maintenance: the daily reviewer merges its own fixes and spaced, design-year-justified method changes under guardrails (ADR 0024)
- [ ] A4: smaller companies (S&P 600, Canadian small caps) with a survivorship discount
- [ ] A5: real-money readiness and a "trades to place" list for manual TFSA trading

## Phase 8: Advanced (prioritize later)

- [ ] IBKR Canada adapter (paper account first) with risk limits, kill switch, audit log, explicit opt-in
- [ ] Macro regime detection (FRED) and regime-dependent weights
- [ ] ML weight learner shown alongside the manual model
- [ ] "Ask about this stock" chat (Claude, optional)
- [ ] Next.js PWA front end (mobile-friendly, push notifications) reusing the FastAPI API
- [ ] Options-flow signals (if a free source exists)
- [ ] Optional paid data adapters

## Backlog (not yet scheduled)

Items requested by the owner. Pick up between phases or alongside a related phase.

### B1. "How to read this" guidance on the stock page *(requested 2026-12-02, built 2026-12-02)*

**Goal:** teach how to interpret each chart and table, and which indicator patterns to look for, without leaving the page.

- [x] An **ⓘ "How to read this"** button next to each section, opening a modal (`st.dialog`; works on phones):
  - **Price chart:** candlesticks, the 20/50/200-day averages, Bollinger bands, event markers (solid = chart events, open = candlestick patterns; up = bullish, down = bearish).
  - **Volume:** what volume confirms or contradicts; volume spikes.
  - **RSI:** the 30/70 zones, "leaving oversold/overbought", divergence from price.
  - **MACD:** line vs signal-line crosses, histogram momentum.
  - **Signal readings table:** what the −1…+1 score means, and the trend/momentum vs mean-reversion styles.
  - **Event hit rates:** how to read them, and why they're descriptive only (small samples, past ≠ future).
  - **Fundamentals / Insiders / Earnings tabs:** TTM, growth, margins, ROE, P/E and P/S vs own history and sector percentiles, why some ratios are hidden for banks, open-market buys vs routine sales, 10b5-1 plans, earnings surprises.
- [x] Each modal has: **What it shows → How to read it → Common signals to watch for → Pitfalls** (e.g. RSI can stay overbought in strong uptrends; one indicator alone is weak; confirm with volume/trend).
- [x] **Uses the current stock's own numbers** where helpful, e.g. "RSI is 34: close to the oversold zone (30)" or "P/E is in the 20th percentile of its 5-year range: cheaper than usual".
- [x] **Hover tooltips** on event markers and table headers with one-line explanations; the modal has the detail.
- [x] A **Glossary** page listing every indicator, event and metric, linked from the modals.
- [x] Content lives in one editable file (e.g. `ui/streamlit/guide_content.md` or YAML), not scattered through the code.
- [x] Every modal carries the "Personal research tool, not investment advice" note.
- [x] Tests: every chart panel, signal type and metric shown in the UI has a guide entry (so new indicators can't ship undocumented).

### B2. Automatic deploys *(requested 2026-12-02, built 2026-12-02)*

- [x] Server-side timer (every 5 min) deploys new commits on `main` once their GitHub checks pass; result posted to the admin Discord webhook; failed commits skipped until a newer one; shared lock with `deploy.sh`.

### B3. Intraday prices for day trading *(requested 2026-12-02, not scheduled)*

**Goal:** minute-level prices and alerts for the stocks being actively watched. Original scope was swing + long-term; this adds a day-trading view.

Free-data limits: real-time US is free only for a single exchange (IEX) or with a 15-minute delay for the full feed; real-time TSX is essentially never free (IBKR market data, paid, needs owner approval). Free 1-minute history is days to weeks deep, so intraday backtests need us to collect our own history first.

- [ ] **Step 1 (free):** 5-minute bars from Yahoo for watchlist stocks during market hours (US near real-time, TSX ~15 min delayed); `intraday_bars` hypertable with compression, ~30 days raw + longer 5-min aggregates; starts building our own history
- [ ] Intraday indicators: VWAP, opening-range breakout, relative volume (vs same time of day), pre-market gap, intraday support/resistance; glossary + guide entries
- [ ] Intraday chart on the stock page; Discord alerts on intraday events (needs the Phase 7 alert engine, or a minimal version of it)
- [ ] News every 5 minutes for watchlist stocks during market hours
- [ ] **Step 2:** real-time US stream (Alpaca IEX free feed or Finnhub websocket; free key) behind the provider interface
- [ ] **Step 3:** real-time TSX via IBKR market data (with Phase 8; paid, owner approval)
- [ ] Point-in-time: a bar is available at its close; intraday signals stay out of the daily `score()` unless a profile opts in

### B4. Systematic model optimization *(requested 2026-12-02, plan drafted, not scheduled)*

Plan and research in `docs/MODEL_OPTIMIZATION.md`. Pieces need approval one by one.

- [x] R0: backtest fixes (overlap-corrected t-stats, equal-weight benchmark) — 2026-12-02
- [x] R1: daily analyst-estimate/recommendation/short-interest snapshots
  (`analyst_snapshots` job, weekdays 22:20 Toronto); 20 years of prices (history re-downloads
  once when `PRICE_HISTORY_YEARS` grows); USD/CAD noon rates back to 2007-05-01 — 2026-12-03
- [x] Research kit (R2 dataset + R4 signal scorecard + R8 gradient-boosting comparison):
  Research page, `research_job`, `stockscreener research run|export|analyze`, report.md +
  summary.json (< 30 KB) + suggested model version, look-ahead tests — 2026-12-03
- [x] R5 optimizer: Optimizer page, `optimizer_job`, `stockscreener optimize run|export`;
  weightings by design IC, trading rules and cutoffs by simulated Sharpe from a plateau,
  overfitting checks, suggested model version + recommended backtest rules (ADR 0008)
- [x] R10a deep search over weights: `deep` option on optimizer runs (Optimizer page checkbox),
  fast re-scoring checked against `score()`, sensitivity curves, random + guided search, pair
  heatmaps, plateau + shrink, walk-forward, look-ahead test (ADR 0009) — 2026-12-04
- [x] R10b indicator settings in the model, swept: `ModelConfig.technicals`, model editor
  Indicators tab, live recompute for non-default settings, `deep_indicators` option (Optimizer
  page checkbox, `--deep-indicators`), per-option variant captures, look-ahead tests (ADR
  0010) — 2026-12-04
- [x] R7 survivorship fix: past S&P 500 membership since 1996 (fja05680/sp500 + Wikipedia
  changes), former members as securities, price backfill (Yahoo, then Tiingo free tier),
  coverage per year in backtests/research/optimizer, `data history` / `data former-prices`
  (ADR 0011) — 2026-12-05
- [x] R3 new signals: 12-1 momentum, 1-month reversal (own groups), gross profitability,
  valuation vs sector peers (cross-sectional, stored nightly + weekly full history), insider
  buying without routine traders (4 years of Form 4s); saved models get new signals at weight
  0 (`schema_version` 2) (ADR 0012) — 2026-12-05
- [ ] R6, R9: not approved yet

### B5. Stock search and more TSX stocks *(requested 2026-12-04, built 2026-12-05)*

- [x] Find a stock by company name or ticker (Yahoo search, US exchanges + TSX), confirm the
  listing, add it to a watchlist; adding fetches prices, signals, fundamentals, earnings, news
  and scores (`/securities/lookup`, `ui/streamlit/finder.py`, fuller `backfill_security`)
- [x] S&P/TSX Composite (~220 stocks) tracked daily and offered in the screener, backtests,
  research and the optimizer (today's members only: no join/leave history)

## Working agreements

- Small PRs/commits per task, with tests. Update docs when behaviour changes.
- Any new external dependency must support arm64 and fit free tiers, or be flagged.
- Record significant decisions as short ADRs in `docs/decisions/`.
