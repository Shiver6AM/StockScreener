# 0007: Research kit (R2 dataset, R4 scorecard, R8 machine learning)

**Status:** accepted (2026-12-03)

## One dataset, analysed without the database
A research run builds one table: a row per stock and sampled session, with every signal's
reading (`sig:`), raw values (`raw:`), the studied model's composite and categories, context,
and forward returns (`fwd*`). It's written as Parquet with a JSON sidecar (settings + model).
Everything after that (`research.analyze`) reads only that file, so the same analysis runs in
the worker, from the CLI, or on another computer (`stockscreener research analyze`), and
re-analysing doesn't rebuild the history.

## Same causal path as backtests and live scoring
Rows come from `backtest.history.build_pit` + `score()` on a `PointInTimeView`, twice per row:
once with the model as it is (composite, rating) and once with every group and signal at weight
1 (`config.all_on`), keeping the model's half-lives and freshness, so each signal reports the
reading the model would use. Labels are the only columns allowed to look ahead.
`tests/lookahead/test_research_pit.py` changes everything published after a cut-off and
requires every feature of earlier rows to stay identical, and labels to change only when their
window crosses the cut-off. Writing it found that the columns depended on which events happened
later; every catalog signal now always has a column.

## Honest comparisons
- Time splits (design / validation / holdout) with an embargo; the scorecard judges on design
  years only and checks validation once. The holdout stays out unless a run asks for it.
- Model comparison is a yearly walk-forward with expanding windows; signal selection is redone
  inside each fold from training data, so selection can't leak into the score.
- Features and targets are percentiles per date and market: comparable across years and
  markets, robust to outliers, and IC is a rank measure anyway.
- t-stats use Newey-West errors with lags for overlapping return windows (shared with
  `backtest.attribution`).
- Trees are compared with the same trees forbidden to combine signals: the gap is the value of
  interactions. They must beat the best linear model by ≥ 0.010 IC with paired t > 2 to count.

## Small outputs
`summary.json` keeps the numbers in a compact layout and drops detail (by year, regimes, decay,
quintiles, then dropped signals) until it fits in 30 KB, so it can be pasted into a chat.
`report.md` leads with the headline findings and states the trial count and warnings
(survivorship before 2016, no TSX membership history, holdout use).

## Suggestion, not automation
The suggested model only reweights groups and signals that had data. Flips become 0 because
weights can't be negative; the report lists them. News, thresholds and rules are untouched. It
becomes a model version only when the user saves it (versions are append-only, ADR 0005).

## Choices
- scikit-learn `HistGradientBoostingRegressor` and `Ridge`: wheels for linux/arm64 and Windows,
  no new service. Training rows are subsampled to 200k per fold.
- One research run at a time per worker and per user (CPU and memory), 12-hour job timeout;
  interrupted runs restart after a deploy, like backtests.
- Dataset files live in the `research` Docker volume (`RESEARCH_DIR`); deleting a run deletes
  its file.
