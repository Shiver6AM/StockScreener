# 0026: An experiment that applies what the searches learned

Status: accepted (2026-12-21, owner's choice)

## Context

After about 60 Autopilot experiments, the deep searches' one-knob-at-a-time sweeps agree run
after run on the design years:
- growth does better turned down;
- valuation, profitability and short-term reversal do better turned up;
- technicals do better with a smaller share than fundamentals.

The runs barely act on these findings. A deep search moves only half way toward a shrunk
peak (`deep.settle`, `deep.shrink`), and only when the design-year walk-forward backs it
(ADR 0019). So most runs make the same small change, and about six in ten experiments give
exactly the same result as before.

## Decision

- A new deep-search mode, `OptimizerSpec.deep_pick = "lessons"` (`deep.lessons`):
  - every knob is set at once to the value that did best moved alone, with the rest at the
    starting model;
  - a knob whose best doesn't beat the model's own value by `LESSON_MIN` keeps its value;
  - every group keeps at least the usual floor.
- The weighting is tested as it is: no half-way move, and no walk-forward support needed.
  The year-by-year judge (ADR 0023) and the usual checks decide.
- **No look-ahead.** The lessons come from all design years, so using that one weighting in
  the judge's early years would let them see later data. Instead the same rule is re-applied
  for each judge year, on the months whose forward returns were known before it began
  (`deep.lesson_picks`). The design-year walk-forward is reported the same way.
  `tests/lookahead/test_judge_pit.py` covers this.
- A lessons run has no random or guided points and no search memory, so its result doesn't
  depend on the seed.
  - `plan.inputs_key` fingerprints it, and ADR 0025 skips a repeat within 7 days.
  - Its pairs and one-at-a-time results still feed the review file.
- Autopilot source `lessons` starts from the champion and runs second in the rotation:
  tweak → lessons → fresh → ml → research (weekends) → classic.

## Consequences

- The consistent findings get a full, honest test instead of a half step.
- If the lessons model also loses to the index year by year, that is evidence that these
  free signals hold little edge after costs, not a reason to loosen a check.
- A lessons weighting can be extreme, for example a group at its floor. The group floor, the
  checks and the paper stage still apply before anything trades.
- Nothing about the gates, the holdout or the other sources changes.
