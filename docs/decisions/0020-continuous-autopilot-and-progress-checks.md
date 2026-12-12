# 0020: Continuous Autopilot runs and automatic progress checks

Date: 2026-12-12. Status: accepted.

## Context

Autopilot started one experiment a night: quick runs on weeknights, full runs on weekends.
The owner expects it to take many runs to find a good model. They asked for Autopilot to
run constantly within the free plan's limits, with full runs if those do better. They also
asked for continuous analysis of whether Autopilot is working toward the goal.

- **Cost of running more.** Experiments read prices already in the database: no network
  traffic. The limits are CPU and memory, and the app's own nightly jobs, which must not be
  delayed.
- **Run times** in the first week: full runs with indicator settings took 1.8–2.5 hours;
  quick runs 1–1.9 hours.
- **Quick vs full.** Full runs search five times as many weightings (2,000 random points
  against 400, more guided starts and sweeps) and a larger rules grid. Their time cost is
  modest.

## Decision

1. **Every run is full**, with indicator settings. Research stays weekend-only.
2. **Back to back.**
   - `launch` starts the next experiment whenever none is running and `plan.fits` says it
     will end before a protected window: weekdays 17:00–23:30, Saturday 11:15–13:45, Sunday
     10:45–15:30 (Toronto).
   - The expected length is the median of the last five runs × 1.15 (3 hours with no record).
   - `autopilot_tick` runs every 30 minutes and is queued after every research or optimizer
     run.
   - A per-user Postgres advisory lock stops two ticks from both launching.
   - Guards: at most 12 runs a day, and a 6-hour pause after three failed runs in a row.
3. **Lower priority for pool workers.** `resources.background_priority` (nice 10) is applied
   in the process-pool initialisers of the optimizer and research passes, so pages and
   nightly jobs keep their speed.
4. **Progress checks** (`autopilot/progress.py`, pure).
   - `assess` turns the challenger records and the champion's record into eight findings
     (ok / watch / problem), a one-line verdict, and the best validation result over time.
   - They are shown on the Autopilot page, added to the weekly and monthly summaries,
     served at `GET /autopilot/progress`, and included in the export.
   - Each problem is sent to Discord once per ISO week.
   - They are deterministic rules, not an AI review: free, always on, and explainable. A
     periodic Claude review of the export can come on top.

## Consequences

- About 6–8 experiments a day instead of one. The trials count, and so the deflated-Sharpe
  bar, rises faster. That is intended: it protects against finding a lucky model by trying
  many.
- The paper slots (3) become the bottleneck for promotion. Validated challengers wait,
  ranked by their validation result.
- CPU use rises well above Oracle's idle-reclaim threshold, so the idle guard is no longer
  a concern.
