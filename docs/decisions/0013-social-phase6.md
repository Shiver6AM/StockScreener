# 0013: Social sentiment and credibility (Phase 6)

**Status:** accepted (2026-12-05)

## Why
SPEC §2.1 asks for Reddit sentiment, spam/bot/pump detection, credibility per community and
account, and social as a separate part of the model. The owner approved Phase 6 on 2026-12-05.

## Sources
- **Reddit** through `providers/social/reddit.py` (`SocialProvider` protocol), two modes:
  - `api`: the official Data API, app-only OAuth with the owner's own keys
    (`REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`). It's free for personal, non-commercial use,
    but Reddit must approve the app first (Responsible Builder Policy). 1 s between calls
    (limit: 100 a minute). New accounts are looked up once (`/user/<name>/about`, at most
    `SOCIAL_AUTHOR_LOOKUPS` per run) for account age and karma.
  - `rss`: the public feed Reddit publishes for every subreddit (`/r/<sub>/new/.rss`). No keys,
    but no votes, comment counts, account age or karma, so those spam checks are skipped.
    6 s between feeds.
  - `REDDIT_MODE=auto` (default) picks `api` when keys are set, else `rss`; `off` stops it.
  Both send a descriptive User-Agent and each community is cached for 10 minutes.
- **StockTwits**: new API sign-ups are closed and the third-party wrappers scrape it, which
  rule 4 forbids. Not added. X, Facebook and Instagram stay deferred (no free access).
- Default communities (seeded on a fresh install, editable by admins): r/stocks, r/investing,
  r/wallstreetbets, r/SecurityAnalysis, r/CanadianInvestor.

## Storage (migration 0012)
`social_sources` (communities), `social_authors`, `social_posts`, `social_post_links`,
`social_credibility` (weekly snapshots). Only posts that mention a tracked stock are kept, with
the title and the first 1,500 characters of text. `available_at` = posting time (never after
we first saw it). Pinned posts (daily threads) are skipped.

## Linking
`social/linking.py` adds to the news linker: cashtags (`$TSLA`) and bare tickers in capitals
of 3+ letters that aren't common words or acronyms (`ALL`, `IT`, `CEO`, `YOLO`...). So
ambiguous tickers (F, ALL, IT) need a cashtag or the company name. In Canadian communities a
ticker listed on both markets is read as the TSX listing. Posts naming more than 3 stocks
count less for each.

## Spam, bots and pumps
Per post (`social/spam.py`), stored as flags and a 0..1 score: new account (<30 days), low
karma (<100), pump wording, a title in capitals, 5+ tickers, a near-copy (SimHash) of another
account's post within 48 h. A score of 0.7 or more is ignored; lower scores count
`1 - score`. Per stock and day, `social.pump_risk` (0 to −1) fires on a bullish burst (≥3x
normal, ≥5 posts) that is mostly flagged posts or low-credibility accounts.

## Credibility (weekly, Sundays 12:15, `data social-credibility`)
A clear post (|tone| ≥ 0.2, relevance ≥ 0.5, not spam) is a call. Outcome = the stock's
return over the 5 sessions after the first close following the post, minus the market's
(SPY / XIU). Score = (right + 5) / (calls + 10), weight = 1 + 3 × (score − 0.5), clipped to
0.25..2. Snapshots are kept; signals weight each post by the snapshot **known when it was
posted** (weight 1 before any), so past signals never use later track records. Admins can
mute an account or override its weight (an override applies to all its posts: it's a
human setting, like news source weights). A community's weight = admin weight × its
credibility weight.

## Signals and the model
`social.sentiment_3d`, `social.sentiment_7d`, `social.buzz`, `social.pump_risk`, stored in
`signals` by the hourly `social_ingest` job (`available_at` = session close) for stocks with
posts in the last 10 days. They are ordinary stored continuous signals, so `score()`, the
fast scorer and the backtests need no special code. New category **social** with groups
`social_sentiment`, `social_attention`, `social_warnings` (`added_in` 3,
`SCHEMA_VERSION` 3). A model saved earlier gets the category at weight 0 (its groups at 1
inside, ready if the owner switches it on), so it scores as before. Defaults: Swing 0.10,
Long-term 0.03 (SPEC: low for the long term). `Freshness.social_days` = 5.

Like news, social has no history before the app collected it, so the optimizer's
`for_history`, the weight candidates and the research suggestion leave it unchanged
(`NO_HISTORY_CATEGORIES`), and backtests warn that its weight is shared out.

## Market-cap rule
SPEC asks to ignore social for small companies. It's a server setting,
`SOCIAL_MIN_MARKET_CAP_USD` (default $300M): no social signals are stored for smaller stocks
(market cap = latest shares × close, CAD converted with Bank of Canada's rate; unknown size is
kept). A per-model rule would need `score()` and the fast scorer to know market cap point in
time; it can move there later if wanted.

## Tests
`tests/unit/test_social.py` (parsing fixtures in Reddit's formats, linking, spam, credibility,
signals), `tests/lookahead/test_social_pit.py` (posts after the close, unfinished outcomes,
entry at the next close, credibility known at the time), `tests/integration/test_social_flow.py`
(ingest with a fake provider, credibility from prices, signals, API).
