# 0016: Autopilot (self-improving champion/challenger loop)

**Status:** accepted (2026-12-05)

## Why
The owner wants a hands-off system: keep testing model variations, measure them honestly,
run promising ones on paper, switch to the best automatically, and report on Discord. Until
now, research and optimizer runs had to be started by hand. Their suggestions also tended to
drop most indicators, so later runs that started from those suggestions explored less and
less. See `docs/AUTOPILOT.md` for the full plan.

## Decision
- **Reuse, don't rebuild.**
  - Experiments are ordinary `OptimizerRun`/`ResearchRun` rows created by the orchestrator,
    so they show up on the existing pages and use the same checks.
  - The live test is an ordinary auto `PaperAccount` per challenger.
  - The champion is an ordinary `ModelProfile` ("Autopilot") whose versions are append-only.
- **Tables:**
  - `autopilot_settings`: one row per user. Holds the on/off switch, universe, currency, cash,
    and the champion's profile and paper account.
  - `autopilot_candidates`: source, status, the optimizer/research runs, config, strategy,
    validation and paper metrics, gate results, and the profile and paper account it gets.
  - `autopilot_log`: every decision, with a plain-words reason.
- **Candidate statuses:**
  - `researching` → `optimizing` → `validated` → `paper` → `promoted`
  - from any of these: `rejected` or `retired`
- **Sources rotate** through `tweak`, `fresh` (`all_on`), `research` and `classic`, so the
  search can't narrow itself. The rotation lives in a pure function (`autopilot/plan.py`) that
  is tested.
- **Gates:**
  - the optimizer's `acceptance()` checks, plus drawdown at most 25%, and no trial-sized run;
  - then paper trading for at least 63 sessions;
  - a moving-block bootstrap (block 5, 2,000 draws, fixed seed) on daily return differences
    against the champion's paper account (at least 0.90) and the index (at least 0.80);
  - early reject below 0.10, retire after 252 sessions.
  - The thresholds are constants in `autopilot/gates.py`, so they can be tested and changed
    in one place.
- **News/social** have no history, so their combined category weight in a challenger is capped
  at 10% (`cap_untested`).
- **Schedule:**
  - `autopilot_tick` runs after `paper_trading` and on a cron.
  - Weeknights start quick deep runs; weekends start full runs with indicator settings, or
    research then optimize.
  - It never starts a run while the user's own optimizer or research run is waiting or
    running.
- **Summaries:**
  - `alert_events` with kind `autopilot`, keys `autopilot:daily:<date>`,
    `autopilot:weekly:<iso-week>` and `autopilot:monthly:<yyyy-mm>`.
  - They are sent as whole texts, like the briefing.

## Consequences
- The bar rises over time: deflated Sharpe counts every trial, so Autopilot's own searching
  makes promotion harder. This is intended. It protects against finding a model that won by
  luck.
- Each challenger in paper adds one profile to nightly scoring. At most three at once.
- Promotions take at least about three months of paper trading. The first champion is the
  owner's chosen model, so Autopilot is useful from day one but changes models slowly.
- The holdout years stay untouched by Autopilot.
