# 0025: Skip experiments that would repeat a recent result

Status: accepted (2026-12-18, owner's choice)

## Context

Autopilot rotates through its sources (ADR 0016, 0020): fine-tune, fresh search, machine
learning, research on weekends, classic recipes. Each run is seeded with its candidate id so
no two deep searches try the same random points (ADR 0019). A machine-learning run doesn't
use that seed: the trees are trained with a fixed seed, and the trading-rule search and the
checks use fixed seeds too. With the same settings, champion and rules it reproduces the
previous run exactly, so each of its turns spent about two hours learning a known answer.

Two ways out were possible. Passing the seed to the training would make each run a new draw
of a noisy model. That turns repeats into re-rolls until one happens to pass the validation
years, which quietly makes those years training data. Skipping a run whose inputs haven't
changed doesn't have that problem.

## Decision

- `plan.inputs_key` fingerprints what decides a run's result: its optimizer settings without
  the seed, `prior_trials` (it only raises the deflated-Sharpe bar, so a rerun of a rejected
  run can't pass because of it) and the search memory (machine-learning runs don't use it),
  plus the model it starts from (which also holds the champion's settings). Runs whose
  result depends on the seed (deep search) have no fingerprint and always run.
- When a source's turn comes and an Autopilot optimizer run with the same fingerprint
  finished in the last 7 days (`REPEAT_AFTER`), `launch` skips that source and starts the
  next one in the rotation. The launch log names the skipped source and the run it repeats.
- Data and code changes aren't in the fingerprint, so a skipped source runs again once the
  7 days have passed.

## Consequences

- The time goes to experiments that can find something new. Nothing about how a run is
  built or judged changes; the gates and the holdout are untouched.
- A change in the champion, its trading rules or Autopilot's settings changes the
  fingerprint, so the machine-learning model is retrained at once.
- A code change to the machine-learning model takes effect within 7 days at the latest.
