# 0009: Deep search over weights (R10a)

**Status:** accepted (2026-12-04)

## Why
R5 (ADR 0008) judges only about two dozen weightings. The owner wants to see how each knob
changes results and to find the best balance inside technical, so R10 was approved
(`docs/MODEL_OPTIMIZATION.md` §12). R10a covers the weights; R10b (indicator settings) is next.

## Fast re-scoring, checked against `score()`
Running `score()` thousands of times per stock-day is too slow. With `deep: true`, pass 1 also
captures, through the `PointInTimeView` only, every reading the technical and fundamental
categories use (`optimize/fast.py`): each continuous signal's latest fresh reading, each event
signal's faded sum at a few half-lives (½×, 1×, 2×, 4× the model's own), and whether each
category has fresh data. `Readings.composite` rebuilds `score()`'s composite from these with the
same arithmetic (renormalising over present signals, groups and categories; event groups capped
at ±1 and counted only when the category has data).

`score()` stays the only scoring function for anything that trades: the chosen weighting is
scored daily with `score()` in pass 2 and simulated as usual. The fast path is only used to
*judge* weightings by IC, and it is checked on every run: pass 1 also scores the current model
(news left out) with `score()`, and if more than 0.5% of stock-days differ by more than 0.1
point the deep search is skipped with a message. Unit tests compare the two for random
weightings on both default models.

## What is searched
Knobs: technical's share of technical + fundamental (their total weight is kept, so news keeps
its share), every technical and fundamental group weight, every signal weight in groups with
more than one signal, and each event group's half-life. Weights move on a grid (0, 0.25, 0.5,
1, 1.5, 2, 3 plus the current value). Freshness limits, cutoffs and rules are unchanged. News
isn't searched (no history).

## How it chooses (design years only)
1. Each knob alone (sensitivity curves). 2. Random points on the grids (400 quick / 2,000
full), then one-knob-at-a-time improvement from the best few. 3. Pair heatmaps for the four
most influential knobs. 4. Among the best points, the one with the best average over itself
and its one-step neighbours (plateau), then shrunk halfway toward equal weights (zeros stay
zero; the split halfway back toward the current model's). The result joins R5's candidates as
"Deep search" and must still beat the current model by R5's IC rule, then pass the rules search
and checks. Every weighting tried counts as a trial, so the deflated Sharpe is stricter.

Walk-forward (reported, not used to choose): for each design year after the first four, the
best of the *unguided* points (sensitivity + random) by earlier years only, scored on that
year against the current model. The guided points are left out because they were steered by
the full design period.

`tests/lookahead/test_optimizer_pit.py` changes everything after the last design session and
requires every sensitivity curve, pair heatmap, top point, plateau and the chosen weighting to
stay identical.

## Cost
On a full S&P 500 run, pass 1 stores about 170 extra readings per stock-day (Float32), a few
hundred MB. Each weighting costs a vectorised re-scoring plus a per-day rank correlation;
group scores are cached, so one-knob moves are cheap. Measured on synthetic data of full S&P 500
size (500 stocks x 950 sample days, 61 knobs): about 0.1 s per one-knob move and 0.16 s per
random point on one core, so about 5 minutes (quick) or 17 minutes (full) of searching, plus
about 15% more pass-1 scoring for the captured readings. Allow roughly 10-30 minutes (quick) or
30-90 minutes (full) on the ARM server.
