# Plan: optimizing the model systematically

*Drafted 2026-12-02, revised the same day after a second research pass (§11 lists what
changed). A plan for discussion; nothing here is built yet. Building the tooling in §8 needs
owner approval, like any phase.*

Personal research tool, not investment advice.

## 1. What "best" should mean

"Highest potential return" is the goal, but on its own it's the easiest number to fool yourself
with: the best of 200 backtests is mostly the luckiest one. So the target here is:

> **The highest return *after costs*, on data the tuning never saw, with drops you could sit
> through, and a result that survives being poked.**

In practice we track four numbers, in this order:

1. **Out-of-sample excess return** (CAGR minus the benchmark's), after costs.
2. **Out-of-sample Sharpe ratio** (return per unit of bumpiness) vs the benchmark's.
3. **Information coefficient (IC)** of the composite: do higher scores lead to higher returns?
   This is the cleanest test of the *model*, separate from the trading rules.
4. **Robustness**: the result holds in other years, in Canada as well as the US, with costs
   doubled and with every setting nudged ±20%.

**Realistic expectations:**
- Published stock-picking signals earn on average **26% less out of sample and 58% less after
  publication** than in the original papers ([McLean & Pontiff, 2016][mp]).
- When 452 published anomalies were re-tested carefully, **65% weren't significant** at the
  usual bar, and 82% failed a bar that allows for how many were tried ([Hou, Xue & Zhang,
  2020][hxz]).
- Grinold's "fundamental law" says skill ≈ IC × √(number of independent bets). An IC of
  **0.03–0.05 is already good**. Professional quant funds live there. A model that looks like
  0.15 in a backtest is almost certainly overfit.

A realistic win is a model that beats the index by a few points a year after costs, or matches
it with smaller drops. A backtest promising 30% a year should be treated as a bug report.

## 2. What other models do (and what holds up)

### Academic factors with the strongest evidence

| Factor | What it is | Evidence | In our model today |
|---|---|---|---|
| **Medium-term momentum** | Return over the past 12 months, skipping the last month ("12-1") | One of the most replicated effects, across markets and decades (Jegadeesh & Titman 1993; Asness, Moskowitz & Pedersen 2013). Canadian studies find it too, weaker after costs ([Canadian evidence][ca]) | ❌ Only 20-day and 63-day. No 12-1 |
| **Short-term reversal** | Last month's losers bounce, winners give back | Real, but concentrated in illiquid stocks. In the most liquid large caps it can flip to short-term momentum, and costs eat much of it ([Medhat & Schmeling 2021 summary][strev]) | ⚠️ The opposite is built in: RSI, Stochastic and Bollinger score "overbought" as *bullish* |
| **Value** | Cheap vs earnings, sales, cash flow, book | Long record, weak 2010–2020, works best combined with quality and momentum | ⚠️ Only cheap vs the stock's *own* history, not vs other stocks or its sector |
| **Profitability / quality** | Gross profits ÷ assets; stable, high-return businesses | Gross profitability predicts returns about as well as value, and makes value work better ([Novy-Marx 2013][nm]). Quality-minus-junk (Asness, Frazzini & Pedersen) | ⚠️ Net margin and ROE only, on fixed scales |
| **Earnings surprise drift (PEAD)** | Prices keep drifting after a beat or miss | Decades of evidence (Bernard & Thomas 1989). One of the factors that matters in Canada ([CFA Toronto study][ca]) | ✅ Earnings-surprise events |
| **Analyst estimate revisions** | Analysts raising earnings forecasts | The core of the Zacks Rank and of Seeking Alpha's "EPS Revisions" grade | ❌ Not collected |
| **Insider buying** | Insiders buying on the open market | Routine trades say nothing; **"opportunistic" insider buys earned ~0.8% a month** ([Cohen, Malloy & Pomorski 2012][cmp]) | ✅ Net buying and cluster buys, but routine and opportunistic aren't separated |
| **Low volatility** | Calmer stocks do as well as or better than jumpy ones | Popular, but contested: largely explained by value and profitability ([Novy-Marx critique][nm2]) | ❌ (low priority) |
| **News sentiment** | Tone of news coverage | Moves prices short-term, then **partly reverses** (Tetlock 2007). FinBERT studies are mixed on a lasting edge ([Tetlock][tet], [FinBERT study][fb]) | ✅ With a short half-life, which fits |

### Commercial ratings

- **Zacks Rank:** built entirely on earnings-estimate revisions (agreement, magnitude, upside,
  surprise), sorted into five ranks ([Zacks][zacks]). Their own record looks great; independent
  reviewers think the edge is mostly priced in now.
- **Seeking Alpha Quant:** five factor grades (value, growth, profitability, momentum, EPS
  revisions), each **compared with sector peers**. A stock very bad on any one factor can't rate
  above Neutral ([SA methodology][sa]).
- **IBD CAN SLIM, Piotroski F-score, Validea "guru" screens:** checklists combining earnings
  growth, momentum, quality and financial health.

### What we take from them

1. **Rank stocks against each other, ideally within their sector**, not on fixed scales. A P/E
   of 25 is cheap for software and expensive for a bank.
2. **A handful of well-documented factors beats dozens of indicators.** Most chart indicators
   (RSI, MACD, candlesticks) measure versions of the same thing: recent price movement.
3. **Horizon decides the sign.** Over 1–4 weeks, recent strength tends to reverse (except in
   the most liquid stocks). Over 3–12 months, it tends to continue. Our model currently uses
   one sign for both. The demo-data event study, where Strong Sell beat Strong Buy over the
   next 1–60 days, fits that.
4. **A veto rule ("one terrible factor caps the rating") is common** and worth testing.

## 3. The knobs we can tune

| Tier | What | Count | Risk |
|---|---|---|---|
| **A. Structure** | Which signals exist and how each is scaled (fixed scale vs rank vs sector rank), and the sign per horizon | ~25 signals | Biggest gains, and it's where research beats tuning |
| **B. Weights** | 3 categories, 17 groups, ~25 signal weights, ~6 half-lives | ~50 | **Biggest overfitting risk**: too many to fit from ~10 years |
| **C. Ratings** | 4 thresholds, min confidence, liquidity floor, earnings blackout | ~7 | Moderate |
| **D. Trading rules** | Positions held, rebalance frequency, stop, trailing stop, target, max hold, cooldown | ~8 | Low per knob, but they interact |

The core constraint: with roughly 10 years of data and a few hundred stocks, we can reliably
estimate **perhaps 10–15 independent choices**, not 90. So the plan is a **funnel**: decide
structure from evidence, cut weak signals, then fit only a few weights, then a small grid of
trading rules.

## 4. Data to collect

### 4a. A research dataset (built from what we already have)

One table, one row per **stock × trading day**, built with the same causal history rebuild the
backtester uses, so it inherits the look-ahead guarantees:

- **Every signal's score** (−1..+1) and its **raw value**, so it can be re-scaled or ranked
  differently without recomputing.
- **Every group's score** and the composite for the model being studied.
- **Forward returns**, bought at the next open: 1, 5, 10, 21, 63, 126 and 252 sessions. Each
  as raw, minus the benchmark, and minus the sector average.
- **Context**: market (US/TSX), sector, market cap, average daily traded value, 63-day
  volatility, index membership on that day, and a market-regime tag (index above/below its
  200-day average; volatility high/low).

Size: about 560 stocks × 2,500 days ≈ 1.4M rows. Stored as a Parquet file of a few hundred
MB. It fits the Oracle server.

### 4b. More history (cheap, big win)

- **Raise `PRICE_HISTORY_YEARS` from 10 to 20.** Yahoo serves it free, and it roughly doubles
  the sample. Crucially, it adds 2007–2009 (a crash) and 2008–2015 (momentum crash, low rates).
  It's one setting plus a one-time re-download.
- SEC financial data already goes back to about 2009, so fundamentals cover most of that span.
- **But more years means more survivorship bias, and it has to be fixed first** (corrected in
  the second pass). Today the app only knows the S&P 500's *current* members (with their join
  dates). Companies that left the index before the app started tracking aren't in the database
  at all, and Yahoo mostly drops prices for delisted tickers. In 2007, only around half of that
  year's S&P 500 is still in it today, and the missing half includes the failures (Lehman,
  Washington Mutual, …). Going back further makes this worse, not better. Before using early
  years:
  - load the index's **removed members** with their dates (Wikipedia's change table, filling
    gaps from other free lists);
  - find **prices for delisted stocks** from a free source that keeps them (to be tested:
    Tiingo's ticker list has end dates; EODHD and FMP advertise delisted data on free tiers);
  - report **coverage per year** (share of that year's real members we have prices for) and
    only use years with roughly 95% coverage or better. The rest get a warning, not trust.
- **As built (R7, 2026-12-05, ADR 0011):** membership from the fja05680/sp500 snapshots (MIT,
  1996 onward) rolled forward with Wikipedia's "Historical components of the S&P 500" change
  table (the main list's table moved there in August 2026); ticker changes merged onto one
  company; former members' prices from Yahoo, then Tiingo's free tier (delisted tickers) at
  up to 400 symbols a month; coverage per year in backtests, research and optimizer reports.
  `stockscreener data history` runs it now; it also runs every Sunday, and the price backfill
  nightly until done.

### 4c. Data that only exists going forward: **start collecting now**

Some useful inputs have no free history. Every day we don't snapshot them is a day of
research data lost:

- **Analyst estimates and recommendation trends.** Yahoo only shows today's values, but those
  include the consensus EPS **7, 30, 60 and 90 days ago** and counts of upward/downward
  revisions in the last 7 and 30 days (yfinance `eps_trend`, `eps_revisions`). So a 90-day
  revision signal works **from the first snapshot** for live ratings. *Backtesting* it still
  needs our own daily snapshot history, so the sooner collection starts the better.
- **Daily score snapshots for every model version** (partly done: the `scores` table). This
  becomes the paper-trading record, with no backtest assumptions at all.
- **News**: already collected from late Nov 2026. The news weight can only be judged on
  forward data. Plan a first look at 6 months and a real verdict at 12.
- **Short interest** (FINRA publishes it twice a month, free): a candidate signal, but a modest
  one for us. *Days to cover* (short interest ÷ daily volume) predicts better than short
  interest alone, though the edge weakens a lot once microcaps are excluded ([Hong et al.][dtc]).
  Canadian short positions: check whether CIRO's reports are usable.

**Collected since R1 (2026-12-03), every weekday evening** (`analyst_snapshots` job, tables
`analyst_snapshots` and `estimate_snapshots`): per stock, the current-month recommendation
counts, mean recommendation, price targets, and Yahoo's short-interest fields (shares short,
prior month, settlement date, days to cover, % of float); per forecast period (0q, +1q, 0y,
+1y), the EPS and revenue consensus with analyst counts, the EPS consensus 7/30/60/90 days ago
and the up/down revision counts. Rows are keyed by the market-local date; `fetched_at` is the
point-in-time stamp. Yahoo's short interest is US-only in practice, so TSX short data still
needs another source. FINRA's own files are not used yet: Yahoo already republishes the same
twice-monthly figures.

## 5. How to analyse it: the funnel

### Step 0. Split the time first, before looking at anything

With 20 years of prices (after §4b):

| Period | Use | Rule |
|---|---|---|
| 2007–2019 | **Design and tuning** | Look as often as you like |
| 2020–2023 | **Validation** | Look a few times, to choose between finalists |
| 2024–now | **Final holdout** | Look **once**, at the very end |
| TSX, all years | **Second-market check** | Tune on US, confirm on Canada |

Between any two periods, leave a gap as long as the longest forward return used (purging and
embargo; López de Prado, *Advances in Financial Machine Learning*). Otherwise returns overlap
the split.

With only 10 years (no §4b), use 2017–2021 / 2022–2023 / 2024–now. The test is weaker but
still sound.

### Step 1. Signal scorecard (one signal at a time)

For each signal, each horizon (5, 21, 63, 126 days) and each market:

- **IC series** (rank correlation with forward returns, every 5 days): mean, **t-stat**, and
  share of positive days. **The t-stat must allow for overlap** (second pass): a 21-day return
  measured every 5 days shares most of its days with the next one, so plain t-stats come out
  roughly 2× too high (about 3.5× for 63-day returns). Use Newey–West standard errors, or
  measure only every *h* days. ⚠️ The current "What worked" tab has exactly this problem; see
  §11.
- **Quintile returns**: does the top fifth beat the bottom fifth, and is the order monotonic
  (1 < 2 < 3 < 4 < 5)?
- **Sector-neutral IC**: is it just picking a sector?
- **By regime and by year**: does it only work in bull markets, or only before 2015?
- **Decay curve**: IC at each horizon. This tells you which model (swing or long-term) it
  belongs to.
- **Turnover**: how much the signal changes day to day. Fast signals cost more to trade.

**Keep** a signal if its (overlap-corrected) t-stat is **above 3**, the bar recommended once you allow for many
tries ([Harvey, Liu & Zhu 2016][hlz]). Or **above 2** if it's also a well-documented factor
from §2. It must also have the same sign in the US and Canada. **Flip** it if it's reliably
negative at a horizon (expected for RSI/Stochastic/Bollinger at swing horizons). **Drop** the
rest. Fewer, cleaner signals are the goal.

### Step 2. Scaling

Compare, for surviving signals: today's fixed scales vs **cross-sectional percentile rank**
vs **rank within sector** vs **residual** (the stock's own move after removing the market and
its sector, which roughly doubled momentum's risk-adjusted return in [Blitz, Huij & Martens
2011][resmom]). Keep whichever has the better IC on the tuning period. Expect sector
ranks to win for valuation and quality.

### Step 3. Weights: simple first, and only as fancy as the evidence allows

In order, each must beat the previous one on validation to be used:

1. **Equal weights** of the surviving signals: the baseline. Hard to beat ([DeMiguel, Garlappi &
   Uppal 2009][dgu]: none of 14 optimizers beat 1/N reliably out of sample).
2. **IC-weighted**: weight ∝ mean IC ÷ its volatility (the "ICIR"), **shrunk halfway toward
   equal**.
3. **Constrained regression** on ranked signals (ridge, no negative weights), refit every year
   on an expanding window (walk-forward), never on future data.

No unconstrained optimizer over all 50 weights. (R10 in §12 proposes a broad search that
*explores* many more combinations, but still *chooses* with the guard-rails of step 5.)

### Step 4. Ratings and trading rules

Only after the score is fixed. A small grid, not a search:

- Positions: 10 / 20 / 30. Rebalance: daily / weekly / monthly.
- Stop: none / 10% / 20%. Max hold: 20 / 63 / 126 / 252 sessions.
- Ratings by **percentile** (e.g. top 10% = Strong Buy) vs fixed thresholds.
- The veto rule from §2.
- **Buy/hold buffer**: buy only the top 5%, but keep holding until a stock drops out of the top
  20–30%. This was the most effective cost cutter in [Novy-Marx & Velikov 2016][nv]. Our
  separate buy and sell ratings already do a version of it, so make the gap explicit and tune it.
- **Position size**: equal vs inverse-volatility weights, and a **sector cap** (e.g. at most 3
  of 10 positions in one sector; momentum picks tend to bunch in one industry, [Moskowitz &
  Grinblatt 1999][mg]).
- **Market-risk switch**: hold fewer positions (more cash) when market volatility is high or
  the index is below its 200-day average. Momentum's worst crashes came in sharp rebounds after
  bear markets, and scaling momentum by its volatility roughly doubled its Sharpe ratio
  ([Daniel & Moskowitz 2016][dm]; [Barroso & Santa-Clara 2015][bsc]). This one needs care: it's
  easy to overfit to the two or three crashes in the data.

That's about 300 combinations, run on the tuning period with realistic costs. Choose from a
**plateau**: a region where neighbouring settings all do well. Never pick a lone peak. A
heat-map of results makes plateaus visible.

### Step 5. Overfitting checks (before believing anything)

- **Count every trial.** The tooling keeps a ledger, so the number of tries is known, not
  remembered.
- **Deflated Sharpe ratio**: corrects the best Sharpe for how many were tried and for fat tails
  ([Bailey & López de Prado][dsr]).
- **Probability of backtest overfitting (PBO)** via combinatorially symmetric cross-validation
  ([Bailey et al.][pbo]): how often the best in-sample choice is below median out of sample.
- **Stress**: costs ×2. Every weight ±20%. Each year dropped in turn. Bootstrap confidence
  intervals on CAGR and Sharpe.
- **Random-portfolio test** (second pass): run the same trading rules 1,000 times with random
  picks from the same universe. Then see where the model ranks. A model that doesn't beat ~95%
  of random portfolios has no edge, whatever the benchmark says. This also takes care of the
  benchmark mismatch in §11.
- **Know what a backtest can and can't tell apart.** For a strategy whose Sharpe ratio is 0.3
  better than the benchmark's, the t-stat is about 0.3 × √years, so it takes about **44 years
  of data** to reach t = 2. Equity-curve comparisons over 5–10 years can't separate small
  edges from luck. Cross-sectional IC tests use hundreds of stocks every day and have far
  more power. **So decisions come mainly from the IC work (steps 1–3); equity curves are
  checked for costs, drops and sanity.**

### Step 6. Final holdout, then paper trading

Run the chosen model **once** on 2024–now and on the TSX. Then run it forward in paper trading
(Phase 7) for **3–6 months** before trusting it with money.

## 6. Acceptance criteria

A new model version replaces the current default only if **all** hold:

| Check | Bar |
|---|---|
| Validation excess return after costs | > 0 vs **both** the cap-weighted and the equal-weighted benchmark, in US and TSX |
| Validation Sharpe | ≥ benchmark Sharpe |
| Random-portfolio test | Beats ≥ 95% of random portfolios |
| Composite IC (validation) | > 0.02, t-stat > 2 |
| Deflated Sharpe | probability ≥ 0.95 that the true Sharpe > 0 |
| PBO | < 0.2 |
| Costs doubled | Still ≥ benchmark Sharpe |
| Final holdout | At least half the validation excess return, same sign |

If nothing passes, that's a result too: keep the simpler model and treat ratings as a
research aid rather than a trading signal.

## 7. Two models, two studies

- **Swing (days–weeks):** the hardest case. Costs matter most, and short-term reversal fights
  short-term momentum. Expect earnings drift, news, insider buys and a *reversal-aware* use of
  RSI/Bollinger to matter. Trading rules matter a lot. Judge on 5–21-day ICs.
- **Long-term (~18 months):** the best-supported ground. 12-1 momentum, sector-relative value,
  gross profitability, quality, and estimate revisions once collected. Few trades, so costs
  matter less. Judge on 63–252-day ICs. Expect the bigger, steadier gains here.

## 8. Tooling to build (needs approval)

| # | Piece | What it gives you | Size |
|---|---|---|---|
| R1 | ✅ *Built 2026-12-03.* **Snapshot collection now**: daily analyst estimates/recommendations, short interest; `PRICE_HISTORY_YEARS=20` (plus Bank of Canada's legacy noon rate for USD/CAD back to May 2007) | Data that can't be recovered later | Small |
| R2 | ✅ *Built 2026-12-03 (research kit).* **Research dataset job** (§4a) + CLI export to Parquet | Everything below runs on it | Medium |
| R3 | *Approved and built 2026-12-05 (ADR 0012); estimate revisions wait for snapshot history.* **New signals** from §2: 12-1 momentum, 1-month reversal, sector-relative valuation, gross profitability, opportunistic-insider filter, (later) estimate revisions | Fills the biggest gaps vs the research | Medium |
| R4 | ✅ *Built 2026-12-03 (research kit).* **Signal scorecard** page (§5 step 1), with scaling comparison (step 2) | See which signals earn their place | Medium |
| R5 | ✅ *Built 2026-12-03.* **Optimizer** (steps 3–5): weight methods, rule grid with heat-maps, trial ledger, deflated Sharpe, PBO. Writes the result as a **new model version** (never overwriting) | The systematic loop, with the guard-rails built in | Large |
| R6 | **Holdout lock**: the app refuses to show holdout-period results until you deliberately unlock them once, and records that you did | Protects you from peeking | Small |
| R0 | ✅ *Built 2026-12-02.* **Fixes to the shipped Backtest Lab** (§11): overlap-corrected t-stats in "What worked", an equal-weighted benchmark next to SPY/XIU | Today's numbers read correctly | Small |
| R7 | *Approved and built 2026-12-05 (ADR 0011).* **Survivorship fix** (§4b): removed index members, delisted prices, coverage per year | Required before trusting pre-2016 years | Medium |
| R8 | ✅ *Built 2026-12-03 (research kit).* **Machine-learning model in the research kit** (§10): gradient boosting on the research dataset, refit year by year, compared with the simple models | Shows how much a nonlinear model adds and which signal combinations matter | Medium |
| R10 | *Approved 2026-12-04. R10a and R10b built 2026-12-04.* **Deep search** (§12): one-knob-at-a-time sensitivity and a broad search over technical group/signal weights, the technical/fundamental split and half-lives (R10a), then indicator settings moved into the model and swept (R10b), all judged by the same design-years-only checks | Shows how each knob changes results and finds the best balance inside technical, without fooling ourselves | Large |
| R9 | *Optional, needs LLM opt-in*: score headlines with Claude alongside FinBERT, on forward data only, within the spend cap | Tests whether a stronger language model reads news better | Small |

Every piece extends the look-ahead test suite, as for the backtester.

**Suggested order:** R0 and R1 (both done) first (R1 because every week of delay is lost data).
Then the **research kit** (§10: R2 + R4 + R8 together, done). Then R5 (done 2026-12-03), then R3 → R7
(before relying on early years) → R6. R9 only if the earlier steps show there's something to find. R1 + R2 + R4 give useful answers on their own. Your manual tuning in the
Backtest Lab can continue meanwhile.

## 9. Who does what

- **You:** approve the pieces. Run baselines in the Backtest Lab now (each default model, S&P
  500 and TSX 60, full history, default costs) and send screenshots. Set
  `PRICE_HISTORY_YEARS=20` in the server's `.env` (done in R1's defaults).
- **Me:** build the approved pieces. Read scorecards and optimizer output with you. Propose
  the structural changes (signals to add, drop or flip) with the evidence behind each.

## 10. The research kit: heavy analysis on your server, short reports for Claude

*Added at the owner's request: run the analysis on the Oracle server, with no tokens or API
spend, and bring back only a compact summary for interpretation.*

**What it is:** one background job, started from a **Research** page or the command line
(`stockscreener research run --user-id 1 --profile-id 1 --universe sp500`). It runs on the server's 4 cores
like a backtest, and the Claude API stays off.

**What it does, in order:**
1. **Builds the research dataset** (§4a, R2), the same causal history the backtester uses.
2. **Signal scorecard** (§5 steps 1–2, R4): IC per signal, horizon and market, with
   overlap-corrected t-stats, quintiles, sector-neutral IC, by year and regime, and fixed scale
   vs rank vs sector rank vs residual.
3. **Models, compared fairly** (§5 step 3 plus R8), each refit every year on past data only
   (walk-forward):
   - your current model as it is
   - equal weights of the signals that pass
   - IC-weighted (shrunk toward equal)
   - ridge regression
   - **gradient-boosted trees** (scikit-learn, which runs on ARM64; no new service)
4. **Explains the machine-learning model:** which signals it leaned on (permutation
   importance), which combinations mattered (e.g. "momentum only helps when quality is
   positive"), and how much it beats the simple models out of sample. If it doesn't beat them
   by a clear margin, the simple model wins.
5. **Suggests a model version**: weights, flips and drops, written as a *new* version (never
   overwriting), for you to backtest in the Lab.

**What comes back to you (and to me):**
- **`report.md`**: 2–4 pages in plain language, with the headline findings first.
- **`summary.json`**: every number in the report, compact (aimed at under ~30 KB) and
  structured so I can read it in one go.
- Both download from the Research page. Upload them in a chat and I interpret them. The
  multi-hundred-MB dataset stays on the server.

**Guard-rails built in:** holdout years are excluded unless unlocked (R6). Every run goes in
the trial ledger and its count appears in the report. Survivorship coverage per year is
printed at the top. The look-ahead test suite is extended to the new code.

**Cost to you:** server time (minutes to an hour per run on 10 years of the S&P 500) and no
API spend. Reading a 30 KB summary costs far fewer tokens than a session doing the analysis.

**Later, only if it earns it:** if the machine-learning model clearly passes the §6
acceptance criteria, it could become an optional "ML score" category in the live model. That
would be its own approval.

### 10a. As built (2026-12-03)

Code in `backend/src/stockscreener/research/`; ADR `docs/decisions/0007-research-kit.md`.

- **Dataset** (`dataset.py`): every `step`-th session (default 5) of each market's calendar,
  for index members and past members. Per row: each signal's reading as the model sees it
  (`sig:*`, from the model with everything switched on at weight 1, keeping its half-lives and
  freshness), the raw value of continuous signals (`raw:*`), the studied model's composite,
  categories, rating and confidence, context (sector, index membership that day, 63-day
  volatility, average daily traded value in USD, the benchmark above its 200-day average /
  in high volatility), and the labels `fwd{5,10,21,63,126,252}` (bought at the next open, sold
  at the close h sessions later), minus the benchmark (`_xb`) and minus the sector average
  (`_xs`). Every catalog signal always has a column. Saved as zstd Parquet plus a `.json` with
  the settings and model, in `RESEARCH_DIR` (`/data/research`, a Docker volume).
- **Splits** (`config.py`): design up to 2019 when prices start by 2010, otherwise up to
  2021; validation to 2023; holdout after (left out unless the run asks for it, with a
  warning). Rows whose label would cross a boundary are dropped (embargo).
- **Scorecard** (`scorecard.py`, design years only): IC, Newey-West t, share of positive dates
  per signal and per market; decay over all horizons; quintiles and whether they're monotonic;
  sector-neutral IC; IC of the raw value; turnover; IC by year and by regime; one validation
  check. Verdicts: keep / works backwards (flip) / drop: |t| > 3, or |t| > 2 for documented
  groups (relative, momentum, valuation, quality, earnings, insiders, growth); signals that
  clearly point opposite ways in the US and Canada are dropped. The report states how many
  passes luck alone would give.
- **Models** (`models.py`): yearly walk-forward with an expanding window (4 training years
  first, embargo before each test year); signal selection repeated inside each fold. Features
  are percentiles per date and market. Current model, equal weights, IC-weighted (ICIR, half
  shrunk to equal), ridge (positive weights after flipping), gradient-boosted trees
  (`HistGradientBoostingRegressor`) and the same trees with no interactions. Per model: IC,
  t, design/validation split, top-minus-bottom fifth, paired t vs the current model. Trees
  count as "clearly better" only with ≥ 0.010 more IC and paired t > 2 over the best linear
  model. Permutation importance (last year) and conditional-IC interactions.
- **Suggestion** (`suggest.py`): kept signals weighted by IC, dropped and flipped ones at 0
  (weights can't be negative, so flips are listed for a person), groups by summed IC; news,
  untested groups, thresholds and rules unchanged. Saved as a new version only on request.
- **Outputs** (`report.py`): `report.md` and `summary.json` (shrinks itself below 30 KB),
  plus `suggested_model.json`. The trial count (finished backtests + research runs) is in
  both.
- **Not built yet:** the holdout lock (R6). New signals (R3), the survivorship fix (R7)
  and the indicator-setting search (R10b) were built later.

### 10b. The optimizer (R5), as built (2026-12-03)

Code in `backend/src/stockscreener/optimize/`; ADR `docs/decisions/0008-optimizer.md`. An
optimizer run is a background job (Optimizer page, or `stockscreener optimize run`), one at a
time, stored in `optimizer_runs`. It uses the research splits (design / validation, with the
embargo); the holdout is never touched (until R6 exists, keep `validation_end` before it).

1. **Weightings** (`weights.py`, pass 1 in `panel.py`): every 5th session, each stock is scored
   with every candidate: the current model, the research suggestion (if a research run is
   picked), technical/fundamental mixes 20/80 to 80/20, and the newest base with one group left
   out (news groups excepted). Stress versions (each category ±20%) show sensitivity and are
   never chosen. Each candidate's composite IC (at the model's horizon) is measured on design
   years. A candidate replaces the current weights only if it beats them by ≥ 0.005 IC with a
   paired Newey-West t > 2.
2. **Daily scores** (pass 2): the chosen weights are scored on every session with a low Buy
   cutoff ("permissive"), so each trial can set its own cutoff while the model's own rules
   (confidence, liquidity, earnings blackout) still hold buys back as live. For past years
   the news category is left out (weight 0) in both the chosen and the current model: news
   only exists from when the app started collecting it, so counting it made confidence
   understated and the low-confidence rule turned every Buy into Hold. Confidence is then
   measured on technicals and fundamentals where they exist (missing fundamentals still
   lower it). The composite doesn't change, and the suggested model keeps its news weights
   for live use. The current model is scored
   too, for comparison.
3. **Trading rules** (`rules.py`, `search.py`): a grid of stocks held × look-for-buys interval ×
   stop loss × longest hold (16 settings quick, 108 full; different for swing and long-term),
   each a full `simulate` run on design years with costs, judged by Sharpe after costs. The
   winner is chosen from a **plateau** (each setting averaged with its neighbours one step
   away). Then buy/sell cutoffs (the model's own and the levels the top 20/10/5% and top
   half/30% of design scores reached) are tried around it, chosen the same way.
4. **Checks** (`checks.py`): deflated Sharpe over every rules trial, PBO (CSCV, 10 blocks),
   block bootstrap, leave-one-year-out (design); then on validation years: the chosen rules,
   the same with costs doubled, the current model, and random portfolios (each day's scores
   dealt at random among the same stocks). §6's checks are reported pass/fail (the holdout row
   is left out; one market at a time).
5. **Outputs** (`report.py`): `report.md`, `summary.json` (~12 KB), the suggested model (chosen
   weights + chosen cutoffs as Buy/Sell thresholds; saved as a new version only on request)
   and the recommended `StrategyConfig` (the page can start a validation-year backtest with
   it). Every setting tried counts towards the trial total in later reports.

`tests/lookahead/test_optimizer_pit.py` changes everything published after the last design
session and requires the chosen weights, the design IC table, every design simulation, the
chosen rules and cutoffs to stay identical.

## 11. Second pass: gaps found and how the plan changed

**Corrections to the first draft (and to the app):**

1. **The "What worked" t-stats are inflated.** `backtest/attribution.py` measures 20–63-day
   forward returns every 5 days and computes t = mean ÷ sd × √n, which treats overlapping
   periods as independent. For the Swing model's 20-day horizon the t-stats shown are about 2×
   too high. For 63 days they're about 3.5× too high. The mean ICs are fine, only their
   significance is overstated. Fix: Newey–West standard errors (R0).
2. **The benchmark doesn't match the strategy.** The backtest holds equal amounts of each
   stock, but SPY and XIU weight by company size. In 2023–2024 a handful of mega-caps drove
   the index, and any equal-weight strategy lagged, model or no model. Part of the demo run's
   gap to SPY is this, not the model. Fix: show an equal-weighted version of the same universe
   (or RSP for the S&P 500) next to SPY/XIU, and judge against both (R0). The random-portfolio
   test (§5 step 5) is the cleanest answer.
3. **Survivorship bias was understated** for longer histories. Fixed in §4b, with R7.
4. **Estimate revisions don't need a 6–12-month wait for live use** (§4c).

**Research added:**

- **Factor replication is less grim than the first draft implied.** [Jensen, Kelly & Pedersen
  (2023)][jkp] re-tested 153 factors in 93 countries and found most replicate, about 82%
  globally. That's a counterweight to the 65% failure figure in §1. Two free datasets also let
  us check factors on independent data *before* building them: the **JKP global factor data**
  (includes Canada) and the **[Open Source Asset Pricing][osap]** returns for about 200 US
  predictors. Plan: shortlist new signals (R3) from factors that worked in **both** the US and
  Canada in those datasets, and compare our implementations' ICs with theirs as a bug check.
- **Momentum variants:**
  - **52-week high:** being near the 52-week high predicted returns better than past returns
    did, without the later reversal ([George & Hwang 2004][gh]). We already have
    `range.pos52w`, so test it as a long-term signal, not just a chart reading.
  - **Industry momentum** explains much of stock momentum ([Moskowitz & Grinblatt][mg]).
    Candidate signal, and the reason for the sector cap.
  - **Residual momentum** ([Blitz et al.][resmom]) is added to the scaling step.
- **Momentum crashes and volatility scaling** ([Daniel & Moskowitz][dm], [Barroso &
  Santa-Clara][bsc]). This becomes the market-risk switch in step 4.
- **Trading-cost mitigation:** a buy/hold buffer cuts turnover more than anything else
  ([Novy-Marx & Velikov][nv]). Added to step 4.
- **Machine learning:** trees and neural networks beat linear models in [Gu, Kelly & Xiu
  (2020)][gkx], mainly by catching interactions between signals. All methods agreed the
  strongest signals were momentum, liquidity and volatility variants. With our data size, that
  points to a gradient-boosted model as a *diagnostic* (R8), not a replacement.
- **Language models for news:** headline scores from ChatGPT-class models predicted next-day
  returns where older models (BERT-class, which includes FinBERT) didn't ([Lopez-Lira & Tang][llm]).
  The effect is short-lived and strongest in small caps. It's worth a forward-data experiment
  with the optional Claude integration (R9), off by default and within the spend cap.
- **Taxes and accounts (Canada):** in a TFSA, US dividends lose 15% to US withholding that
  can't be recovered. An RRSP is exempt for US-listed stocks ([Questrade][wht]). The backtest
  assumes full dividends, which overstates US holdings in a TFSA by about 0.2% a year at a 1.3%
  yield. Small, but it tilts US-vs-Canada comparisons. Later: an account-type setting
  (TFSA / RRSP / taxable).
- **Universe size:** the documented effects are biggest in small, illiquid stocks
  ([Hou et al.][hxz], [Gu et al.][gkx]). Our S&P 500 + TSX 60 universe is the hardest place to
  find an edge, but also the cheapest to trade. Adding mid-caps (S&P 400, TSX Composite) would
  raise breadth (the √bets in Grinold's law) at some cost in data and trading. That's an option
  to revisit after R4.
- **Process:** write down each hypothesis and the sign you expect *before* running it (a
  lightweight pre-registration, kept in the trial ledger). It's the cheapest protection
  against fooling yourself.

## 12. Deep search over weights and indicator settings (R10)

*Written 2026-12-04 at the owner's request and approved the same day. R10a and R10b are built
(see "R10a as built", "R10b as built" below and ADRs 0009, 0010).*

**Why.** R5 tries only a few choices: five technical/fundamental splits, each group switched
off one at a time, an optional research suggestion, and a grid of trading rules. It never
changes individual signal weights inside technical, half-lives, or indicator settings (RSI
length, MACD 12/26/9, moving-average lengths and so on, which are fixed in `technicals/`). The
owner's goal is a fully optimized balance of technical versus fundamental and, above all,
the balance *inside* technical, and to see how changing each knob on its own affects results.

**The principle: explore widely, choose carefully.** Exploring means trying many settings
to learn how each one matters. Choosing means picking the settings to use, and it keeps
every guard-rail from §5: design years only, walk-forward refits, a pass/fail on validation
years, the holdout untouched, and every combination tried counted in the deflated-Sharpe and
PBO checks. The more we try, the harsher those checks get. That's the honest price of a big
search, and it's why §3's warning (only 10–15 choices can be pinned down reliably) still
applies to what we *keep*, though not to what we *look at*.

### R10a. Weights inside technical (cheap: signals are already built)

Each stock's signal history is built once, so any weighting is just a re-scoring with the
unchanged `score()`.

1. **One knob at a time.** Sweep every technical group weight and every signal weight from
   0 to its maximum, with everything else held at the current model. The same for the
   technical/fundamental split and each half-life. For each step, record design-year IC and
   the Sharpe of a backtest with the model's trading rules. Output: one sensitivity chart per
   knob, which shows whether it matters, which way, and whether the curve is flat (safe) or
   spiky (noise).
2. **Pairs.** Heatmaps for the pairs that interact most (picked from step 1 and the research
   kit's interaction table), e.g. momentum versus trend.
3. **Broad search.** Thousands of combinations over all technical group and signal weights,
   the split and half-lives: random sampling first, then a guided search around the best
   regions. Each is judged by walk-forward IC on the design years.
4. **Choose.** Prefer a broad plateau (good across neighbouring values) over a single peak,
   pull the weights partway back toward equal (as in §5 step 3), then run R5's rules stage
   and checks on the result.

### R10a as built (2026-12-04)

Tick **Deep search of the weights** on the Optimizer page (`"deep": true` in the run's spec;
`size` sets the effort: 400 random points and 2 guided starts for quick, 2,000 and 5 for
full). Code: `optimize/fast.py` (captured readings and the fast composite), `optimize/deep.py`
(knobs, sensitivity, search, plateau + shrink, walk-forward), wired in
`optimize/pipeline.run_deep`. Differences from the plan above:

- **Search memory (ADR 0022, `optimize/memory.py`).** Each run's summary keeps its 5 best
  weightings (design IC, plateau IC) and every knob's one-at-a-time IC range. Autopilot builds
  a memory from the newest 10 such runs on the same data (`autopilot/service.search_history`)
  and passes it in `OptimizerSpec.memory`. The deep search then:
  - starts 2 to 5 extra guided searches from the remembered weightings;
  - sweeps and pairs the knobs that mattered first;
  - spends a growing share of the random budget near the remembered plateaus (`schedule`,
    `nearby`: up to two thirds after 10 runs; a third always explores the whole grid).

  All of these are guided points, kept out of the walk-forward.
- **Walk-forward judge (ADR 0023, `optimize/judge.py`).** For each year from the fifth design
  year to the last validation year:
  - pick the unguided weighting with the best IC on months whose forward returns were known
    before the year began (`deep.picks`, `purge_days`);
  - set the cutoffs from earlier years' scores (top 10% / top 30%);
  - trade the year with fixed plain rules (`judge.RULES`) and costs.

  The result is stored in `summary.judge`, with three acceptance checks starting "Year by
  year". Autopilot's gate uses this track record as the goal when it has 5 or more years.
  The design-year walk-forward (selectability) uses the same purge. `OptimizerSpec.prior_trials`
  (earlier runs' trading-rule trials on the same data) is added to the deflated Sharpe's trial
  count.

- The fast re-scoring is used only to *judge* weightings by IC. It is checked against
  `score()` on every run, and the chosen weighting is scored with `score()` before any
  simulation.
- Half-lives are tried at ½×, 1×, 2× and 4× each event group's current half-life.
- Weights in a group with a single signal aren't knobs (they change nothing).
- Walk-forward uses only the unguided points (one-knob sweeps and random points); the guided
  points were steered by the whole design period.
- The result competes with R5's other weightings as "Deep search" and must still beat the
  current model by R5's IC rule before the rules search uses it.

Results: the Optimizer page's **Deep search** tab (sensitivity bars and per-knob charts, pair
heatmaps, the chosen changes, best points), a "Deep search over weights" section in
`report.md`, and `deep` in `summary.json`.

### R10b. Indicator settings (needs the technicals code reworked first)

1. **Move indicator settings into `ModelConfig`**, versioned like everything else, so live
   scoring and backtests use exactly the settings that were tested (rule 1 in CLAUDE.md).
   The defaults equal today's fixed values, so existing models don't change.
2. **Sweep each one over a sensible range**, one at a time first: RSI 7–28, MACD
   fast/slow/signal, moving-average lengths, Bollinger length and width, ATR length, the
   52-week window, volume windows, pattern thresholds. Then a small combined search over the
   ones that mattered.
3. Each value means rebuilding every stock's signals, so a run covers dozens to a few hundred
   variants overnight on the server, not thousands. A cache of built signal histories per
   setting avoids rebuilding the same one twice.
4. The chosen settings go through R10a's weighting step and R5's checks before being
   suggested.

### R10b as built (2026-12-04)

Tick **Also try indicator settings** on the Optimizer page (`"deep_indicators": true`, CLI
`--deep-indicators`; it turns the deep search on). The model editor has an **Indicators** tab.
Code: `technicals/settings.py` (`TechnicalSettings`, `AFFECTS`), `ModelConfig.technicals`,
`technicals/{indicators,patterns,signals}.py` taking the settings,
`scoring/data.technical_signals` (live recompute), `optimize/fast.OPTIONS`/`IndKnob` and the
variant captures in `optimize/panel.py`. Differences from the plan above:

- No full rebuild per combination. Each setting changes only its own signals (checked by a
  test), so pass 1 builds one extra signal history per *option* (37 in all) and captures the
  affected readings; the fast composite then combines any choices exactly. So indicator
  settings get thousands of combinations too, not dozens.
- Settings searched: RSI length, MACD lengths (as one knob: 8/17/9, 12/26/9, 19/39/9,
  24/52/18), stochastic, rate of change, Bollinger, CMF and OBV-trend lengths, relative
  strength window, the long moving average, the 52-week window, the breakout window, the gap
  size and the volume-spike size. Bollinger width, ATR, ADX and the 50-day average stay fixed.
- Live scores for a model with non-default settings recompute its technical signals from
  prices (the nightly job keeps storing the defaults). Charts show the defaults.

### What you get

- A sensitivity chart for every knob, interaction heatmaps, a table of the top combinations
  with their design and validation results, and plain-language notes on which knobs matter.
- One recommended **new model version** (never overwriting, never applied automatically),
  with a button to backtest it on the validation years, as R5 does now.
- The total number of combinations tried, carried into every later report.

### Risks and limits

- **Overfitting.** The best of thousands of combinations will look great on past data
  mostly by luck. The checks will reject many results. That's expected and is the point.
- **Survivorship.** Fixed by R7 (2026-12-05) for the S&P 500: check the coverage per year.
  The TSX 60 still uses today's members.
- **Where the gains are.** The research (§2, §11) suggests better signals (R3) usually
  add more than finer weights. A broad search mainly shows where the plateaus are.
- **Compute.** R10a fits comfortably overnight on the Oracle server. R10b is heavier and
  runs only one job at a time, like R5.

### Look-ahead tests

Extend `tests/lookahead/test_optimizer_pit.py`: changing data after the design years must
leave every sensitivity curve, search result and choice identical. Indicator settings in
`ModelConfig` get a causality test like `test_signal_causality.py` for every variant.

### Size and order

R10a: medium, a few days of work, and results within days of approval. R10b: large, because
of the technicals rework and its tests. Suggested order: R10a, then R10b, ideally after R7.

## References

- McLean & Pontiff (2016), [*Does Academic Research Destroy Stock Return Predictability?*][mp]
- Hou, Xue & Zhang (2020), [*Replicating Anomalies*][hxz]
- Harvey, Liu & Zhu (2016), [*…and the Cross-Section of Expected Returns*][hlz]
- Bailey & López de Prado (2014), [*The Deflated Sharpe Ratio*][dsr]
- Bailey, Borwein, López de Prado & Zhu, [*The Probability of Backtest Overfitting*][pbo]
- DeMiguel, Garlappi & Uppal (2009), [*Optimal Versus Naive Diversification*][dgu]
- Cohen, Malloy & Pomorski (2012), [*Decoding Inside Information*][cmp]
- Novy-Marx (2013), [*The Other Side of Value: The Gross Profitability Premium*][nm]
- Novy-Marx & Velikov, [*Betting Against Betting Against Beta*][nm2]
- Tetlock (2007), [*Giving Content to Investor Sentiment*][tet]
- Medhat & Schmeling (2021), [short-term reversal and momentum (summary)][strev]
- [Navigating Canada's factor zoo][ca] (CFA Society Toronto)
- [Seeking Alpha Quant methodology][sa]; [Zacks Rank][zacks]
- Jensen, Kelly & Pedersen (2023), [*Is There a Replication Crisis in Finance?*][jkp]
- Chen & Zimmermann (2022), [*Open Source Cross-Sectional Asset Pricing*][osap]
- George & Hwang (2004), [*The 52-Week High and Momentum Investing*][gh]
- Moskowitz & Grinblatt (1999), [*Do Industries Explain Momentum?*][mg]
- Blitz, Huij & Martens (2011), [*Residual Momentum*][resmom]
- Daniel & Moskowitz (2016), [*Momentum Crashes*][dm]
- Barroso & Santa-Clara (2015), [*Momentum Has Its Moments*][bsc]
- Novy-Marx & Velikov (2016), [*A Taxonomy of Anomalies and Their Trading Costs*][nv]
- Gu, Kelly & Xiu (2020), [*Empirical Asset Pricing via Machine Learning*][gkx]
- Lopez-Lira & Tang, [*Can ChatGPT Forecast Stock Price Movements?*][llm]
- Hong, Li, Ni, Scheinkman & Yan, [*Days to Cover and Stock Returns*][dtc]
- [US withholding tax in TFSA vs RRSP][wht] (Questrade)
- Also cited from the standard literature: Jegadeesh & Titman (1993), Asness, Moskowitz &
  Pedersen (2013), Bernard & Thomas (1989), Asness, Frazzini & Pedersen (Quality minus junk),
  Grinold & Kahn (*Active Portfolio Management*), López de Prado (2018).

[mp]: https://ivey.uwo.ca/media/3775549/pontiff.pdf
[hxz]: https://www.nber.org/papers/w23394
[hlz]: https://www.nber.org/papers/w20592
[dsr]: https://papers.ssrn.com/abstract=2460551
[pbo]: https://papers.ssrn.com/abstract=2326253
[dgu]: https://ideas.repec.org/a/oup/rfinst/v22y2009i5p1915-1953.html
[cmp]: https://www.nber.org/papers/w16454
[nm]: https://www.nber.org/papers/w15940
[nm2]: https://mysimon.rochester.edu/novy-marx/research/BABAB.pdf
[tet]: https://www.columbia.edu/~pt2238/papers/Tetlock_Media_Sentiment_JF.pdf
[fb]: https://arxiv.org/html/2604.13260v1
[strev]: https://alphaarchitect.com/short-term-momentum/
[ca]: https://cfatoronto.ca/docs/default-source/cfast-hillsdale-research-paper/navigating-canada's-factor-zoo---research-paper
[sa]: https://help.seekingalpha.com/premium/quant-ratings-and-factor-grades-faq
[zacks]: https://www.zacks.com/upload_education/zrank.pdf
[jkp]: https://www.nber.org/papers/w28432
[osap]: https://www.federalreserve.gov/econres/feds/open-source-cross-sectional-asset-pricing.htm
[gh]: https://www.bauer.uh.edu/tgeorge/papers/gh5-paper.pdf
[mg]: https://ideas.repec.org/a/bla/jfinan/v54y1999i4p1249-1290.html
[resmom]: https://econpapers.repec.org/RePEc:eee:empfin:v:18:y:2011:i:3:p:506-521
[dm]: https://www.nber.org/papers/w20439
[bsc]: https://blog.iese.edu/financeseminars/files/2017/09/Barroso.pdf
[nv]: https://www.nber.org/papers/w20721
[gkx]: https://www.nber.org/papers/w25398
[llm]: https://arxiv.org/abs/2304.07619
[dtc]: https://www.nber.org/papers/w21166
[wht]: https://www.questrade.com/learning/accounts-taxes/us-dividend-withholding-tax-canada
