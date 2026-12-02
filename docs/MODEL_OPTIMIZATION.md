# Plan: optimizing the model systematically

*Drafted 2026-12-02. A plan for discussion; nothing here is built yet. Building the tooling in
§8 needs owner approval, like any phase.*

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
- Point-in-time S&P 500 membership is published back to the 1990s, so the universe stays
  honest.

### 4c. Data that only exists going forward: **start collecting now**

Some useful inputs have no free history. Every day we don't snapshot them is a day of
research data lost:

- **Analyst estimates and recommendation trends** (Yahoo shows today's values only). A daily
  snapshot gives estimate *revisions*, the Zacks/Seeking Alpha factor, after 6–12 months.
- **Daily score snapshots for every model version** (partly done: the `scores` table). This
  becomes the paper-trading record, with no backtest assumptions at all.
- **News**: already collected from late Nov 2026. The news weight can only be judged on
  forward data. Plan a first look at 6 months and a real verdict at 12.
- **Short interest** (FINRA publishes it twice a month, free): a candidate signal.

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
  share of positive days.
- **Quintile returns**: does the top fifth beat the bottom fifth, and is the order monotonic
  (1 < 2 < 3 < 4 < 5)?
- **Sector-neutral IC**: is it just picking a sector?
- **By regime and by year**: does it only work in bull markets, or only before 2015?
- **Decay curve**: IC at each horizon. This tells you which model (swing or long-term) it
  belongs to.
- **Turnover**: how much the signal changes day to day. Fast signals cost more to trade.

**Keep** a signal if its t-stat is **above 3**, the bar recommended once you allow for many
tries ([Harvey, Liu & Zhu 2016][hlz]). Or **above 2** if it's also a well-documented factor
from §2. It must also have the same sign in the US and Canada. **Flip** it if it's reliably
negative at a horizon (expected for RSI/Stochastic/Bollinger at swing horizons). **Drop** the
rest. Fewer, cleaner signals are the goal.

### Step 2. Scaling

Compare, for surviving signals: today's fixed scales vs **cross-sectional percentile rank**
vs **rank within sector**. Keep whichever has the better IC on the tuning period. Expect sector
ranks to win for valuation and quality.

### Step 3. Weights: simple first, and only as fancy as the evidence allows

In order, each must beat the previous one on validation to be used:

1. **Equal weights** of the surviving signals: the baseline. Hard to beat ([DeMiguel, Garlappi &
   Uppal 2009][dgu]: none of 14 optimizers beat 1/N reliably out of sample).
2. **IC-weighted**: weight ∝ mean IC ÷ its volatility (the "ICIR"), **shrunk halfway toward
   equal**.
3. **Constrained regression** on ranked signals (ridge, no negative weights), refit every year
   on an expanding window (walk-forward), never on future data.

No unconstrained optimizer over all 50 weights.

### Step 4. Ratings and trading rules

Only after the score is fixed. A small grid, not a search:

- Positions: 10 / 20 / 30. Rebalance: daily / weekly / monthly.
- Stop: none / 10% / 20%. Max hold: 20 / 63 / 126 / 252 sessions.
- Ratings by **percentile** (e.g. top 10% = Strong Buy) vs fixed thresholds.
- The veto rule from §2.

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

### Step 6. Final holdout, then paper trading

Run the chosen model **once** on 2024–now and on the TSX. Then run it forward in paper trading
(Phase 7) for **3–6 months** before trusting it with money.

## 6. Acceptance criteria

A new model version replaces the current default only if **all** hold:

| Check | Bar |
|---|---|
| Validation excess return after costs | > 0, in both US and TSX |
| Validation Sharpe | ≥ benchmark Sharpe |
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
| R1 | **Snapshot collection now**: daily analyst estimates/recommendations, short interest; `PRICE_HISTORY_YEARS=20` | Data that can't be recovered later | Small |
| R2 | **Research dataset job** (§4a) + CLI export to Parquet | Everything below runs on it | Medium |
| R3 | **New signals** from §2: 12-1 momentum, 1-month reversal, sector-relative valuation, gross profitability, opportunistic-insider filter, (later) estimate revisions | Fills the biggest gaps vs the research | Medium |
| R4 | **Signal scorecard** page (§5 step 1), with scaling comparison (step 2) | See which signals earn their place | Medium |
| R5 | **Optimizer** (steps 3–5): weight methods, rule grid with heat-maps, trial ledger, deflated Sharpe, PBO. Writes the result as a **new model version** (never overwriting) | The systematic loop, with the guard-rails built in | Large |
| R6 | **Holdout lock**: the app refuses to show holdout-period results until you deliberately unlock them once, and records that you did | Protects you from peeking | Small |

Every piece extends the look-ahead test suite, as for the backtester.

**Suggested order:** R1 first (it's cheap, and every week of delay is lost data), then R2 → R4
→ R3 → R5 → R6. R1 + R2 + R4 give useful answers on their own. Your manual tuning in the
Backtest Lab can continue meanwhile.

## 9. Who does what

- **You:** approve the pieces. Run baselines in the Backtest Lab now (each default model, S&P
  500 and TSX 60, full history, default costs) and send screenshots. Decide whether to raise
  `PRICE_HISTORY_YEARS`.
- **Me:** build the approved pieces. Read scorecards and optimizer output with you. Propose
  the structural changes (signals to add, drop or flip) with the evidence behind each.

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
