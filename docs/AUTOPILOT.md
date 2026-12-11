# Autopilot

Approved by the owner on 2026-12-05. Design decisions are in ADR 0016.

Autopilot keeps looking for a better model without being asked. It:

- generates model and rule variations;
- tests them honestly (backtests and overfitting checks);
- runs the promising ones forward in their own paper accounts;
- promotes a new **champion** only when it has earned it;
- reports daily, weekly and monthly on Discord;
- explains why the current champion is trusted and how it weighs things.

It never places a real order (rule 8). When the owner trades real money later (manually, in a
TFSA), Autopilot only suggests trades.

> Personal research tool, not investment advice. Beating the index is not guaranteed. Most
> professional funds fail to beat it over long periods. Autopilot's job is to find out
> honestly whether a model does, and to say so when it doesn't.

## What the owner wants

These goals come from the owner's answers on 2026-12-05.

| Goal | What it means for Autopilot |
|---|---|
| Beat the index | Every candidate is judged against the market index ("just hold the index"), not only against the current model. |
| Diversified, can stand about a 25% drop | Candidates whose drawdown is above 25% are rejected. The A2 stage adds per-stock and per-sector caps. |
| Steady gains, but act on big moves; few trades | Trading costs are counted in every test. The A2 stage adds cost-aware trading (no trade unless the expected gain beats its cost). |
| Paper first, then manual trading in a TFSA (about $50k) | Paper accounts are the live test. A readiness bar shows when results are solid enough for real money (A5). |
| The system decides when to switch models and when to trade | Promotion is automatic. Every decision is logged with its reasons. |
| Discord daily, weekly and monthly | These summaries go through the existing alert delivery (quiet hours, limits). |
| Understand why it is trusted and how it weights things | The Autopilot page shows the gates the champion passed, its weights in plain words, and its record against the index. |
| Open to smaller companies | The A4 stage adds the S&P 600 small caps, then Canadian small caps. |
| Long only | No short selling, no options. |

## How it works

### Champion and challengers

- The **champion** is an ordinary model profile named "Autopilot". Its versions are
  append-only (rule 9).
  - When Autopilot is switched on, the champion starts as a copy of the model the owner picks.
  - On promotion, the winner's settings become a new version of the champion profile.
  - The old versions stay, so a rollback is just one more version.
  - A paper account, "Autopilot champion", always trades the champion.
- A **challenger** is a candidate model plus its trading rules (`autopilot_candidates`). It
  comes from one of these sources, taken in turn:

| Source | What it is | Why |
|---|---|---|
| `tweak` | Optimizer deep search starting from the champion | Small, safe improvements |
| `fresh` | Optimizer deep search starting from every indicator at weight 1 (`all_on`) | Stops the search narrowing to whatever won last time. Signals dropped earlier get another chance. |
| `ml` | Optimizer run that trains gradient-boosted trees on the design years instead of searching weights (A3) | Finds combinations of signals a weighted sum can't |
| `research` | Research run (including gradient-boosted trees), then an optimizer run that starts from the research suggestion | Lets the data suggest the starting point |
| `classic` | Well-known recipes (momentum, quality + value, trend-following) as a starting point for the optimizer | Long-tested ideas from finance research |

### Gates (in order)

Each gate is recorded with its numbers and shown on the page.

1. **Design years.** The optimizer searches weights and rules on the design years only.
2. **Validation years.** These are years the search never saw. The optimizer's acceptance
   checks must pass:
   - beats the index;
   - beats an equal-weight portfolio;
   - Sharpe ratio at least the index's;
   - beats 95% of random portfolios;
   - IC above 0.02 with t above 2;
   - deflated Sharpe at least 0.95, counting **every trial ever run**;
   - PBO below 0.2;
   - still holds with costs doubled.

   Autopilot also requires:
   - maximum drawdown at most 25%;
   - not a trial-sized run.

   A candidate that fails a check stays on record as rejected, with its reasons.
3. **Paper trading.** A candidate that passes gets a model profile ("Autopilot challenger
   #N") and its own paper account (same cash, costs and stocks as the champion's).
   - At most three challengers are in paper at once, because each adds nightly scoring work.
   - When a slot is free, the candidate with the best validation result goes first.
4. **Promotion.** After at least 63 trading sessions (about three months) in paper:
   - **Promote** when all of these hold:
     - the bootstrap says the challenger beat the champion's paper account with at least
       90% probability;
     - it beat the index with at least 80% probability;
     - its paper drawdown is at most 25%;
     - it made at least 5 trades.
   - **Reject early** when either of these holds:
     - the chance it is better than the champion is below 10%;
     - its drawdown is above 25%.
   - **Retire** after 252 sessions (one year) without either result. A tie keeps the current
     champion.

### The luck test

Each day, the challenger's paper return is compared with the champion's (and with the index).
We resample those daily differences in blocks of 5 days, 2,000 times. "Probability better" is
the share of resamples whose mean difference is above zero.

- Blocks keep the streaks that markets have.
- The seed is fixed, so the same data always gives the same answer.

### News and social weights

News and social have no history, so backtests can't test them, and the optimizer sets them to
0 during the search. Autopilot treats them as untested:

- It caps their combined category weight at 10% in any challenger.
- Their real effect shows only in paper trading.
- Reports name the untested weight.

### Compute schedule

The server has 4 OCPU and 24 GB. Only one optimizer run and one research run go at a time.

| When (Toronto) | What |
|---|---|
| Weeknights, after paper trading | Move candidates through the gates. Start one **quick** optimizer run (deep search) if none is running. |
| Friday night to Sunday | Start one **full** run (deep search plus indicator settings), or a research run followed by its optimizer run. |
| Daily 07:30, Saturday, first of the month | Daily, weekly and monthly summaries. |

Runs the owner starts by hand still work. If one of those is running, Autopilot waits.

### Discord summaries

These use `alert_events`, kind `autopilot`, one per period, through the same delivery rules
as alerts.

- **Daily:** champion's paper return (day and since start) vs the index; trades made;
  challengers' standing; what the system started or decided overnight.
- **Weekly:** the week vs the index; leaderboard; experiments finished and their outcome;
  readiness progress.
- **Monthly:** the month and since start vs SPY, XIU and equal-weight; promotions and
  rejections with reasons; how the champion now weights things.

### "Why trust it" page

The Autopilot page shows:

- **Champion card:**
  - which gates it passed, with numbers;
  - how long it has been paper trading and its record against the index;
  - trades made;
  - drawdown.
- **How it weighs things:**
  - category weights, then the biggest groups and signals, in plain words;
  - the trading rules (positions, rebalance, stop).
- **Leaderboard:** each candidate with its source, status, validation result, paper result and
  reasons.
- **Decision log:** every start, rejection, promotion and rollback.
- **Export for review:** one JSON file (`GET /autopilot/export`, also
  `stockscreener autopilot export`) with everything needed to judge whether Autopilot is
  improving. It has a digest of which checks fail most, near misses and the best result over
  time, plus each candidate's weights against where its run started.
- **Readiness bar** for real money:
  - at least 6 months of paper trading;
  - 30+ closed trades;
  - beating the index beyond luck;
  - paper results in line with the backtest.

## Stages

| Stage | What | Status |
|---|---|---|
| **A1** | Orchestrator, champion/challenger table, gates, challenger paper accounts, promotion with the luck test, news/social cap, Discord summaries, Autopilot page | built 2026-12-05 |
| **A2** | Risk overlays in backtests, paper and the optimizer grid: bad-market cash rule (index below its 200-day average → no new buys and half the stocks sold), per-stock and per-sector caps, cost-aware trades, TFSA costs (15% withholding on US dividends). Needs look-ahead tests. | built 2026-12-05 (ADR 0017; cost-aware trading = a minimum hold before score sells) |
| **A3** | ML challengers: a gradient-boosted ranker as its own model kind, scored nightly, backtested from its score series, with feature-importance explanations | built 2026-12-06 (ADR 0018) |
| **A4** | Smaller companies: S&P 600 (Wikipedia), then a Canadian small-cap list from a source whose terms allow it, with a survivorship discount where past members are missing | planned |
| **A5** | Real-money readiness and a "trades to place" list for manual TFSA trading | planned |

## Guardrails

- **No look-ahead.** Every gate uses the optimizer's design/validation split. The holdout is
  never used to pick anything. Paper results are forward-only by construction.
- **Every trial is counted** (deflated Sharpe uses the user's total trials). Autopilot runs
  many trials, so the bar rises as it searches more. This is intended.
- **Append-only:** champion versions and candidates are never edited away. Rejected
  candidates stay for the record.
- **TFSA caution.** The CRA can treat frequent trading in a TFSA as "carrying on a business"
  and tax it. Autopilot prefers few trades, and the readiness page repeats this warning.
- **Off switch.** Autopilot is off until the owner switches it on, and pausing it stops new
  experiments and promotions. Paper accounts keep running.
