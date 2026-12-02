# 0004: News ingestion and sentiment (Phase 3)

**Status:** accepted (Phase 3)

## Sources
- **RSS/Atom feeds** (free, no keys): a seeded default set of 10 US and Canadian feeds (MarketWatch, CNBC, Seeking Alpha, Nasdaq, Globe and Mail, Financial Post, CBC, PR Newswire). Admins add, disable or re-weight feeds on the News sources page; adding a feed first checks that it parses. A feed that fails 20 times in a row is paused automatically and shows its last error.
- **Yahoo Finance per-stock news** (yfinance) for every stock on any watchlist (up to `NEWS_YAHOO_MAX_TICKERS`).
- **Not used:** Finnhub and Marketaux (keys needed), and paywalled outlets (Bloomberg/WSJ full text).
- Fetched every 30 minutes, 06:05–22:35 Toronto time.

## Processing
- **Point in time:** `available_at` = published time, but never later than when we first saw the item. A story published after a session's close counts for the next session.
- **Ticker linking:** provider tags, `(NYSE: X)`/`(TSX: X)` tags, `$CASHTAGS`, and distinctive company names. Single-word names that are everyday words (Apple, Target, Visa…) never match by name alone. Stories naming more than 3 companies are down-weighted for each.
- **Duplicates:** SimHash of the headline or ≥80% word containment (after removing exchange tags and filler) within 3 days. Duplicates are stored but hidden and counted once.
- **Event tags:** transparent keyword rules (earnings beat/miss, guidance, upgrades/downgrades, price targets, buybacks, dividends, M&A, regulatory, lawsuits, executive changes, layoffs, offerings, bankruptcy, recalls). Contradictory pairs in one headline (roundups) are dropped.
- **Sentiment:** FinBERT (ProsusAI/finbert, CPU) installed in the Docker image and downloaded on first use into the `hfcache` volume. If it can't load, a finance lexicon is used and the job reports a warning.

## Signals
- `news.sentiment_3d` / `news.sentiment_14d`: weighted mean sentiment. Weight = link relevance × source weight × author weight × max(confidence, 0.2). Muted authors and disabled sources are excluded.
- `news.buzz`: 3-day story count vs the prior month's pace. It amplifies the direction of current sentiment (0 when neutral).
- `event.news_<type>`: directional events from stories with relevance ≥ 0.5, score ±0.6 × relevance.

## Deferred
- **Embeddings/pgvector semantic search:** not needed for duplicate detection. Can be added for "similar stories" later.
- **Claude API (LLMClient):** summaries and nuanced event extraction remain optional, off by default, with a spend cap. Planned as a follow-up.
- **Historical news backfill:** free feeds only carry recent items, so the archive starts on the first run.
