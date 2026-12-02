# 0005: Scoring model and model editor (Phase 4)

**Status:** accepted (Phase 4)

## One pure function
`scoring.engine.score(security, as_of, view, config)` is used for live scores, score history,
the stored screener scores and (Phase 5) backtests. It reads data only through
`scoring.pit.PointInTimeView`, which returns rows with `available_at <= as_of` (signals, news,
prices, FX, earnings dates). The loader (`scoring.data.load_pit_data`) filters on the same rule.
`tests/lookahead` checks that adding any "future" data never changes a score, and that a history
point equals the live score computed at that close.

## Composite
- Hierarchy: category (technical, fundamental, news) → group (trend, momentum, valuation, news
  events, …) → signal. Weights are relative within each level; 0 switches off.
- **Continuous** groups: weighted average of the latest reading of each signal (ignored if older
  than the model's freshness limit).
- **Event** groups: recent events, each faded by `0.5^(age/half-life)`, summed and capped at ±1.
  A category with data but no recent events scores 0 for that group (nothing happened).
- **News** sentiment/attention are recomputed from the articles at `as_of` (not read from the
  stored daily signals), so a model's own outlet/writer weights and its half-life apply.
- Composite = 50 + 50 × weighted category average (0–100). Each signal's contribution is reported
  in points and they add up exactly to composite − 50.
- **Missing data** is left out (weights renormalized) and lowers *coverage*.
- **Confidence** = 100 × coverage × (0.5 + 0.5 × agreement), where agreement = |Σ group points| /
  Σ |group points|.
- **Rules** (can only hold a rating back to Hold): earnings blackout (Buy → Hold within N days of
  a known earnings date), minimum average traded value in USD (CAD converted with point-in-time
  Bank of Canada rates), minimum confidence.
- An earnings date counts as known 14 days before it happened (or when we saw it on the calendar,
  if earlier), since free sources don't record announcement times.

## Profiles and versions
- `model_profiles` (per user) and `model_versions` (append-only JSON `ModelConfig`, validated with
  Pydantic). Saving or rolling back always adds a version; nothing is overwritten.
- Each user starts with **Swing (days to weeks)** and **Long-term (~18 months)**.
- `scores` hypertable: one row per (model version, security, session), written by
  `score_universe_job` (weekdays 21:45 and Saturdays 11:40 Toronto, and after a model is saved).
  A new version back-fills its last 10 sessions so the screener and 1-week changes work at once.
- Live views (stock page, watchlist, preview) score on request with everything public *now*,
  including news since the close.

## Deferred
- Social sentiment category (Phase 6) and credibility-based weights.
- ML-learned weights (Phase 8), shown next to the manual model.
