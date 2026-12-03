# 0008: Optimizer (R5)

**Status:** accepted (2026-12-03)

## What it searches, and on what
An optimizer run tunes two things on the **design years** only: the model's weights and the
trading rules (stocks held, how often to look for buys, stop loss, longest hold, buy/sell score
cutoffs). Validation years are used only for checks. The holdout years are never touched (R6,
the holdout lock, isn't built; `validation_end` defaults to the research kit's 2023).

## Weights: a short list judged by IC, not a free search
Weights are picked from about two dozen candidates (current, research suggestion, tech/fund
mixes, leave-one-group-out). Each is judged by its composite IC on sampled days. A free
search over every weight would overfit and needs far more scoring than the server can afford.
A candidate replaces the current weights only if it beats them by ≥ 0.005 IC with paired t > 2.
Stress versions (±20% per category) report sensitivity and are never chosen.

## Rules: real simulations, chosen from a plateau
Each rules setting is a full `backtest.simulate` run (next-open fills, stops, costs, CAD/USD),
so the result means what a Backtest Lab run means. To try several buy/sell cutoffs without
rescoring, the chosen weights are scored once with a low Buy threshold. Each trial then sets
`min_entry_score` / `exit_below_score`. Entry still requires a Buy rating, so the model's
vetoes (confidence, liquidity, earnings blackout) apply as live. For past years the news
category is set to weight 0 (`search.for_history`): news exists only from when the app started
collecting it, so counting it understated confidence and the rule made every rating Hold (no
trades at all). Confidence is then measured on technicals and fundamentals where they exist.
The composite is unchanged (a missing category already counts for nothing), and the suggested
model keeps its news weights. The winner is the setting
with the best average of itself and its grid neighbours, not the single best cell.

## Overfitting checks are part of the result
Deflated Sharpe (over all rule trials), PBO by combinatorially symmetric cross-validation,
block bootstrap, leave-one-year-out, costs ×2, the current model, and random portfolios (each
day's scores dealt at random among the same stocks). §6 of MODEL_OPTIMIZATION.md is reported
as pass/fail. Every setting tried is added to the user's trial count, which later reports use.

## Nothing changes by itself
The run stores a suggested model (weights + cutoffs as thresholds) and a recommended
`StrategyConfig`. Saving creates a new model version (ADR 0005: versions are append-only).
The page can start a validation-year backtest with the rules.

## Costs and safety
Two scoring passes (sampled days × candidates, then daily × 2 configs) run in worker
processes in DB batches of 25. Simulations run in a spawn process pool with `BACKTEST_WORKERS`
workers. One run at a time per user, with a 24 h job timeout; interrupted runs are re-queued
when the worker starts.

## Look-ahead test
`tests/lookahead/test_optimizer_pit.py` perturbs everything after the last design session and
requires identical chosen weights, design IC table, design simulations, heatmaps, chosen rules,
cutoffs, suggested model and recommended rules, while the validation checks do change.
