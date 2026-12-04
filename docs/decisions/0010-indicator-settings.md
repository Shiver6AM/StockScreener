# 0010: Indicator settings in the model, searched by the deep search (R10b)

**Status:** accepted (2026-12-04)

## Why
R10 (`docs/MODEL_OPTIMIZATION.md` §12) was approved to find the best balance inside technical.
R10a (ADR 0009) searches the weights. The indicators' own lengths and thresholds (RSI 14, MACD
12/26/9, the 200-day average, the 52-week window, ...) were fixed in `technicals/`, so nothing
could test them, and a backtest couldn't use anything else.

## Settings live in the model
`technicals/settings.py` defines `TechnicalSettings` (15 settings, validated: MACD fast <
slow, long average > 50 days). `ModelConfig.technicals` holds one, so settings are versioned
with the model and never overwritten (rule 9). The defaults are the old fixed values, and
versions saved before this change load with them, so nothing existing changes (checked against
the old output in `tests/unit/test_technical_settings.py`).

Signal names and indicator columns keep their names (`momentum.rsi14` is "the RSI signal" at
the model's length), so weights, the catalog, the glossary and stored data are unchanged.
`AFFECTS` lists which signals each setting changes; a test checks that each setting changes
those and nothing else. The SMA-50, ATR, ADX and other settings that only feed charts stay
fixed.

## Where signals come from
- **Nightly job:** unchanged, stores signals with the defaults.
- **Backtests and the optimizer:** already rebuild signals from the full price history per
  stock; `build_pit` now passes the model's settings.
- **Live scores** (`scoring.data.load_pit_data`): for a model with non-default settings, the
  technical signals are recomputed from stored prices (bars up to `until`, rows kept only if
  `available_at <= until`) and replace the stored ones. This costs a price load and about
  0.05 s of computing per stock. One load never mixes settings.
- **Charts** on the stock page show the defaults.

Causality: `tests/lookahead/test_signal_causality.py` runs for the defaults and for a set
with every setting changed. An integration test checks live recomputation, and that later
bars and stored technical rows don't leak in.

## Searching them
`"deep_indicators": true` (Optimizer page: **Also try indicator settings**; CLI
`--deep-indicators`) turns on the deep search and adds 13 knobs `ind:<setting>` (MACD's three
lengths are one knob), each with a few usual choices plus the model's own value
(`optimize/fast.OPTIONS`). The value of a knob is the option's index.

Rebuilding everything per combination would be far too slow. Because each setting changes only
its own signals, pass 1 computes, per stock, one extra signal history per option (37 in all,
about 2 s per stock over 20 years) and captures only the affected signals' readings, as extra
columns (`<reading>~ind:<name>#<i>`). The fast composite reads the column for each signal's
chosen option. Combinations are exact: two settings never touch the same signal. The fast
composite is checked against `score()` with random indicator settings in unit tests, and every
run checks it for the current model.

Indicator knobs take part in every step (sensitivity, random and guided search, pairs,
plateau, walk-forward). Shrinking toward equal weights leaves them alone. The chosen
settings become part of the suggested version, and pass 2 rebuilds its signals with them and
scores with `score()` before any simulation. Each point tried counts as a trial.

`tests/lookahead/test_optimizer_pit.py` runs the deep search with indicators too and requires
every result to stay identical when data after the design years changes.

## Cost
About 2 s more per stock in pass 1 (measured on 20 years of bars) plus the affected signals'
readings captured once per option; the search grows by 13 knobs. Roughly 10-30 minutes more on the S&P 500.
