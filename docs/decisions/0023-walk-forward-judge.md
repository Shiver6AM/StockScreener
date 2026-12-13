# 0023: Walk-forward judge

Status: accepted (2026-12-13)

## Context

A challenger was judged mainly on four validation years (2020 to 2023): one block, one market
mood. A good method can lose in those four years by bad luck, and a lucky one can win. The
owner wants a model that can be expected to beat the index, so the judge needs many unseen
years, not one block. The search memory (ADR 0022) makes searches narrower, which fits the
history more closely and makes an honest judge more important.

## Decision

- **Re-tune each year, test on that year** (`optimize/judge.py`, `deep.picks`). Test years run
  from the fifth design year to the last validation year. The holdout is never used. For each
  test year:
  - Pick the deep search's weighting with the best mean IC on months whose forward returns
    were all known before the year began. The last weeks are dropped (`purge_days`).
  - Pick only among unguided points (random and one at a time). Guided points were steered by
    later years.
  - Set the cutoffs from the earlier years' scores: buy in the top 10%, sell below the top 30%.
  - Trade the year with fixed, plain rules (`judge.RULES`, the middle of the rules grid) and
    the run's costs. Nothing is tuned, so the rules can't have learned the year.
  - Scores between sample days are the earlier day's.
  - Buys are held back on the days the run's own series held them back (liquidity, earnings,
    confidence).
- **The design-year walk-forward is unchanged in purpose.** It decides whether the deep search's
  weights are usable, so it still reads design months only. It now uses the same purge.
- **Gate** (`autopilot/gates.validation_gate`). With at least 5 judged years, the goal ("beats
  the index") is:
  - on average above the index across the years;
  - above it in at least half the years;
  - t at least 1;
  - validation no more than 2%/yr behind the index.

  The four validation-only goal checks are still shown, as "info". All reliability checks
  still apply: random portfolios, IC, deflated Sharpe, PBO, drawdown and trading pace. Paper
  trading and the promotion test are unchanged.
- Runs without a deep search (machine-learning runs) keep the old goal.

## Consequences

- Promotions rest on about fifteen yearly tests of the method, each re-tuned as it would have
  been, instead of one four-year block.
- The judge tests the method (search, then pick), not the exact weights promoted. Those still
  face the validation years and paper trading.
- Validation years inform the judge's later folds (re-tuning for 2022 uses 2020 and 2021).
  That is honest for a walk-forward. They still never steer the chosen model or the search
  memory.
- The judge adds about one simulation per test year to each run (a few minutes on a full
  S&P 500 run).
