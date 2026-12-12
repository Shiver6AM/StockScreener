# CLAUDE.md

Personal stock research tool: news/social sentiment + technical + fundamental analysis → composite buy/sell rating, with an editable weight model, backtesting, alerts and (later) paper/auto trading. US + TSX stocks. Swing (days–weeks) and long-term (~18 months) horizons.

**Read first:** `docs/SPEC.md` (requirements; §1a = decisions), `docs/ARCHITECTURE.md` (design), `docs/PLAN.md` (phased tasks; tick boxes as work lands).

## Status

Phases 0–5 are built (foundations; prices + technicals; fundamentals, insiders, earnings; news + sentiment; scoring model + editor + screener; backtesting), plus B1 guidance pop-ups/glossary, B2 automatic deploys, R0/R1, the research kit (R2+R4+R8) and the R5 optimizer R10 (deep search over weights, R10a, and indicator settings, R10b), R7 (survivorship fix: past S&P 500 members and their prices), stock search + S&P/TSX Composite, R3 (new signals), Phase 6 (social: Reddit, spam/pump checks, credibility) and Phase 7 (alerts to Discord + daily briefing; paper trading, portfolio view, trade journal; no CSV import, by the owner's choice), and Autopilot stages A1–A3 (`docs/AUTOPILOT.md`; A4–A5 planned). The app runs on the owner's Oracle server. **Don't start a phase until the owner approves it.**

## Stack

Python 3.12 (uv), FastAPI, SQLAlchemy 2 + Alembic, Pydantic v2, Polars, TA-Lib/pandas-ta, FinBERT (PyTorch CPU), ARQ + Redis, PostgreSQL 16 + TimescaleDB + pgvector, Streamlit (MVP UI, talks only to the API), Docker Compose. Deployed on Oracle Cloud Always Free (**ARM64**), private access via Tailscale.

## Commands

```bash
# Full stack (from repo root; needs .env, copied from .env.example)
docker compose -f infra/docker-compose.yml --env-file .env up -d --build
docker compose -f infra/docker-compose.yml --env-file .env exec api stockscreener create-user --admin

# Backend (from backend/)
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy                                   # strict, src/ only
uv run pytest                                 # unit; integration tests skip without a DB
TEST_DATABASE_URL=postgresql+asyncpg://stockscreener:test@localhost:5433/stockscreener_test \
TEST_REDIS_URL=redis://localhost:6380/0 uv run pytest   # + integration (DB is WIPED; URL must contain "test")
uv run alembic upgrade head                   # migrations (uses DATABASE_URL)
uv run alembic revision -m "..."              # new migration; then edit by hand, keep models in sync
uv run stockscreener --help                   # admin CLI (create-user, list-users, db-check)
uv run stockscreener data bootstrap|universes|history|former-prices|sector-history|prices|fx|signals|sec|yahoo-fundamentals|snapshots|news|social|social-credibility|scores|alerts|paper|autopilot   # run data jobs now
uv run stockscreener research run --user-id 1 --profile-id 1 [--universe sp500] [--out DIR]   # research run now
uv run stockscreener research export RUN_ID --out DIR | research analyze run_7.parquet --out DIR
uv run stockscreener optimize run --user-id 1 --profile-id 1 [--size quick] [--research-run 7] [--deep] [--deep-indicators] [--out DIR]   # optimizer now
uv run stockscreener optimize export RUN_ID --out DIR
uv run stockscreener autopilot export [--user-id 1] [--out autopilot_export.json]   # review export (also on the Autopilot page)

# UI (from ui/)
uv sync && uv run streamlit run streamlit/app.py   # needs API_BASE_URL (default http://localhost:8000)
```

A throwaway test DB: `docker run -d -p 5433:5432 -e POSTGRES_USER=stockscreener -e POSTGRES_PASSWORD=test -e POSTGRES_DB=stockscreener_test timescale/timescaledb-ha:pg16`.
The look-ahead-bias suite (`tests/lookahead`) must always pass; extend it with any change to scoring, PIT or backtest code.

## Layout notes

- `backend/src/stockscreener/`: `config.py` (settings), `auth.py` (users/sessions), `resources.py` (Oracle idle guard), `db/` (models, session), `api/` (FastAPI), `workers/` (ARQ jobs + cron), `cli.py`.
- `backend/migrations/`: hand-written Alembic migrations. `tests/integration/test_system.py` runs `alembic check`, so models and migrations must match.
- Auth: opaque bearer tokens, stored as SHA-256 hashes in `user_sessions` (see `docs/decisions/0001-auth-bearer-sessions.md`). `AUTH_DISABLED=true` parks sign-in: requests without a valid token act as the first admin (`api/deps.owner_account`) and the UI skips its login page. Owner's choice while the app is private on Tailscale; turn it off before sharing.
- `markets.py` (US/TSX, calendars, symbol forms), `providers/` (yahoo, tiingo, bankofcanada, wikipedia, router), `ingestion/` (universes, prices, fx, signals, job tracking), `technicals/` (indicators, patterns/events, normalized signals), `prices.py` (adjusted closes), `securities.py`.
- Securities store symbols without suffix plus `market` (`RY` + `TSX`); show them with `display_symbol` (`RY.TO`).
- Tracked lists (`securities.TRACKED_LISTS`): S&P 500, S&P/TSX 60, S&P/TSX Composite (`tsxcomp`, ~220, Wikipedia, today's members only) and benchmarks, plus every watchlist stock.
- Stock search: `providers/search.py` (`yf.Search`, US exchanges + TSX only, fixture `tests/fixtures/yahoo_search.json`) → `GET /securities/lookup` → `ui/streamlit/finder.py` (pick a listing, add to a watchlist). `workers/jobs.backfill_security` then fetches prices, signals, fundamentals, earnings, news and scores for it.
- Fundamentals: `providers/sec.py` (EDGAR; needs `SEC_USER_AGENT`), `providers/yahoo_fundamentals.py`, `fundamentals/` (concepts, facts = point-in-time extraction, metrics = TTM snapshots + daily valuation, signals, form4, mapping = CIK matching). Facts keep every published version with `available_at` (EDGAR acceptance time, read as US Eastern = conservative). Never use facts without filtering on `available_at`.
- The privacy hook blocks putting the owner's email into commands; SEC live tests need `SEC_USER_AGENT` set by the owner (cloud sessions can't use `!`). Use the fixtures in `tests/fixtures/sec_*` (synthetic, EDGAR format).
- News: `news/` (feeds parsing, linking, dedup, events, sentiment = FinBERT with lexicon fallback, signals), `providers/news.py`, `ingestion/news.py` + `news_signals.py`, `api/routers/news.py`. Sources are a shared registry edited by admins. FinBERT is installed in the Docker image (CPU torch, build arg `INSTALL_FINBERT`), not in `uv.lock`.
- Scoring: `scoring/` (catalog = signal → group → category, config = `ModelConfig` + default profiles, pit = `PitData`/`PointInTimeView`, engine = `score()`, data = DB loader, service = profiles/versions/live/history/`score_universe`), `api/routers/scoring.py` (`/models…`, `/securities/{s}/score`, `/score-history`, `/scores/watchlist/{id}`, `/screener`). Model versions are append-only; see ADR 0005.
- Backtesting: `backtest/` (config = `StrategyConfig`/`BacktestSpec`, history = rebuild signals from full history + `score_series`, simulate = next-open fills/stops/costs/CAD-USD, metrics, attribution = IC/by-rating/by-driver, events = event study, report = coverage/warnings/time machine, service = DB loading + process pool + `execute`), `api/routers/backtests.py`, `ui/streamlit/page_backtest.py`. Signals used by backtests must stay causal (`tests/lookahead/test_signal_causality.py`). See ADR 0006.
- Guide/glossary text lives in `ui/streamlit/guide_content.md`; `tests/unit/test_guide_coverage.py` fails if any indicator/event/signal/metric lacks a glossary entry, so add one with every new signal.
- Research kit (`docs/MODEL_OPTIMIZATION.md` §10a, ADR 0007): `research/` (config = `ResearchSpec`/`Splits`/`all_on`, dataset = rows of `sig:`/`raw:`/`cat:` readings + `fwd*` labels, stats, scorecard, models = walk-forward incl. scikit-learn trees, suggest, report, analyze = no-DB analysis, service = DB + job), `api/routers/research.py`, `ui/streamlit/page_research.py`, table `research_runs`, Parquet in `RESEARCH_DIR`. Labels are the only forward-looking columns (`tests/lookahead/test_research_pit.py`).
- Optimizer (R5, `docs/MODEL_OPTIMIZATION.md` §10b, ADR 0008): `optimize/` (config = `OptimizerSpec`/`Rules`/grids, weights = candidates + IC judging, panel = the two scoring passes, rules = `simulate` jobs in a process pool + plateau, checks = deflated Sharpe/PBO/bootstrap, search = rules + checks stages, pipeline = `Context`/`finish`/`run_offline`, report, service = DB + job), `api/routers/optimizer.py`, `ui/streamlit/page_optimizer.py`, table `optimizer_runs`. Every choice uses design years only (`tests/lookahead/test_optimizer_pit.py`); the holdout is never used. Deep search (R10a, `spec.deep`, ADR 0009): `optimize/fast.py` (captured readings + fast composite that must match `score()`; checked every run) and `optimize/deep.py` (sensitivity, random + guided search, plateau + shrink, walk-forward). A scoring-engine change must be mirrored in `fast.Readings` (`tests/unit/test_deep_search.py` catches drift).
- Indicator settings (R10b, ADR 0010): `technicals/settings.py` (`TechnicalSettings` in `ModelConfig.technicals`; `AFFECTS` = signals each setting changes, tested). Defaults = the old fixed values; nightly signals use them. Backtests/optimizer rebuild signals with the model's settings; live scoring recomputes technical signals for non-default settings (`scoring/data.technical_signals`). `deep_indicators` adds `ind:*` knobs (`optimize/fast.OPTIONS`) from per-option variant captures. A new setting needs an `AFFECTS` entry, a `DESCRIPTIONS` entry and options.
- New signals (R3, ADR 0012): `longmom.ret_12_1`, `reversal.ret_21` (technical, own groups), `fundamental.gross_profitability`, `insider.opportunistic_90d` (`fundamentals/signals.mark_routine`), and `fundamental.value_vs_sector`: cross-sectional (`fundamentals/sector.py` pure, `ingestion/sector_signals.py`: nightly last 30 days in `sec_daily`, weekly full history `sector_history`), stored with full history and read by backtests through `load_inputs`. Catalog entries carry `added_in`; `ModelConfig.schema_version` (now 2) makes a model saved earlier load new groups/signals at weight 0. A new signal needs an `ADDED_IN` entry (bump `SCHEMA_VERSION`) and a glossary entry. The technical signal job deletes only `TECHNICAL_TYPES`.
- Social (Phase 6, ADR 0013): `providers/social/` (`SocialProvider`; `reddit.py` = Data API with the owner's keys, else public RSS; `REDDIT_MODE`), `social/` (posts = parsing, linking = cashtags/bare tickers, spam = per-post flags, credibility = track records, signals = `social.*` incl. pump warning), `ingestion/social.py` (hourly `social_ingest`, only posts about tracked stocks), `ingestion/social_signals.py` (weights = credibility snapshot known when posted; `SOCIAL_MIN_MARKET_CAP_USD`), `ingestion/social_credibility.py` (weekly), `api/routers/social.py`, `ui/streamlit/page_social.py`. Category `social` (`added_in` 3, `SCHEMA_VERSION` 3; earlier models get it at weight 0). Social and news have no history: `scoring/catalog.NO_HISTORY_CATEGORIES` keeps them out of optimizer/research tuning. Fixtures `tests/fixtures/reddit_*` (synthetic, Reddit's formats).
- Alerts (Phase 7, ADR 0014): `alerts/` (rules = 7 kinds with Pydantic params + pure `evaluate`, delivery = quiet hours/hourly limit/expiry/Discord-sized messages, briefing = template, channels = `AlertChannel` + `DiscordWebhookChannel`, service = load facts/store/deliver/briefing), `api/routers/alerts.py`, `ui/streamlit/page_alerts.py`, tables `alert_settings` (webhook URL is a secret: API shows it masked), `alert_rules`, `alert_events` (unique `(user_id, key)` = one alert per fact). `evaluate_alerts` every 15 min + queued after `score_universe_job`. Rules use only facts with `available_at <= now`, at most 4 days old (`rules.LOOKBACK`). Tests pass a fake channel factory; no live Discord calls.
- Paper trading (Phase 7, ADR 0015): `paper/engine.py` (pure: `run_session` = splits/dividends, fills at the open only for orders placed before it, stops/targets, close valuation; `decide` = model exits/entries with `StrategyConfig`, same slot/cooldown/rebalance rules as `backtest/simulate`), `paper/service.py` (accounts, orders, `process_account` walks sessions after `processed_through`, waits for bars and scores, `run_paper`, portfolio view with sell flags, performance vs SPY/XIU, journal), `api/routers/paper.py`, `ui/streamlit/page_paper.py`, tables `paper_accounts`/`paper_positions`/`paper_orders`/`paper_equity`/`journal_entries`. Job `paper_trading` queued after `score_universe_job` (it then queues `evaluate_alerts`). Never a real order. No real-portfolio import (owner's choice).
- Autopilot (ADR 0016, `docs/AUTOPILOT.md`): `autopilot/` (gates = validation checks + drawdown ≤25% + news/social cap 10% + block-bootstrap `prob_better` + `paper_verdict` + `readiness`; plan = `next_experiment` rotation tweak → fresh (`all_on`) → research (weekends) → classic; explain; summary; service = settings/champion/`advance`/`launch`/`queue_summaries`/`tick`/`run_autopilot`), `api/routers/autopilot.py`, `ui/streamlit/page_autopilot.py`, tables `autopilot_settings`/`autopilot_candidates`/`autopilot_log`. Job `autopilot_tick` queued after `paper_trading` (then `evaluate_alerts`) + cron. Champion = profile "Autopilot" (promotion appends a version) + paper account; each challenger in paper gets its own profile + auto account (max 3). Summaries = `alert_events` kind `autopilot` (`alerts/delivery.WHOLE_TEXT`). The holdout is never used (`tests/lookahead/test_autopilot_pit.py`). Realistic trading and a steady search (ADR 0019): runs compare with the champion (`OptimizerSpec.champion`/`champion_strategy`), at most `MAX_TRADES_PER_YEAR` round trips (`max_trades_per_year`, design-year trades), drawdown limit = max(25%, index's fall + 5), a challenger passes by beating the index or clearly beating the champion (`GateResult.tier`); deep search weights need walk-forward support, move half way (`deep.settle`) and keep every group ≥ 0.25; random portfolios pair stocks for 63 sessions; `seed` = candidate id. Review export: `autopilot/export.py` (`build_export` = settings, digest, champion versions, candidates with weight moves, optimizer/research summaries, weekly paper records, log; ML trees left out) → `GET /autopilot/export`, the page's "Export for review", CLI `autopilot export`.
- Risk rules (A2, ADR 0017): `backtest/risk.py` (pure, shared by `backtest/simulate` and `paper/engine`): bad-market rule (`market_filter_days`/`_sell_pct`: index below its N-day average → no buys in that market, trim the weakest once when it turns), `max_position_pct`, `max_per_sector` (`SimSecurity.sector`), `min_hold_sessions`, `us_dividend_withholding_pct` (backtests via `PriceSeries.div_yield`; paper on each dividend). All off by default. Paper reads the index state with `paper/service.market_regimes`. Optimizer tries them after the cutoffs (`optimize/config.overlay_grid`, kept only above `OVERLAY_MARGIN`). Look-ahead: `tests/lookahead/test_risk_pit.py`.
- Machine-learning models (A3, ADR 0018): `scoring/ml.py` (`MlModel` = trees as plain arrays in `ModelConfig.ml`, predict, Saabas parts), `score()` runs them on `engine.readings` (all_on readings), `optimize/ml.py` (`OptimizerSpec.ml`: trains `HistGradientBoostingRegressor` on design rows of pass-1 `sig:` columns, checks the copy against scikit-learn). Weight search on an ML model is refused; Autopilot source `ml`. A change to `readings` or the composite mapping must keep `tests/unit/test_ml.py::test_trained_composites_match_score` passing.
- Analyst snapshots (R1, `docs/MODEL_OPTIMIZATION.md` §4c): `ingestion/snapshots.py` + `YahooFundamentals.analyst_snapshot`, tables `analyst_snapshots`/`estimate_snapshots`, one row per market-local day; read them point-in-time by `fetched_at`. Not used in scoring yet. An empty Yahoo answer is never stored (yfinance hides blocked requests).
- Survivorship (R7, ADR 0011): `providers/index_history.py` (fja05680/sp500 snapshots, MIT + Wikipedia "Historical components of the S&P 500" changes), `survivorship.py` (runs, ticker-change merging, coverage per year; pure), `ingestion/membership_history.py` (`import_history` weekly: closed runs as `universe_members.source='history'`, rebuilt each time; `backfill_prices` nightly: Yahoo then Tiingo within free-tier limits, kept only if covering ≥50% of member sessions; `load_coverage` for reports). Former members are ordinary securities, not tracked by daily jobs, mostly without fundamentals. Tiingo is the daily US source only with `TIINGO_DAILY=true`.
- Price history: `PRICE_HISTORY_YEARS` (default 20). `securities.history_from` records how far back was requested; a larger setting re-downloads each history once. USD/CAD before 2017 is Bank of Canada's legacy noon rate (from 2007-05-01).
- Signals: continuous (last ~400 days) + events (full history), score −1..+1, `available_at` = session close. Writes are incremental; pass `full_ids` after a price re-fetch.
- Tests use recorded fixtures in `tests/fixtures/` (yfinance CSVs, Bank of Canada JSON, trimmed Wikipedia tables) and `tests/helpers.FakePriceProvider`. No live calls in tests.
- `infra/`: Compose stack, Dockerfiles (multi-arch), `oracle/` deploy guide and scripts (incl. `retry-create.sh`; `auto-update.sh` + `install-auto-update.sh` = systemd timer that deploys `main` after its GitHub checks pass, so merging to `main` deploys).
- UI pages: `ui/streamlit/page_*.py`; charts in `charts.py` (unit-tested in `ui/tests`). Streamlit sessions don't survive a browser reload (log in again).

## Non-negotiable rules

1. **No look-ahead bias.** Scoring code reads data only through `PointInTimeView` (filters on `available_at <= as_of`). Fundamentals are keyed by filing date, not period end. Live scoring and backtests use the same `score()` function. Any change to scoring, PIT or backtest code needs look-ahead tests.
2. **Timestamps:** store UTC, timezone-aware. Use exchange calendars (XNYS, XTSE) for trading days. Display in market time.
3. **Currencies:** every security has a currency. Convert with point-in-time Bank of Canada USD/CAD rates. Never mix currencies silently.
4. **External sources go through provider interfaces** (`providers/`), with rate limiting, caching, retries and quota tracking. Free tiers only unless the owner approves otherwise. Respect terms of service. No scraping that a site forbids, no paywall bypassing.
5. **Secrets** only in `.env` (never committed). Keep `.env.example` updated.
6. **ARM64:** every new dependency/image must work on linux/arm64.
7. **Multi-user:** user-owned data (watchlists, model configs, portfolios, alerts) is always scoped by `user_id`. Market data is shared.
8. **Trading safety:** never place real orders. Live broker code (Phase 8) must go through the risk-limit layer and kill switch and needs explicit owner opt-in.
9. **Model configs are versioned and never overwritten.**
10. The Claude API is optional, behind `LLMClient`, off by default, with a spend cap.

## Conventions

- Type hints everywhere. mypy strict on `src/`. Pydantic for config and external payloads.
- Polars for analytics. pandas only where a library requires it.
- Tests next to the behaviour: unit for pure logic, integration with a dockerized Postgres, fixtures recorded from providers (no live API calls in CI).
- Small, focused commits. Update `docs/` and this file when commands or architecture change. Significant decisions go in `docs/decisions/` as short ADRs.
- UI text and the app must show "Personal research tool, not investment advice."
