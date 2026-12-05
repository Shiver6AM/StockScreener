# 0017: Risk rules (Autopilot A2)

**Status:** accepted (2026-12-05)

## Why
The owner can stand roughly a 25% drop, wants a diversified portfolio and few trades, and plans
to trade in a TFSA. Until now, trading rules only knew ratings, scores, stops and holding
time. There was nothing for a falling market, sector crowding or trading costs, and no TFSA
tax.

## Decision
- **New `StrategyConfig` fields.** All are off by default, so existing backtests, paper
  accounts and saved strategies behave exactly as before:
  - `market_filter_days` and `market_filter_sell_pct`: the bad-market rule. While a market's
    index (SPY for US, XIU for TSX, dividend-adjusted) closes below its average of the last N
    sessions (that day included), no new buys in that market. On the first day it dips below,
    sell `sell_pct`% of that market's holdings, lowest score first, rounded up. The trim
    happens once per dip, not every day.
  - `max_position_pct`: caps each new buy on top of the equal slot.
  - `max_per_sector`: counts what is held or being bought. Stocks without a sector count as
    their own sector.
  - `min_hold_sessions`: rating and score sells wait until a holding is this old. Stops, profit
    targets, the maximum hold and the bad-market trim still apply.
  - `us_dividend_withholding_pct`: applies to US-listed stocks.
    - Backtests take it from the dividend yield in the stored bars (`PriceSeries.div_yield`),
      because the adjusted prices already include the dividend.
    - Paper accounts take it from each dividend paid.
    - It is reported as the `withholding` cost.
    - The index line is not taxed, which is conservative for the strategy.
- **One shared module.** `backtest/risk.py` (pure) holds the rules, and both
  `backtest/simulate` and `paper/engine.decide`/`run_session` call it, so a backtest and a
  paper account follow the same rules. Paper reads the index state with
  `paper/service.market_regimes`, from stored bars up to the decision day.
- **Look-ahead.** The state at day d uses index closes up to and including d, which are known
  at d's close when decisions are made. Tested in `tests/lookahead/test_risk_pit.py`: changing
  later index prices changes no earlier order.
- **Optimizer.** After the buy/sell cutoffs, it tries the chosen rules with each combination of
  three add-ons on the design years:
  - the bad-market rule at 200 days;
  - a sector limit of max(2, positions/4);
  - a 10-day minimum hold.

  An add-on is kept only if it beats the plain rules by 0.05 Sharpe (`OVERLAY_MARGIN`), so
  noise doesn't add rules. These trials count toward the deflated Sharpe like every other.
  Its `us_dividend_withholding_pct` comes from the spec.
- **Autopilot.**
  - Its accounts and optimizer runs count the 15% TFSA tax.
  - The champion starts with the bad-market rule (200 days, sell half), which the owner
    approved on 2026-12-05.
  - Challengers keep a rule only if the optimizer found it helps.

## Consequences
- The bad-market rule gives up some return in choppy markets that dip and recover; its benefit
  is in long slides. The optimizer's design-year test decides per model.
- The per-stock cap only limits new buys. A winner can still grow past it; trimming winners
  would add trades.
