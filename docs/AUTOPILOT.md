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
| Diversified, can stand about a 25% drop | Candidates that fall more than 25% are rejected; in a crash the whole market goes through, the limit is the index's own fall plus 5 points (ADR 0019). The A2 stage adds per-stock and per-sector caps. |
| Steady gains, but act on big moves; few trades | The owner's real costs ($9.99 a trade, 1.5% currency conversion each way) are counted in every test. Long-term rules review monthly or quarterly with 10 to 20 holdings, and at most 20 round trips a year are allowed (ADR 0019). Frequent trading in a TFSA can also be taxed as business income. |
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
| `lessons` | From the champion, every weight set at once to the value that did best moved alone (design years), tested as it is; re-derived for each year-by-year test year from earlier data only (ADR 0026) | Gives what the searches keep finding a full, honest test instead of a half step |
| `fresh` | Optimizer deep search starting from every indicator at weight 1 (`all_on`) | Stops the search narrowing to whatever won last time. Signals dropped earlier get another chance. |
| `ml` | Optimizer run that trains gradient-boosted trees on the design years instead of searching weights (A3) | Finds combinations of signals a weighted sum can't |
| `research` | Research run (including gradient-boosted trees), then an optimizer run that starts from the research suggestion | Lets the data suggest the starting point |
| `classic` | Well-known recipes (momentum, quality + value, trend-following), all long-term, as a starting point for the optimizer | Long-tested ideas from finance research |

Every optimizer run Autopilot starts:
- compares with the **champion** as it trades now (its model and its paper account's rules),
  not with the starting model under default rules;
- may not choose trading rules that make more than 20 round trips a year on the design years;
- uses its own random seed (the candidate's number), so no two runs search the same points;
- builds on earlier runs on the same data (search memory, ADR 0022): it starts extra guided
  searches from the best weightings earlier runs found, passed or rejected, and sweeps the
  settings that mattered before first;
- narrows over time: with each earlier run in the memory (up to 10), more of the random
  search goes to points near those weightings and less to the whole grid. A third always
  explores the whole grid;
- counts earlier runs' trading-rule trials in the deflated-Sharpe check, so the bar for luck
  rises as the search tries more.

Only design-year results feed the memory. A validation result, a rejection or a near miss
never steers a later search. If it did, the validation years would quietly become part of
the search, and passing them would mean nothing.

The deep search's weights are used only if the year-by-year (walk-forward) check backs them.
They move only half way from the starting model, and every group keeps at least a quarter
of a normal weight, so no group is dropped for good (ADR 0019).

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
   - maximum drawdown at most 25%, or in a crash the index's own fall plus 5 points;
   - at most 20 round trips a year;
   - not a trial-sized run.

   The first four checks above (index, equal weight, Sharpe, costs doubled) measure the goal.
   A candidate that misses the goal but is a **clear step up from the champion** also passes:
   on the validation years it returns at least 1%/yr more than the champion, with a Sharpe at
   least as high, and still returns more with costs doubled. All the other checks still apply.
   It is marked "not beating the index yet". (ADR 0019)

   **Walk-forward judge (ADR 0023).** A run with a deep search also tests the method year by
   year, from the fifth design year to the last validation year:
   - it re-picks the weights using only what was known before each year;
   - it trades that year with fixed, plain rules and your costs.

   With at least 5 such years, "beats the index" means all of these:
   - above the index on average;
   - above it in at least half the years;
   - steady (t at least 1);
   - on the validation years, no more than 2%/yr behind it.

   The four validation-only goal checks are then shown but don't decide. Four years alone are
   too few to judge by.

   A candidate that fails a check stays on record as rejected, with its reasons.
3. **Paper trading.** A candidate that passes gets a model profile ("Autopilot challenger
   #N") and its own paper account (same cash, costs and stocks as the champion's).
   - At most three challengers are in paper at once, because each adds nightly scoring work.
   - When a slot is free, the candidate with the best validation result goes first.
4. **Promotion.** After at least 63 trading sessions (about three months) in paper:
   - **Promote** when all of these hold:
     - the bootstrap says the challenger beat the champion's paper account with at least
       90% probability;
     - its paper drawdown is within the limit (25%, or the index's own fall plus 5 points);
     - it made at least 5 trades.

     Its chance of beating the index is reported with the promotion. Beating the index with
     80% probability is required before real money (the readiness bar), not for promotion.
   - **Reject early** when either of these holds:
     - the chance it is better than the champion is below 10%;
     - its drawdown is beyond the limit.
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

The server has 4 OCPU and 24 GB. Experiments run on the server's own processors and use
no internet traffic (they read prices already in the database), so the free plan's network
allowance isn't touched. One experiment runs at a time.

- **Back to back** (ADR 0020). Every half hour (and right after a run finishes) Autopilot
  starts the next experiment if nothing is running and it will finish before the app's own
  heavy jobs. Those protected windows, in Toronto time, are:
  - weekdays 17:00–23:30 (prices, signals, scores, paper trading, alerts);
  - Saturday 11:15–13:45 (scoring and paper trading);
  - Sunday 10:45–15:30 (index-history rebuild).

  How long a run will take is the median of the last five, plus 15%.
- **Every run is full**: deep search plus indicator settings. That is about 2–2.5 hours, so
  roughly 6–8 experiments a day.
  - Research runs (and their optimizer runs) are still weekend-only.
- **No repeats** (ADR 0025). A machine-learning run doesn't depend on its seed: with the
  same settings, the same champion and the same rules it gives the same answer again. When
  its turn comes and an Autopilot run with the same inputs finished in the last 7 days, it is
  skipped and the next source starts; the launch log says so. After 7 days it runs again,
  because new data or code may change the answer. Lessons runs (ADR 0026) have no random
  points, so they are fingerprinted and skipped the same way. Other deep-search runs use
  their seed and the search memory, so they always run.
- **Guards**:
  - at most 12 experiments a day;
  - after three failed runs in a row, a 6-hour pause;
  - the worker processes of long runs run at lower CPU priority, so pages and the nightly
    jobs stay quick.
- **Summaries**: daily at 07:30, weekly on Saturday, monthly on the first of the month.

Runs the owner starts by hand still work. If one of those is running, Autopilot waits.

More experiments also raise the bar: the deflated Sharpe check counts every trial ever run.

### Is it working? (progress checks)

`autopilot/progress.py` reads every challenger and run the way a reviewer would, every
half hour. Each finding is ok, watch or problem:

| Check | Problem when |
|---|---|
| Getting closer to the index (best validation result over time, the champion's gap) | no better in the last 14 days after 30+ experiments |
| Challengers getting through the checks (plus the most common reasons) | none of the last 30 passed |
| Weights settling (share of the score that changes hands between fine-tuning runs) | 30% or more on average |
| Backtests holding on unseen years (design minus validation excess return) | 8 points a year or more |
| A broad mix of signals (groups with at least 1% of the score) | watch below half |
| The champion on paper against the index (after 63 sessions) | 5 points or more behind |
| Experiments running (finished in the last 7 days, failures) | nothing for 30 hours, or half of the last 10 failed |
| The checks look sane (random portfolios' median Sharpe) | below −1 |

Where the results show up:
- **Autopilot page**: "Is it working?", with a verdict, each finding, and a chart of the best
  result over time.
- **Discord**: the weekly and monthly summaries include the list. Each problem is also sent
  on its own, once a week.
- **Elsewhere**: `GET /autopilot/progress`, and the review export (`progress`).

### Automatic review (second opinion)

The app's own checks above run all the time. On top of them, a scheduled Claude session can
read Autopilot's results and comment, like a person reviewing the export (ADR 0021).

**How it works**
1. Twice a day (06:52 and 18:52 Toronto), job `autopilot_review` builds a compact review
   file (`autopilot/review.py`, about 75 KB instead of the export's ~700 KB). If anything
   changed, it commits the file as `autopilot/latest.json` to the owner's **private** review
   repository. It refuses a public repository, because this repository (StockScreener) is
   public.
2. A scheduled Claude session (once a day) reads that file and follows the instructions
   below.

**Setup (owner, once)**
1. On GitHub, create an empty **private** repository, for example `stockscreener-review`.
2. Create a fine-grained personal access token: only that repository, permission
   "Contents: read and write", with an expiry date.
3. In the server's `.env`, set `REVIEW_GITHUB_REPO=owner/stockscreener-review` and
   `REVIEW_GITHUB_TOKEN=...`. Then restart: `docker compose -f infra/docker-compose.yml --env-file .env up -d`.
4. Check it: `docker compose -f infra/docker-compose.yml --env-file .env exec worker stockscreener autopilot publish-review`.

**Reviewer instructions** (what the scheduled session does)
1. Read `autopilot/latest.json` from the review repository. If it is missing, stop without
   posting anything.
2. Compare it with the file as of the last review (git history of that file). Also read
   the last comments on the issue "Autopilot reviews" in the review repository.
3. If nothing meaningful changed since the last review (no experiment finished, no new
   problem), stop without posting anything.
4. Otherwise judge against the owner's goal:
   - beat the index after costs, at a realistic pace (at most about 20 round trips a year);
   - drawdowns the owner can live with;
   - a broad mix of signals;
   - steady, not jumpy, weights;
   - and check that the machinery works (failures, stuck runs, checks that look broken).
   Also read `maintenance/ledger.md` in the review repository: the changes already made.
5. Post **one short comment** (plain language, at most about 20 lines) on the issue
   "Autopilot reviews" in the review repository. Create the issue if it doesn't exist. Say
   what got better or worse since last time, whether it is on track, and anything the owner
   should do. End it with a short part, **What the search is learning about the weights**
   (about 4–6 lines), so the owner can follow what moving the sliders does. Use
   `weight_findings` (every run) and each recent run's `deep_learned` (design years only):
   - which weights change the result most when moved on their own, and which way their best
     value points (up, down, or where the model has it), and whether runs agree;
   - pairs that interact (the best value of one depends on the other) or don't;
   - whether the search's suggested changes were used, and if not, why (usually the
     year-by-year check didn't back them, so the model kept its weights).
   Say it in plain words, without long lists of numbers. If nothing new was learned, say so
   in one line.
6. Changes to StockScreener follow "Autonomous maintenance" below. StockScreener is public:
   a pull request, commit or ADR must not quote review data (weights, cash, trades,
   results); describe the problem in general terms.

### Autonomous maintenance (ADR 0024)

The owner has asked the reviewer to keep StockScreener improving on its own: it may merge
its own pull requests, and merging to `main` deploys to the server. The rules below keep
the results honest and the app running.

**Stop switch.** Before any merge, read the newest comments by the owner on the issue
"Autopilot reviews". If the newest one that says "pause" or "resume" says "pause", don't
merge anything; open pull requests and leave them for the owner.

**Kinds of change**

| Kind | What | Auto-merge |
|---|---|---|
| Fix | Crashes, failed or stuck runs, wrong or broken checks and reports, jobs that don't run, slow code, missing tests | At most one a day |
| Method | How models are built or searched: a new signal, search knob, search step, research analysis | At most one in 30 days |
| Never | Anything in "Never" below | Never: open a pull request, explain it in the comment, leave it for the owner |

**Honesty rules (method changes).** The reason for a method change must come from the
design years (research and optimizer design-year numbers) or from published research. It
must never come from validation-year results, the walk-forward judge's results, paper
trading results or the holdout. Tuning the method to whatever passed recently turns the test
years into training data, and the checks then mean nothing. One method change in 30 days
also gives each change time to show up in new runs and in paper trading, which is the only
truly unseen data.

**Never (owner only)**
- Loosening any gate, threshold or check (`autopilot/gates.py` constants, acceptance checks,
  the deflated Sharpe/PBO/random-portfolio limits, `MAX_TRADES_PER_YEAR`, drawdown limits,
  promotion probabilities, `judge.MIN_YEARS`/`MIN_T`/`RECENT_SLACK`), or making a check that
  fails stop counting. Making one stricter or fixing a broken one is a fix.
- Weakening, skipping or deleting a look-ahead test (`tests/lookahead`), or any test, to make
  a change pass.
- Using the holdout years (`include_holdout`, `validation_end`, `design_end` defaults).
- Real trading, broker code, Phase 8, or starting a planned phase (A4, A5) not yet approved.
- `.env`, secrets, `infra/` (Compose, Dockerfiles, deploy and auto-update scripts), the
  GitHub workflows, dependencies that may not build on linux/arm64.
- Database migrations that drop or rewrite data. Additive migrations (new tables or
  nullable columns) are allowed, with `alembic check` passing.
- Rewriting history or force-pushing. Changing model versions in place (they are
  append-only).

**Before merging**
1. One focused change per pull request, with tests (and a look-ahead test for any change
   to scoring, PIT, backtest or optimizer code), docs and CLAUDE.md updated as the
   conventions say. A method change also gets a short ADR.
2. Run the whole suite, integration included (see "Commands" in CLAUDE.md; start a test
   database and Redis first), plus ruff, format and mypy. Everything must pass.
3. Push, open the pull request, wait for all 4 GitHub checks, then squash-merge it.
4. Append a line to `maintenance/ledger.md` in the review repository: date, pull request,
   kind, one-line reason. The ledger decides the limits above.

**After merging (the next review)**
- The server deploys `main` after its checks pass. It is healthy if the review file keeps
  updating (twice a day) and runs don't start failing.
- If the review file has not updated for more than 18 hours after a merge, or runs failed
  after it that didn't before, undo the change: open a pull request with `git revert` of it,
  wait for the checks, merge it, and say so in the comment. Undoing doesn't count toward the
  limits.
- Tell the owner in the comment what was merged or undone, in one or two plain lines.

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
