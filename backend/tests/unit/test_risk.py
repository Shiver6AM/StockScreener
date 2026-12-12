"""Risk rules (Autopilot A2): bad-market rule, per-stock and per-sector limits, minimum hold,
US dividend tax. Backtest and paper trading follow the same rules."""

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stockscreener.backtest import risk
from stockscreener.backtest.history import price_series
from stockscreener.markets import Market
from stockscreener.paper.engine import (
    AccountState,
    Bar,
    Costs,
    Holding,
    ScoreToday,
    Session,
    decide,
    run_session,
)
from tests.helpers import synthetic_bars
from tests.risk_helpers import DAYS, run, sec, strategy

N = len(DAYS)


def test_below_average_and_regime() -> None:
    assert risk.below_average([1, 2, 3], 5) is None  # not enough history: rule stays off
    assert risk.below_average([10, 10, 10, 7], 4) is True
    assert risk.below_average([10, 10, 10, 13], 4) is False
    r = risk.regime([10, 10, 10, 10, 7], 4)
    assert r.bad and r.turned
    r2 = risk.regime([10, 10, 10, 10, 7, 6], 4)
    assert r2.bad and not r2.turned


def test_trim_budget_pick_withheld() -> None:
    assert risk.trim({1: 60.0, 2: 80.0, 3: 50.0}, 50) == [3, 1]  # ceil(1.5) = 2, weakest first
    assert risk.trim({1: 60.0}, 0) == []
    st = strategy(max_positions=5, max_position_pct=10)
    assert risk.budget(st, 100_000, 50_000) == 10_000
    assert risk.budget(strategy(max_positions=5), 100_000, 15_000) == 15_000
    capped = strategy(max_per_sector=1)
    sectors = {1: "Tech", 2: "Tech", 3: "Energy", 4: None, 5: None}
    assert risk.pick([1, 2, 3, 4, 5], 4, capped, sectors, []) == [1, 3, 4, 5]
    assert risk.pick([2, 3], 2, capped, sectors, [1]) == [3]
    tfsa = strategy(us_dividend_withholding_pct=15)
    assert risk.withheld(tfsa, "US", 100) == 15
    assert risk.withheld(tfsa, "TSX", 100) == 0


def test_price_series_records_dividend_yield() -> None:
    bars = synthetic_bars(Market.US, date(2024, 1, 2), date(2024, 3, 1), prices=[100.0] * 40)
    bars = bars.with_columns(dividend=pd.Series([0.0] * 20 + [2.0] + [0.0] * 19).to_numpy())
    p = price_series(bars)
    assert p.div_yield is not None
    assert p.div_yield[20] == pytest.approx(0.02)
    assert p.div_yield.sum() == pytest.approx(0.02)


def test_market_filter_sells_and_stops_buying() -> None:
    # index steady for 30 sessions, then drops below its 20-session average and stays there
    index = [100.0] * 30 + [90.0] * (N - 30)
    secs = [sec(1, 80.0), sec(2, 70.0), sec(3, 60.0)]
    res = run(secs, strategy(market_filter_days=20, market_filter_sell_pct=50), index)
    market = [o for o in res.orders if o.reason == "market"]
    assert {o.security_id for o in market} == {3, 2}  # ceil(3 x 50%) = 2, weakest first
    assert all(o.decision_date == DAYS[30] for o in market)
    later_buys = [o for o in res.orders if o.side == "buy" and o.decision_date >= DAYS[30]]
    # no buys while the index is below its average (it recovers when the average catches up)
    bad_until = DAYS[30 + 18]  # on day 49 the 20 closes are all 90: no longer below
    assert not [o for o in later_buys if o.decision_date <= bad_until]
    off = run(secs, strategy(), index)
    assert not [o for o in off.orders if o.reason == "market"]


def test_sector_limit_and_position_cap() -> None:
    secs = [sec(1, 90.0, sector="Tech"), sec(2, 85.0, sector="Tech"), sec(3, 70.0, sector="Energy")]
    res = run(secs, strategy(max_per_sector=1))
    bought = {o.security_id for o in res.orders if o.side == "buy"}
    assert bought == {1, 3}
    capped = run(secs, strategy(max_position_pct=10))
    first = min(capped.trades, key=lambda t: t.entry_date)
    assert first.cost_base == pytest.approx(3_000)  # 10% of 30k, not a 10k slot


def test_min_hold_delays_rating_sells() -> None:
    score = [80.0] * 3 + [30.0] * (N - 3)  # bought day 0 (fills day 1), Strong Sell from day 3
    res = run([sec(1, score)], strategy(max_positions=1))
    sells = [o for o in res.orders if o.side == "sell"]
    assert sells[0].decision_date == DAYS[3]
    slow = run([sec(1, score)], strategy(max_positions=1, min_hold_sessions=10))
    s2 = [o for o in slow.orders if o.side == "sell"]
    assert s2[0].decision_date == DAYS[10]  # held 10 sessions by day 10's close


def test_us_dividend_tax_in_backtest() -> None:
    dy = [0.0] * N
    dy[20] = 0.02
    s = [sec(1, 80.0, div_yield=dy)]
    plain = run(s, strategy(max_positions=1))
    tfsa = run(s, strategy(max_positions=1, us_dividend_withholding_pct=15))
    tax = tfsa.costs["withholding"]
    assert tax == pytest.approx(30_000 * 0.02 * 0.15, rel=1e-6)
    assert plain.equity[-1].equity - tfsa.equity[-1].equity == pytest.approx(tax)
    assert "withholding" not in plain.costs


# --- paper trading follows the same rules -------------------------------------------------

DAY = date(2026, 3, 2)
OPEN = datetime(2026, 3, 2, 14, 30, tzinfo=UTC)


def _sc(sid: int, comp: float) -> ScoreToday:
    from stockscreener.scoring.config import Thresholds

    return ScoreToday(sid, comp, Thresholds().rating(comp), 80)


def _state(held: dict[int, int]) -> AccountState:
    st = AccountState(cash=10_000, sessions_done=1)
    for sid, age in held.items():
        st.holdings[sid] = Holding(sid, 10, 1000, 100, DAY, 100, held_sessions=age)
    return st


def test_paper_decide_market_rule() -> None:
    st = _state({1: 5, 2: 5, 3: 5})
    scores = {1: _sc(1, 80), 2: _sc(2, 70), 3: _sc(3, 60), 4: _sc(4, 90)}
    mk = {i: "US" for i in range(1, 6)}
    turned = {"US": risk.Regime(True, True)}
    rules = strategy(max_positions=5, market_filter_days=20)
    out = decide(st, scores, rules, [], {1, 2, 3, 4}, mk, turned, {})
    assert [(d.security_id, d.reason) for d in out] == [(3, "market"), (2, "market")]
    still = decide(_state({1: 5}), scores, rules, [], {4}, mk, {"US": risk.Regime(True, False)}, {})
    assert still == []  # bad market: no buys, no second trim
    good = decide(_state({1: 5}), scores, rules, [], {4}, mk, {"US": risk.Regime(False, False)}, {})
    assert [(d.security_id, d.side) for d in good] == [(4, "buy")]


def test_paper_decide_sector_and_min_hold() -> None:
    scores = {1: _sc(1, 30), 5: _sc(5, 90), 6: _sc(6, 85), 7: _sc(7, 70)}
    sectors = {1: "Tech", 5: "Tech", 6: "Tech", 7: "Energy"}
    rules = strategy(max_positions=4, max_per_sector=1, min_hold_sessions=10)
    out = decide(_state({1: 3}), scores, rules, [], {5, 6, 7}, {}, {}, sectors)
    # holding 1 (Tech) is too young to sell on its rating, so Tech is full: only Energy
    assert [(d.security_id, d.side) for d in out] == [(7, "buy")]
    old = decide(_state({1: 12}), scores, rules, [], {5, 6, 7}, {}, {}, sectors)
    assert [(d.security_id, d.side) for d in old] == [(1, "sell"), (5, "buy"), (7, "buy")]


def test_paper_dividend_tax() -> None:
    st = _state({1: 5})
    s = Session(
        DAY,
        "USD",
        {1: Bar(100, 101, 99, 100, dividend=2.0)},
        {1: "USD"},
        {1: OPEN},
        {1: OPEN},
        lambda c, at: 1.0,
        {1: "US"},
    )
    res = run_session(
        st, [], s, Costs(slippage_bps=0), strategy(us_dividend_withholding_pct=15), 11_000
    )
    assert res.dividends[1] == pytest.approx(17.0) and res.withheld[1] == pytest.approx(3.0)
    assert st.cash == pytest.approx(10_017)


def test_optimizer_risk_overlays() -> None:
    from stockscreener.optimize.config import OptimizerSpec, Rules, overlay_grid

    base = Rules(10, 5, None, 63, 60.0, 50.0)
    grid = overlay_grid(base)
    assert overlay_grid(base, "long_term")[-1].min_hold == 63  # about three months
    assert len(grid) == 8 and grid[0] == base and grid[0].key() == base.key()
    assert len({r.key() for r in grid}) == 8
    full = grid[-1]
    assert full.key().endswith("_mkt200_sec2_min10")
    st = full.strategy(OptimizerSpec(us_dividend_withholding_pct=15), "swing")
    assert st.market_filter_days == 200 and st.max_per_sector == 2
    assert st.min_hold_sessions == 10 and st.us_dividend_withholding_pct == 15
    assert full.overlays()[0].startswith("bad-market rule")
    assert base.strategy(OptimizerSpec(), "swing").market_filter_days is None
