# 0022: Search memory, broad to narrow

Status: accepted (2026-12-13)

## Context

Each Autopilot run searched thousands of weightings, but apart from promoting a champion,
nothing it learned reached the next run. While the champion stays the same, fine-tune runs
repeated the same search with different random points. The owner expects the system to go
from broad searches to narrower ones, carrying forward what earlier runs found. Separately,
the deflated-Sharpe check counted only the current run's trials, so testing more across runs
never raised the bar for luck.

## Decision

- Each deep search passes on its 5 best weightings (by plateau, with design IC) and every
  knob's one-at-a-time IC range. They are stored compactly in `summary.deep.memory`, outside
  the summary's size budget.
- Autopilot builds a memory (`optimize/memory.build`) from the newest 10 finished runs on the
  same data: stock list, design and validation years, every stock. It does this whether those
  runs passed or failed. The memory goes into `OptimizerSpec.memory`.
- The deep search:
  - starts extra guided searches from the remembered weightings (2, rising to 5);
  - sweeps and pairs the knobs that mattered first;
  - moves part of its random budget to points near the remembered plateaus. That share grows
    with the number of earlier runs, up to two thirds after 10 runs. A third always explores
    the whole grid.
- Remembered and nearby points are guided points. The walk-forward, which judges "pick the
  best from earlier years", uses unguided points only.
- Only design-year numbers enter the memory. A validation result, rejection or near miss never
  steers a search; otherwise the validation years would become part of the search.
- `OptimizerSpec.prior_trials` = earlier runs' trading-rule trials on the same data. The
  deflated Sharpe's expected best-by-luck uses this run's trials plus these.

## Consequences

- Runs build on each other, and the search concentrates where earlier runs found broad
  plateaus, while still exploring.
- Narrowing on the same history fits it more closely, so the checks on unseen years and paper
  trading matter more. The deflated Sharpe now gets slowly stricter (the expected best by
  luck grows with the logarithm of the trial count).
- Runs from before this change have no stored memory. The memory starts filling with the
  first run after deployment.
- Next (ADR 0023): a walk-forward judge, so promotions rest on many unseen years instead of
  one block.
