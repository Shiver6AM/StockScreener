# 0018: Machine-learning challengers (Autopilot A3)

**Status:** accepted (2026-12-06)

## Why
Weighted sums can't express combinations ("momentum helps, but only when the trend is up").
The research kit (ADR 0007) already compares gradient-boosted trees with linear models, but only
as an analysis. A3 makes a tree model a real model: scored nightly, backtested, paper-traded
and promoted by Autopilot through the same gates as weighted models.

## Decision
- **The trees live in the model config.** `ModelConfig.ml` (`scoring/ml.py`, `MlModel`) holds
  the trees as plain arrays. Each node has a feature, a threshold, a missing-value direction,
  its children and a value. It also holds the baseline, the scale, each signal's importance
  and how the model was trained.
  - No pickles, no scikit-learn at scoring time.
  - Versions stay append-only JSON (about 100 KB each), so rule 9 holds.
- **Same `score()` everywhere.** With `ml` set, `score()` reads every signal the way `all_on`
  does (`engine.readings`, rounded to 4 decimals), runs the trees, and maps the prediction to
  the composite: `50 + 50 × (prediction − expected) / scale`, clipped to 0..100. Here
  `expected` is the trees' average and `scale` is 3 standard deviations of the training
  predictions.
  - Live scores, score history, backtests, paper trading and the optimizer all go through it.
  - Thresholds, rules (confidence, liquidity, earnings blackout) and the risk rules work
    unchanged.
- **Explanations.** Each prediction is split by following its path through each tree.
  - Each split credits the change in the node's average to the signal it tested (the Saabas
    method). Internal-node averages are recomputed from leaf counts.
  - The parts add up exactly, so the breakdown still sums to composite − 50.
  - Category scores are the sum of their signals' parts.
  - Coverage is the importance share of signals present.
  - Importance is each signal's mean absolute part on up to 5,000 training rows.
- **Training is an optimizer mode** (`OptimizerSpec.ml`, `optimize/ml.py`).
  - Pass 1 also records every signal's reading (`sig:` columns).
  - scikit-learn's `HistGradientBoostingRegressor` learns from the design years only:
    - 150 trees, up to 8 leaves each, learning rate 0.05, L2 1.0, at least 500 rows a leaf;
    - no early stopping; seed 7; at most 200k rows.
    - Target: the forward-return percentile within date and market.
    - Features: every signal with history; news and social are never features.
  - The trees are copied out and must reproduce scikit-learn's predictions (atol 1e-9) before
    use.
  - The model is the candidate "ml". It is always the one chosen, because its design IC is
    in-sample. It then goes through the usual rules search, risk-rule stage and acceptance
    checks on the validation years. It counts as a trial.
  - The deep search is off in this mode.
- **Guards.**
  - A weight search on a machine-learning model is refused, because its weights aren't used.
    Ticking the option retrains it instead.
  - The model editor shows only its ratings and rules, plus what it leans on. The indicator
    settings are hidden, because the trees learned from the readings as they were.
- **Autopilot.**
  - New source `ml` in the rotation: tweak → fresh → ml → research (weekends) → classic.
  - A machine-learning champion is fine-tuned by retraining (tweak = ml run).
  - fresh and classic start from weights again (`all_on` drops the trees).
  - The "why trust it" text describes the trees and their top signals.

## Look-ahead
- `tests/lookahead/test_optimizer_pit.py::test_later_data_never_changes_the_trained_model`
  changes everything after the last design session. The trained trees, their scale and
  importance, and every design-year choice must stay identical.
- `test_scoring_pit` includes a tree model.
- `tests/unit/test_ml.py` checks:
  - the copied trees match scikit-learn;
  - the parts add up;
  - the composites the optimizer judged equal what `score()` gives later.

## Not done
- No hyperparameter search: one fixed, conservative setting avoids adding trials.
- No retraining schedule beyond Autopilot's rotation.
- No cross-sectional (percentile) features, because a stock is scored on its own.
