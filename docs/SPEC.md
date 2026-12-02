# Project Brief: Stock Signal & Research Platform (working name: "SignalDesk")

> **How to use this document:** Save it as `docs/SPEC.md` in a new, empty repository and start Claude Code there with:
>
> *"Read docs/SPEC.md. Before you write any code, ask me the open questions in Section 12. Then write `docs/ARCHITECTURE.md` and a phased `docs/PLAN.md`, create a `CLAUDE.md` for the repo, and wait for my approval before starting Phase 1."*

---

## 1. Vision

Build a personal research tool that helps me find stocks to **buy or sell**. It combines three kinds of input:

1. **News and social sentiment**: what reputable outlets, analysts and online communities are saying.
2. **Technical analysis**: price and volume history, indicators and chart patterns.
3. **Fundamental analysis**: earnings, financial statements, valuation, insider and institutional activity.

These feed into a **composite score and recommendation** for each stock. I can see exactly why a stock got its score, adjust the model behind it (down to individual sources and authors), and **backtest** any version of the model to see how it would have performed.

This tool supports my decisions. It never trades on its own unless I explicitly turn that on in a later phase.

---

## 1a. Decisions So Far

| Decision | Answer | What it means for the design |
|---|---|---|
| **Trading horizon** | **Swing (days to weeks)** and **long-term (about 18 months)** | Ship two default model profiles (below). **Daily bars are enough**, so no intraday data is needed. Backtests use holding periods of about 5–60 trading days (swing) and 6–18 months (long-term). |
| **Data budget** | **Free tiers only** (for now) | Everything must run on free sources. Paid vendors sit behind the same adapter interface, so they can be switched on later without a rewrite. |
| **Universe** | **US + Canadian (TSX) stocks.** Start with my watchlist, the **S&P 500** and the **S&P/TSX 60**; **must be expandable** | Refresh once a day after the close. Watchlist stocks get full news and social coverage. The rest of the universe gets prices, technicals and fundamentals for screening. Screening candidates can be promoted to the watchlist. The universe is a **configurable set of lists**: add any single ticker in the UI, or add whole index lists later (e.g., Nasdaq-100, S&P 400/600, TSX 60), within free-tier data limits. |
| **Front end** | **Streamlit MVP first** | Build the Phase 1–5 dashboard in Streamlit, on top of a clean FastAPI/service layer, so a Next.js UI can replace it later without touching the backend. |
| **Hosting** | **Oracle Cloud Always Free**, **Toronto** region, on a **Pay-As-You-Go account** (upgraded 2026-12-02 for Arm capacity and to avoid idle reclamation), protected by a quota policy that only allows Always Free resources plus a $1 budget alert | Must run within small, free resources. Use Docker Compose, keep the memory footprint small, use Tailscale for private access, and back up nightly to free object storage. |
| **Brokerage** | I trade at **TD Direct Investing** and **Wealthsimple** (Canada). **Eventually auto-trade.** | Neither TD nor Wealthsimple offers a public trading API, and Wealthsimple has warned users of unofficial APIs. Questrade's API doesn't allow retail order entry. Alpaca's paper trading is open to Canadians, but its live trading is not. **Plan:** (1) **CSV import** of TD and Wealthsimple holdings and transactions; (2) a **built-in paper-trading simulator** (no broker needed); (3) for eventual live auto-trading, **Interactive Brokers (IBKR) Canada**, which offers a full retail API and free paper-trading accounts. Paper first, with hard position and loss limits, a manual kill switch and full audit logging. The order/execution layer sits behind a broker interface from the start. |
| **Canada support** | TSX listings alongside US | Tickers carry exchange and currency (e.g., `RY.TO` in CAD). Daily USD/CAD rates from the Bank of Canada (free). Exchange calendars for both NYSE and TSX. Canadian benchmarks (e.g., XIU/XIC) alongside SPY. Canadian news sources and communities in the default source set (e.g., Globe and Mail, Financial Post, BNN Bloomberg, r/CanadianInvestor). **Fundamentals gap:** SEC EDGAR only covers interlisted Canadian companies (40-F/6-K filers). Other TSX names rely on free-tier vendor fundamentals, and the UI shows lower data coverage and confidence for them. Portfolio view can report in CAD or USD. |
| **Users** | **Just me for now**, but my wife and brother-in-law may use it later | Build with **real user accounts from day one** (login, per-user watchlists, model profiles, portfolios and alerts), with shared market, news and fundamentals data. No public sign-up; I create accounts. |
| **Alerts** | **Discord** or push notifications | Phase 7: **Discord webhooks** first (free; the Discord phone app gives push notifications). Each user sets their own webhook. Native or PWA push can come with the later Next.js front end. Keep alert delivery behind an interface. |
| **Sources** | No starter list | Claude Code proposes a sensible **default source set** (reputable outlets, main investing subreddits). Everything is editable in the UI: add or remove outlets, authors, subreddits and accounts at any time. |

**Two default model profiles:**
- **Swing (days–weeks):** technicals and momentum weighted higher, plus news and earnings catalysts. Fast time decay (news half-life of hours to days). Exits on stop or target, or after a maximum hold of about 60 trading days.
- **Long-term (~18 months):** fundamentals weighted highest (valuation, growth, quality, estimate revisions, insider buying). Technicals used mainly for entry timing and trend confirmation. Slow decay (weeks to months). Social sentiment weighted low by default.

**What "free tiers only" means for each data type.** Claude Code: verify the current free-tier limits of each vendor, because they change often.

| Need | Free approach | Limitation to design around |
|---|---|---|
| Daily price history | Tiingo free tier, Alpha Vantage free tier, Stooq; `yfinance` as a prototyping fallback | Request and symbol limits mean **aggressive local caching** and a modest universe (e.g., a watchlist plus the S&P 500, updated once a day after market close). |
| Fundamentals, filings, insider trades | **SEC EDGAR** (XBRL "company facts" API, filings index, Form 4) | Free and complete. Includes filing dates, which gives point-in-time data. This becomes the **backbone** of the long-term profile. |
| Earnings dates and surprises | Finnhub free tier, or derived from EDGAR filings | Consensus estimates are limited on free tiers. Fall back to growth vs. prior periods. |
| News | Finnhub free company news, Marketaux free tier, outlet RSS feeds | **Little free historical news.** Start archiving news **from day one** so the history builds up over time. Until then, news backtests only cover the recent window. |
| Social | Reddit API (personal, non-commercial use) | X has no useful free read access, so X is **deferred**. Facebook and Instagram are deferred. Check what StockTwits currently offers. |
| Sentiment / NLP | **FinBERT running locally** (free) | The Claude API is **paid**. Make it an optional feature that is **off by default**, with a monthly spend cap, for summaries and event classification. |
| Macro | FRED API (free) | None of note. |
| Delisted stocks (survivorship bias) | Very limited for free | Document this bias clearly in backtest results. Keep the design ready to add a paid source later. |
| Hosting | Run locally with Docker, or a home PC or always-free cloud tier | See Section 5. |

**Backtesting consequence:** technical and fundamental backtests can go back many years using free data. News and social backtests are limited to the period the tool has been archiving, plus whatever history the free APIs return. The backtest UI should show **data coverage per component** for the chosen period, so results aren't misleading.

---

## 2. Core Components

### 2.1 News & Social Ingestion Engine

**Goal:** Continuously collect, deduplicate, tag and score content about the stocks I track.

**Source categories (in priority order, based on how practical they are):**

| Category | Candidate sources | Notes / constraints |
|---|---|---|
| Regulatory filings | SEC EDGAR (8-K, 10-Q, 10-K, Form 4 insider trades, 13F) | Free, authoritative and timestamped. **Highest priority.** |
| Financial news APIs | Finnhub, Tiingo, Polygon.io, Benzinga, Marketaux, Alpha Vantage News, NewsAPI | Need at least one that has a **historical news archive** so backtesting works. |
| Outlet RSS feeds | Reuters, CNBC, MarketWatch, Yahoo Finance, Seeking Alpha, Barron's, WSJ/FT headlines | Headlines and summaries only. Respect paywalls and terms of service. |
| Bloomberg | Bloomberg Terminal / B-PIPE | Very expensive enterprise licensing. Treat as **optional / future**. Use RSS headlines where allowed. |
| Earnings call transcripts | Financial Modeling Prep, other vendors | Good for tone and guidance analysis. |
| Reddit | Official Reddit API (r/stocks, r/investing, r/wallstreetbets, r/SecurityAnalysis, ticker-specific subreddits) | OAuth required. Watch rate limits and terms. |
| X (Twitter) | Official X API | Paid tiers, and pricing changes often. Design an adapter but make it optional. |
| StockTwits | StockTwits API | Finance-native social feed with built-in bullish/bearish tags. |
| Facebook / Instagram | Meta Graph API | Public post search is **very restricted** (CrowdTangle was shut down). Low priority. Likely limited to specific public pages I list. |
| YouTube / podcasts (future) | YouTube Data API plus transcription | Optional later. |

**Requirements:**
- **Pluggable source adapters:** every source implements one common interface (`fetch()`, `normalize()`, rate limiting, retries), so new sources are easy to add.
- **Source registry editable in the UI:** add or remove outlets, subreddits, X accounts, specific journalists or authors, and RSS feeds without changing code.
- **Entity linking:** map content to tickers, handling `$TSLA`, "Tesla", "Elon's car company" and ambiguous tickers like `$F`, `$ALL` or `$IT`.
- **Deduplication:** detect syndicated or near-duplicate articles (embedding similarity) so one story isn't counted 40 times.
- **Analysis of each item:**
  - Sentiment score (−1 to +1) plus confidence
  - Relevance to the ticker (a main subject vs. a passing mention)
  - Event type classification (earnings beat/miss, guidance change, M&A, FDA decision, lawsuit, executive change, analyst upgrade/downgrade, product launch, macro, and so on)
  - Novelty (new information vs. a rehash)
- **Sentiment models:** a fast local model (e.g., FinBERT) for bulk scoring, plus the Claude API for nuanced extraction (event classification, sarcasm, multi-ticker articles, summaries). Use a cheaper/faster Claude model for volume and a stronger one for deep analysis. Cache results so nothing is re-processed.
- **Point-in-time storage:** store the *published* timestamp **and** the *ingested* timestamp for every item. This is critical for honest backtesting.
- **Spam, bot and manipulation detection:** flag coordinated posting, newly created accounts, pump-and-dump patterns and sudden mention spikes from low-credibility accounts.

### 2.2 Market Data & Technical Analysis Engine

**Data:**
- Daily OHLCV history (10+ years where available) and intraday bars (configurable, e.g., 1m/5m/1h)
- Corporate actions (splits, dividends), adjusted and unadjusted prices
- **Delisted securities**, to avoid survivorship bias in backtests
- Benchmarks and sector ETFs (SPY, QQQ, IWM, XLK, and so on)
- Candidate providers: Polygon.io, Tiingo, Alpha Vantage, EOD Historical Data, Alpaca market data. `yfinance` is acceptable for prototyping only (unofficial, may break, terms-of-service concerns).

**Indicators (each one configurable, with default parameters):**
- Trend: SMA/EMA (20/50/200), MACD, ADX, Ichimoku, Parabolic SAR
- Momentum: RSI, Stochastic, Williams %R, Rate of Change, CCI
- Volatility: Bollinger Bands, ATR, Keltner Channels, historical vs. implied volatility
- Volume: OBV, VWAP, Accumulation/Distribution, Chaikin Money Flow, relative volume
- Relative strength vs. benchmark and sector

**Pattern detection:**
- Candlestick patterns: engulfing, hammer, doji, morning/evening star, and others (TA-Lib)
- Chart patterns: head & shoulders (and inverse), double top/bottom, cup & handle, flags and pennants, ascending/descending/symmetrical triangles, wedges
- Events: golden cross / death cross, support/resistance breakouts and breakdowns, 52-week highs/lows, gap ups/downs, volume spikes, RSI divergence
- Each detected pattern has a **confidence score** and a **historical hit rate** for that ticker, sector and the market overall.

### 2.3 Fundamental Analysis Engine

- Financial statements (quarterly and annual), parsed from EDGAR XBRL or a vendor
- Metrics: revenue/EPS growth, margins, FCF, debt/equity, ROE/ROIC, P/E, forward P/E, PEG, EV/EBITDA, P/S
- **Earnings events:** actual vs. consensus (surprise %), guidance raised/lowered, post-earnings drift
- Analyst estimate revisions and rating changes
- Insider buying/selling (Form 4), institutional ownership changes (13F)
- Short interest and days to cover
- Valuation compared with own history and with sector peers
- Earnings calendar and other upcoming catalysts

### 2.4 Scoring Model (the configurable core)

**Hierarchical, fully editable weighting:**

```
Composite Score (0–100)
├── Technical       (weight, e.g. 35%)
│   ├── Trend           → SMA cross, MACD, ADX …       (each with its own weight)
│   ├── Momentum        → RSI, Stochastic …
│   ├── Volume          → OBV, relative volume …
│   └── Patterns        → per-pattern weights
├── Fundamental     (e.g. 30%)
│   ├── Valuation, Growth, Quality, Earnings surprise, Insider activity …
├── News Sentiment  (e.g. 20%)
│   ├── per source category → per outlet → per author/journalist
└── Social Sentiment (e.g. 15%)
    ├── per platform → per community/subreddit → per individual account
```

**Requirements:**
- Every signal is **normalized** to a common scale (e.g., −1 to +1, or a z-score against its own history) before weighting.
- **Weights at every level**, editable in the UI with sliders and numeric inputs. Includes per-source and per-author weights, plus "mute" and "boost" for any source.
- **Time decay:** a configurable half-life per signal type (a tweet fades in hours, an earnings surprise lasts weeks).
- **Credibility weighting:** each source or author gets an automatic **track-record score** (how often their sentiment preceded the predicted price move). I can choose to use it or override it with manual weights.
- **Thresholds and mapping:** score → *Strong Sell / Sell / Hold / Buy / Strong Buy*, with editable cutoffs, plus a separate **confidence** value (how much data, and how much the signals agree).
- **Rules and filters:** e.g., "never Buy if earnings are within 3 days", "require minimum liquidity", "ignore social signals for market caps under $X".
- **Model profiles:** save named configurations (e.g., "Swing – Momentum", "Long-term Value"). Version every change, compare two versions side by side, and roll back.
- **Explainability:** every score shows a breakdown ("+12 from earnings beat, +8 from RSI recovery, −6 from negative Reddit sentiment …"), with links to the underlying articles, posts and chart events.
- **Future:** an optional ML layer (e.g., gradient boosting) that learns weights from historical outcomes, shown *next to* the manual model rather than replacing it.

### 2.5 Dashboard / UI

- **Overview:** watchlist table with composite score, rating, confidence, score change (1d/1w), top driver and next catalyst. Sortable and filterable.
- **Stock detail page:**
  - Interactive price chart (candles, volume, chosen indicators) with **detected patterns and news/filing events marked on the timeline**
  - Score gauge with a contribution breakdown (waterfall chart)
  - Score history over time, overlaid on price
  - News and social feed for the ticker, with each item's sentiment, source weight and contribution
  - Fundamentals panel and peer comparison
  - AI-generated summary: "What's going on with this stock?"
- **Model editor:** a tree view of the weight hierarchy with sliders and **live preview** (scores update as I adjust weights).
- **Source manager:** add, edit, mute and weight sources and authors. Shows each one's track record and volume.
- **Screener:** find stocks across a universe (e.g., S&P 500, Russell 1000) by score, rating, signals or fundamentals.
- **Backtest lab** (see 2.6).
- Dark mode, responsive layout, usable on mobile.

### 2.6 Backtesting Engine

**Goal:** answer "If I had used this exact model configuration over period X, what would have happened?"

**Requirements:**
- **Point-in-time replay:** the model sees only data available *at that moment*: news by publish/ingest time, fundamentals by **filing date** (not fiscal period end), prices as of that bar. **Strict protection against look-ahead bias** is a top-priority correctness requirement, with automated tests.
- **Survivorship-bias-free** universes that include delisted stocks.
- **Event-driven simulation:** replay news, filings, earnings releases and price bars in chronological order and generate signals → orders → fills.
- **Configurable strategy rules:** entry/exit thresholds, position sizing (equal weight, volatility-scaled, Kelly fraction), max positions, stop-loss/take-profit, holding period, rebalance frequency, long-only vs. long/short.
- **Realistic costs:** commissions, slippage, bid/ask spread, and optional borrow costs for shorts.
- **Modes:**
  - Single stock ("how would the model have handled NVDA through the last 8 earnings reports?")
  - Portfolio or universe
  - **Event study:** average returns after a given signal or event type
  - **"Time machine":** open the dashboard as it would have looked on any past date
- **Metrics:** total return, CAGR, Sharpe, Sortino, max drawdown, Calmar, win rate, average win/loss, profit factor, turnover, exposure, alpha/beta vs. benchmark, hit rate per signal.
- **Attribution:** which components (technical, fundamental, news, social, individual sources) contributed most to returns and losses.
- **Optimization with overfitting safeguards:** parameter sweeps, walk-forward analysis, train/test (out-of-sample) splits, and warnings when results look curve-fitted.
- **Comparisons:** run several model versions over the same period and compare equity curves.
- Save backtest runs with their full configuration snapshot so they can be reproduced.

---

## 3. Additional Functionality (proposed)

**High value, consider for the MVP or soon after:**
1. **Alerts:** notify me (email, push, Telegram/Discord/Slack) when a score crosses a threshold, the rating changes, a pattern triggers, a major news event happens, or there's insider buying.
2. **Daily briefing:** an AI-written morning summary: biggest score changes, upcoming catalysts, notable news on my watchlist.
3. **Paper trading:** forward-test a model live with simulated money before trusting it.
4. **Portfolio tracking:** import holdings (CSV, or read-only broker connection such as Alpaca, IBKR or SnapTrade). Show the score of each holding and flag sell signals on stocks I own.
5. **Source/author leaderboard:** rank sources and authors by predictive accuracy over time, which helps decide who to trust.
6. **"Ask about this stock" chat:** a Claude-powered assistant with access to the tool's data (scores, news, fundamentals) for questions like "Why did AAPL's score drop this week?"

**Valuable later:**
7. **Options flow and unusual options activity** as an extra signal category.
8. **Macro regime detection** (rates, VIX, yield curve from FRED) that changes weights by market regime (e.g., momentum works better in bull markets).
9. **Sector and correlation heatmaps**, and sector rotation view.
10. **Risk tools:** position sizing suggestions, ATR-based stop levels, portfolio concentration and correlation warnings.
11. **Trade journal:** log my actual trades, the reasons for them, and the model's score at the time, so I can review my own decisions.
12. **Google Trends / web traffic / app-download data** as alternative-data signals.
13. **Optional automated execution** through a broker API (Alpaca), behind strict safety limits, a paper-first requirement, and a manual kill switch. **Not in early phases.**
14. **Data quality monitor:** show which feeds are stale or failing, and flag gaps in history.

---

## 4. Proposed Tech Stack

Claude Code should evaluate and confirm or challenge these choices in `ARCHITECTURE.md`.

| Layer | Recommendation | Why |
|---|---|---|
| Backend language | **Python 3.12+** | Best ecosystem for finance, data and ML |
| API server | **FastAPI** | Async, typed, auto-generated OpenAPI docs |
| Data processing | **pandas / Polars**, NumPy | Polars for speed on large price histories |
| Technical analysis | **TA-Lib** + **pandas-ta** (or custom) | Standard indicator and candlestick library |
| Backtesting | Custom event-driven engine, possibly using **vectorbt** for fast vectorized sweeps | Off-the-shelf engines don't handle news/fundamental replay well |
| Database | **PostgreSQL + TimescaleDB** | Relational data plus efficient time series in one database |
| Vector search | **pgvector** (in the same Postgres) | News deduplication and semantic search |
| Cache / queue | **Redis** | Caching, rate-limit tracking, job queue |
| Scheduling / pipelines | **Celery or ARQ** for jobs; consider **Prefect/Dagster** for ingestion pipelines | Recurring fetches, backfills, retries |
| NLP / AI | **FinBERT** (local), **Claude API** (Anthropic SDK) | Cheap bulk sentiment plus smart extraction and summaries |
| Frontend | **Next.js (React) + TypeScript**, **Tailwind + shadcn/ui** | Modern, fast, good component ecosystem |
| Charts | **TradingView Lightweight Charts** (price), **Recharts/ECharts** (analytics) | Professional financial charts |
| Auth | Simple single-user auth at first (e.g., Auth.js or an auth proxy) | Personal tool; can expand later |
| Packaging | **Docker + Docker Compose** | One command to run everything locally or on a server |
| Testing | pytest, Playwright (UI), dedicated look-ahead-bias tests | Correctness matters more than usual |
| Tooling | uv (Python deps), ruff, mypy, pre-commit, GitHub Actions CI | |

*Faster MVP alternative:* a **Streamlit** front end for Phase 1–2 to validate ideas quickly, moving to Next.js once the data model settles. Claude Code should recommend one.

---

## 5. Where It Should Live (Hosting)

**Recommended path:**
1. **Code:** a private GitHub repository.
2. **Development:** run locally with Docker Compose.
3. **Always-on deployment:** a single **VPS** (e.g., Hetzner, DigitalOcean or Linode; roughly $10–40/month for 4–8 GB RAM) running the same Docker Compose stack. Ingestion and alerts need something running 24/7.
4. **Private access:** keep it off the public internet using **Tailscale** (or Cloudflare Tunnel + Access), so only my devices can reach the dashboard.
5. **Backups:** nightly Postgres dumps to object storage (e.g., Backblaze B2 or S3).

**Alternatives:**
- **Home server / spare PC / NAS:** cheapest; works fine with Tailscale.
- **Managed cloud** (AWS/GCP/Azure, or Railway/Render/Fly.io plus managed Postgres such as Timescale Cloud, Neon or Supabase): less maintenance, higher cost. Better if it ever becomes multi-user.

Secrets (API keys) go in `.env` files that are **never committed**, or in a secrets manager in production.

---

## 6. Data Model (initial sketch for Claude Code to refine)

- `securities` (ticker, name, exchange, sector, industry, active/delisted dates)
- `price_bars` (hypertable: security, timeframe, ts, OHLCV, adjusted fields)
- `corporate_actions`, `fundamentals` (with `period_end` **and** `filed_at`), `earnings_events`, `insider_trades`
- `sources` (type, name, base weight, credibility score, enabled) → `authors` (source, handle/name, weight, credibility)
- `content_items` (source, author, url, title, body/summary, published_at, ingested_at, embedding, dedup_group)
- `content_ticker_links` (item, security, relevance, sentiment, confidence, event_type)
- `signals` (security, ts, signal_type, raw_value, normalized_value, metadata)
- `model_configs` (versioned JSON weight tree, rules, thresholds)
- `scores` (security, ts, model_config_version, composite, rating, confidence, component breakdown JSON)
- `backtest_runs` (config snapshot, period, universe, metrics, equity curve, trades)
- `alerts`, `watchlists`, `portfolios`, `journal_entries`

---

## 7. Phased Roadmap

| Phase | Scope | Outcome |
|---|---|---|
| **0. Foundations** | Repo, Docker Compose, Postgres/Timescale, CI, CLAUDE.md, config and secrets | Running skeleton |
| **1. Prices + Technicals** | Price ingestion for a watchlist, indicators, pattern detection, basic dashboard with charts | See TA signals on real stocks |
| **2. Fundamentals + Filings** | EDGAR filings, financials, earnings events, insider trades | Fundamental panel and signals |
| **3. News Ingestion + Sentiment** | 2–3 news APIs + RSS, entity linking, dedup, FinBERT + Claude analysis | News feed with sentiment per ticker |
| **4. Scoring Model + Model Editor** | Normalization, weight tree, decay, profiles, versioning, explainability | Composite rating with adjustable weights |
| **5. Backtesting** | Point-in-time replay, metrics, attribution, comparisons, time machine | Validate models historically |
| **6. Social + Credibility** | Reddit, StockTwits, X (optional); bot detection; author track records | Social signals and leaderboard |
| **7. Alerts, Paper Trading, Portfolio** | Notifications, daily briefing, paper trading, holdings import | Daily-use tool |
| **8. Advanced** | Options flow, macro regimes, ML weight learning, chat assistant, optional execution | Power features |

Each phase should end with working, tested, demo-able software.

---

## 8. Non-Functional Requirements

- **Correctness above all:** no look-ahead bias, correct split/dividend adjustment, timezone-aware timestamps (store UTC, show market time).
- **Reproducibility:** any score or backtest can be regenerated from stored data plus the config version.
- **Resilience:** source failures are isolated. Retries with backoff, and rate limits are respected.
- **Cost control:** cache API and LLM responses, batch requests, use the cheapest model that works, show a monthly API-cost tracker in the UI.
- **Performance:** dashboard loads in under 2 seconds for a 100-stock watchlist; a 5-year daily backtest of 100 stocks finishes in minutes.
- **Observability:** structured logs, a job status page, a data freshness view.
- **Security:** single-user auth, secrets out of git, private network access.

---

## 9. Compliance & Ethics

- **Personal research tool only, not investment advice.** Show a disclaimer in the UI.
- Respect each data source's **terms of service** and robots.txt. Prefer official APIs over scraping. Don't bypass paywalls.
- Don't redistribute licensed data.
- Store only public social content, and only what's needed.

---

## 10. Instructions for Claude Code

1. Ask me the open questions in Section 12 **before** designing anything.
2. Write `docs/ARCHITECTURE.md` (components, data flow diagram, tech choices with reasons, data vendor recommendations with **current** pricing and limits, ideally checked on the web) and `docs/PLAN.md` (phases broken into small tasks).
3. Create a `CLAUDE.md` with project conventions, commands and architecture notes.
4. Build in small, reviewable increments. Write tests alongside code, including specific **look-ahead-bias tests** for the backtester.
5. Use a provider-abstraction layer for every external data source so vendors can be swapped.
6. Seed with a small default watchlist (e.g., 10–20 large caps) so everything is demo-able early.
7. Flag any requirement in this document that is impractical, expensive, or legally risky, and propose an alternative.
8. Suggest anything I've missed.

---

## 11. Success Criteria for the First Usable Version (end of Phase 4)

- I can add a stock to my watchlist and within minutes see its price chart, technical signals, fundamentals, recent news with sentiment, and a composite rating with an explanation.
- I can change a weight (e.g., set RSI to 0, or boost a specific journalist) and see scores update.
- I can save the model as a named profile.

---

## 12. Open Questions (Claude Code: ask me these first)

1. ~~**Trading horizon**~~ **Answered:** swing (days to weeks) and long-term (~18 months). See Section 1a.
2. ~~**Universe**~~ **Answered:** watchlist + S&P 500, US stocks. See Section 1a.
3. ~~**Monthly budget for data and APIs**~~ **Answered:** free tiers only for now. See Section 1a.
4. ~~**Users**~~ **Answered:** just me for now, possibly 2 family members later. See Section 1a.
5. ~~**Brokerage**~~ **Answered:** TD Direct Investing + Wealthsimple today; IBKR Canada for eventual auto-trading. See Section 1a.
6. ~~**Hosting preference**~~ **Answered:** Oracle Cloud Always Free. See Section 1a.
7. ~~**Notifications**~~ **Answered:** Discord (push later). See Section 1a.
8. ~~**Sources**~~ **Answered:** none yet; propose defaults, all editable. See Section 1a.
9. ~~**Front end**~~ **Answered:** Streamlit MVP first. See Section 1a.
