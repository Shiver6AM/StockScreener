# 0019: Realistic trading pace, fair gates and a steadier search

Date: 2026-12-12. Status: accepted.

## Context

The owner's export of the first Autopilot week showed:

- Five challengers, all rejected. All five failed "beats the index", "Sharpe at least the
  index's", "costs doubled" and "drawdown at most 25%".
- The validation years (2020–2023) include the COVID crash, when the S&P 500 fell about a
  third. No stock picker can stay within 25% there.
- The champion (the starting model) returned about 5%/yr on validation against the index's
  12%. Challengers reached 11.6%, a large step up, but were rejected because they missed the
  index by about half a point.
- The weights swung between runs (valuation 14% → 47%; four fundamental groups to zero). The
  deep search's in-sample t was about 4, but the year-by-year (walk-forward) check gave t 0.23
  to 1.2.
- Two "fresh" runs were identical (the same seed and start).
- Random portfolios had a median Sharpe of about −3. Their scores were reshuffled every day,
  so they sold almost daily and paid the 1.5% conversion fee each time. "Beats 95% of random
  portfolios" was therefore meaningless.
- The saved strategy dropped the risk rules the optimizer had kept, and the TFSA dividend tax.

The owner confirmed the costs are realistic: $9.99 a trade, and about 1.5% per currency
conversion. They want models that trade like a sensible long-term plan for a TFSA. Frequent
trading costs money and can make the CRA treat gains as business income. They did not want a
separate "TFSA plan" feature, only this context reflected in how models are searched and
judged.

## Decision

1. **Trading pace.**
   - `OptimizerSpec.max_trades_per_year`: rules settings above it (round trips a year,
     counted on design-year trades) can't be chosen.
   - Autopilot sets 20, and the validation gate checks the same limit.
   - The long-term rules grid now has 10–20 positions, reviews every 5, 21 or 63 sessions,
     and holds of 126–504 sessions.
   - The minimum-hold overlay is 63 sessions for long-term models.
   - Classic recipes are long-term.
   - Simulations use the champion's cash, so a fixed commission weighs what it really does.
2. **Fair drawdown.**
   - The limit is 25%, or the index's own fall over the same period plus 5 points, whichever
     is larger.
   - This applies on validation (`bench_max_drawdown`) and on paper.
3. **Champion as the yardstick.**
   - `OptimizerSpec.champion` and `champion_strategy`: pass 2 scores the champion instead of
     the starting model, and the checks run it with its own rules.
   - A challenger passes if every reliability check passes and either every goal check
     passes (tier "index") or it clearly beats the champion (tier "champion").
   - "Clearly beats" means at least 1%/yr more return and a Sharpe at least as high on
     validation, and still more return with costs doubled.
   - Paper promotion needs a 90% chance of beating the champion. Beating the index is
     reported, and stays required for the real-money readiness bar.
4. **Random portfolios.** Each stock trades on another stock's scores, paired at random for
   63 sessions at a time, so random portfolios trade at a realistic pace.
5. **Steadier weights.**
   - The deep search's weights are selectable only when the walk-forward favours them (mean
     difference above 0, t ≥ 1).
   - The chosen point moves half way from the starting model (after the existing shrink).
   - Every group keeps at least 0.25 weight.
   - Leave-one-group-out candidates are reported but no longer chosen.
6. **No repeats.** `OptimizerSpec.seed` drives the deep search's random points; Autopilot
   uses the candidate id.
7. **Bug fix.** `recommended_strategy` carries the kept risk rules and the dividend tax.

## Consequences

- Progress is gradual: a challenger can replace a weak champion before anything beats the
  index, and the weights move in steps. The UI and summaries say plainly whether the
  champion beats the index.
- Fewer rules settings are tried, so long-term runs are faster.
- Old runs keep their stored summaries. The new checks apply to runs started from now on.
- Look-ahead: the pace limit uses design-year trades only, and the walk-forward uses design
  years only. `tests/lookahead/test_optimizer_pit.py` covers an Autopilot-style run.
