# 0024: Autonomous maintenance by the daily reviewer

Status: accepted (2026-12-14)

## Context

A scheduled Claude session reviews Autopilot's results every day (ADR 0021). It could open
pull requests but never merge them. The owner wants the system to run and improve on its own,
and has asked for whatever guardrails are needed to keep the results honest and useful.
Merging to `main` deploys to the server once the checks pass.

The main danger isn't a bad deploy: paper trading only, and changes can be reverted. The
danger is a loop that changes the method because of recent test results. That turns the
validation years, the walk-forward judge and paper trading into training data, and the
system then looks better than it is.

## Decision

The reviewer may merge its own pull requests under the rules in `docs/AUTOPILOT.md`
("Autonomous maintenance"):

- **Fixes:** at most one a day. These cover crashes, stuck or failed runs, broken checks and
  reports.
- **Method changes:** at most one in 30 days. These cover new signals, search knobs and
  search steps. Each must be justified only by design-year evidence or published research,
  never by validation, walk-forward, paper or holdout results.
- **Owner only:** loosening a gate or threshold; weakening look-ahead or other tests; the
  holdout; real trading and unapproved phases; `.env`, `infra/`, workflows and dependencies;
  destructive migrations; force-pushes.
- **Before merging:** each change has tests and docs, the full suite passes (integration
  included), and all 4 GitHub checks pass. Each merge is recorded in `maintenance/ledger.md`
  in the private review repository.
- **Undo:** the next review reverts a change if the server stops sending the review file for
  more than 18 hours, or if runs start failing after it.
- **Stop switch:** an owner comment "pause" on the "Autopilot reviews" issue stops merging
  until "resume".

## Consequences

- The app keeps itself working and improves slowly without the owner's involvement.
- Method changes are spaced out, and they never react to recent results. The unseen data
  (new paper trading days) therefore stays a fair test.
- The public repository gets pull requests written in general terms, never with review data.
- The owner can stop it at any time: the issue comment, or disabling the scheduled task.
