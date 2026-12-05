import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from stockscreener.backtest.attribution import spearman
from stockscreener.backtest.config import BacktestSpec, StrategyConfig, default_strategy
from stockscreener.backtest.history import price_series
from stockscreener.backtest.metrics import series_stats
from stockscreener.backtest.report import (
    RunContext,
    event_report,
    portfolio_report,
    time_machine_report,
)
from stockscreener.backtest.simulate import FxTable
from stockscreener.scoring.config import long_term_default, swing_default
from tests.backtest_helpers import BT_END, BT_START, prepare_all, run, world
from tests.helpers import synthetic_bars


def test_series_stats() -> None:
    d0 = date(2020, 1, 1)
    dates = [d0 + timedelta(days=i) for i in range(366)]
    values = list(np.linspace(100, 200, 366))
    values[100] = 80.0  # a dip
    s = series_stats(dates, values)
    assert s["total_return"] == pytest.approx(100)
    assert s["cagr"] == pytest.approx(100, abs=0.5)
    assert s["max_drawdown"] is not None and s["max_drawdown"] < -30
    assert s["sharpe"] is not None


def test_spearman_handles_ties_like_pandas() -> None:
    rnd = np.random.default_rng(3)
    a = rnd.integers(0, 4, 50).astype(float)
    b = rnd.normal(size=50)
    expected = pd.Series(a).rank().corr(pd.Series(b).rank())
    assert spearman(a, b) == pytest.approx(expected)


def test_strategy_validation() -> None:
    with pytest.raises(ValidationError):
        StrategyConfig(entry_ratings=["Buy"], exit_ratings=["Buy"])
    with pytest.raises(ValidationError):
        StrategyConfig(entry_ratings=[])
    assert default_strategy("long_term").max_hold_sessions == 378
    assert "Hold" in default_strategy("swing").exit_ratings
    spec = BacktestSpec(
        profile_id=1, start=date(2024, 1, 2), end=date(2020, 1, 1), mode="time_machine"
    )
    assert spec.end == spec.start
    with pytest.raises(ValidationError):
        BacktestSpec(profile_id=1, start=date(2024, 1, 2), end=date(2023, 1, 1))
    with pytest.raises(ValidationError):
        BacktestSpec(profile_id=1, start=date(2023, 1, 2), end=date(2024, 1, 1), universe="symbols")


def test_costs_reduce_returns() -> None:
    w = world()
    free = StrategyConfig(min_confidence=0, max_positions=2, slippage_bps=0)
    costly = StrategyConfig(
        min_confidence=0, max_positions=2, slippage_bps=50, commission=9.99, fx_fee_pct=1.5
    )
    _, a = run(w, strategy=free)
    _, b = run(w, strategy=costly)
    assert a.equity[-1].equity > b.equity[-1].equity
    t = b.trades[0]
    assert t.cost_base == pytest.approx(costly.initial_capital / 2)
    # what costs took is counted
    assert a.costs == {"commission": 0.0, "slippage": 0.0, "fx_fee": 0.0}
    closed = [x for x in b.trades if x.exit_reason != "open"]
    assert b.costs["commission"] == pytest.approx(9.99 * (len(b.trades) + len(closed)), abs=0.02)
    us = [x for x in b.trades if x.currency == "USD"]
    assert us and b.costs["fx_fee"] > 0.015 * sum(x.cost_base for x in us) * 0.9
    assert b.costs["slippage"] > 0


def test_heavy_costs_are_flagged() -> None:
    cfg = swing_default()
    w = world()
    prepared = prepare_all(w, cfg)
    bench = {m: price_series(b) for m, b in w.benchmarks.items()}
    spec = BacktestSpec(
        profile_id=1,
        start=BT_START,
        end=BT_END,
        universe="all",
        strategy=StrategyConfig(min_confidence=0, max_positions=2, fx_fee_pct=5),
    )
    rep = portfolio_report(prepared, w.membership, bench, FxTable(w.fx), spec, cfg, RunContext())
    costs = rep["summary"]["costs"]  # type: ignore[index]
    assert costs["total"] > 0.1 * spec.strategy.initial_capital
    texts = " ".join(x["text"] for x in rep["warnings"])  # type: ignore[attr-defined]
    assert "Trading costs took" in texts and "currency fee" in texts
    cheap = spec.model_copy(update={"strategy": StrategyConfig(min_confidence=0, max_positions=2)})
    rep2 = portfolio_report(prepared, w.membership, bench, FxTable(w.fx), cheap, cfg, RunContext())
    assert "Trading costs took" not in " ".join(x["text"] for x in rep2["warnings"])  # type: ignore[attr-defined]


def test_take_profit_and_trailing_stop() -> None:
    w = world()
    _, res = run(
        w,
        strategy=StrategyConfig(
            min_confidence=0,
            max_positions=3,
            stop_loss_pct=None,
            trailing_stop_pct=5,
            take_profit_pct=6,
            max_hold_sessions=None,
        ),
    )
    reasons = {t.exit_reason for t in res.trades}
    assert {"take_profit", "trailing_stop"} <= reasons
    for t in res.trades:
        if t.exit_reason == "take_profit":
            assert t.price_return_pct >= 6 - 0.25  # less slippage on both sides


def test_base_currency_conversion() -> None:
    w = world()
    _, cad = run(w, base="CAD")
    _, usd = run(w, base="USD")
    # same trades; a USD stock's value moves with USD/CAD only in a CAD-based portfolio
    assert [(t.symbol, t.entry_date) for t in cad.trades] == [
        (t.symbol, t.entry_date) for t in usd.trades
    ]
    assert cad.equity[-1].equity != pytest.approx(usd.equity[-1].equity)


def test_price_series_is_dividend_adjusted() -> None:
    from stockscreener.markets import Market

    bars = synthetic_bars(Market.US, date(2024, 1, 2), date(2024, 3, 1), prices=[100.0] * 40)
    bars = bars.with_columns(dividend=pd.Series([0.0] * 20 + [2.0] + [0.0] * 19).to_numpy())
    p = price_series(bars)
    # before the ex-dividend day, prices are scaled down by 2%, so holding through it is +2%
    assert p.close[0] == pytest.approx(98.0)
    assert p.close[-1] == pytest.approx(100.0)


@pytest.mark.parametrize("cfg", [swing_default(), long_term_default()])
def test_reports_are_json_ready(cfg) -> None:  # type: ignore[no-untyped-def]
    w = world()
    prepared = prepare_all(w, cfg)
    bench = {m: price_series(b) for m, b in w.benchmarks.items()}
    spec = BacktestSpec(
        profile_id=1,
        start=BT_START,
        end=BT_END,
        universe="all",
        strategy=StrategyConfig(min_confidence=0, max_positions=2),
    )
    rep = portfolio_report(prepared, w.membership, bench, FxTable(w.fx), spec, cfg, RunContext())
    json.dumps(rep)
    assert rep["summary"]["trades"]["trades"] > 0  # type: ignore[index]
    assert rep["walk_forward"]["split_date"]  # type: ignore[index]
    assert {p["key"] for p in rep["factors"]["parts"]} >= {"composite", "cat:technical"}  # type: ignore[index]
    texts = " ".join(x["text"] for x in rep["warnings"])  # type: ignore[attr-defined]
    assert "too few" in texts  # a 4-stock scenario has fewer than 30 trades

    ev_spec = spec.model_copy(
        update={"mode": "event_study", "event_types": ["rating:Strong Buy", "event.golden_cross"]}
    )
    ev = event_report(prepared, bench, ev_spec, cfg, RunContext())
    json.dumps(ev)
    assert ev["events"]["types"]  # type: ignore[index]

    tm_spec = BacktestSpec(
        profile_id=1, start=date(2023, 9, 1), end=date(2023, 9, 1), mode="time_machine"
    )
    tm_prep = prepare_all(w, cfg, tm_spec.start, tm_spec.end)
    tm = time_machine_report(tm_prep, bench, tm_spec, cfg, RunContext(names={1: "Triple A"}))
    json.dumps(tm)
    assert len(tm["rows"]) == 4  # type: ignore[arg-type]
    assert all(r["returns"]["5"] is not None for r in tm["rows"])  # type: ignore[index, union-attr]


def test_equal_weight_benchmark_is_the_average_member_return() -> None:
    from tests.backtest_helpers import World

    w = world()
    us = World(inputs=w.inputs[:2], benchmarks=w.benchmarks, fx=w.fx)  # AAA, BBB (USD)
    prepared, res = run(us, base="USD")
    pts = res.equity
    assert pts[0].benchmark_ew == pytest.approx(100_000)
    for k in (1, 50, len(pts) - 1):
        d, prev = pts[k].date, pts[k - 1].date
        rets = []
        for p in prepared:
            i, j = p.prices.index[d], p.prices.index[prev]
            rets.append(float(p.prices.close[i]) / float(p.prices.close[j]) - 1)
        assert pts[k].benchmark_ew == pytest.approx(
            pts[k - 1].benchmark_ew * (1 + sum(rets) / 2)  # type: ignore[operator]
        )
    s = series_stats([p.date for p in pts], [p.benchmark_ew or 0.0 for p in pts])
    assert s["total_return"] is not None


def test_newey_west_corrects_for_overlapping_samples() -> None:
    from stockscreener.backtest.attribution import newey_west_t, overlap_lags

    assert overlap_lags(20, 5) == 3 and overlap_lags(5, 5) == 0 and overlap_lags(63, 5) == 12
    rng = np.random.default_rng(7)
    iid = rng.normal(0.02, 0.1, 4000)
    plain = float(iid.mean() / iid.std(ddof=1) * np.sqrt(iid.size))
    # no overlap: about the same as the plain t-stat
    assert newey_west_t(iid, 0) == pytest.approx(plain, rel=0.01)
    # overlapping 4-period sums sampled every period: plain t is ~2x too high
    over = np.convolve(rng.normal(0.005, 0.05, 4003), np.ones(4), mode="valid")
    naive = float(over.mean() / over.std(ddof=1) * np.sqrt(over.size))
    nw = newey_west_t(over, overlap_lags(4, 1))
    assert nw is not None and 1.6 < naive / nw < 2.4


def test_a_missing_price_does_not_poison_the_equal_weight_series() -> None:
    import math

    from stockscreener.backtest.simulate import SimSecurity, simulate
    from tests.backtest_helpers import World, prepare_benchmark

    w = world()
    us = World(inputs=w.inputs[:2], benchmarks=w.benchmarks, fx=w.fx)
    prepared = prepare_all(us, swing_default())
    k = prepared[0].prices.index[prepared[0].scores.dates[100]]
    prepared[0].prices.close[k] = float("nan")  # a bad bar mid-test
    sims = [SimSecurity(p.ref, p.ref.symbol, p.prices, p.scores, None) for p in prepared]
    bench = {m: prepare_benchmark(b) for m, b in us.benchmarks.items()}
    res = simulate(
        sims, bench, FxTable(us.fx), StrategyConfig(min_confidence=0), BT_START, BT_END, "USD"
    )
    assert all(p.benchmark_ew is not None and math.isfinite(p.benchmark_ew) for p in res.equity)


def test_results_are_made_json_safe_for_postgres() -> None:
    from stockscreener.backtest.service import json_safe

    got = json_safe({"a": [1.0, float("nan"), {"b": float("inf")}], "c": ("x", 2)})
    assert got == {"a": [1.0, None, {"b": None}], "c": ["x", 2]}
    json.dumps(got, allow_nan=False)


def test_price_series_skips_bars_without_a_usable_close() -> None:
    import math

    import polars as pl

    from stockscreener.markets import Market

    bars = synthetic_bars(Market.US, date(2024, 1, 2), date(2024, 1, 16))
    n = bars.height
    bad_day = bars.get_column("date")[4]
    bars = bars.with_columns(
        pl.when(pl.col("date") == bad_day).then(None).otherwise(pl.col("close")).alias("close")
    )
    ps = price_series(bars)
    assert bad_day not in ps.index and len(ps.dates) == n - 1
    assert all(math.isfinite(x) for x in [*ps.open, *ps.high, *ps.low, *ps.close])


def test_survivorship_notes_follow_the_membership_history() -> None:
    cfg = swing_default()
    w = world()
    prepared = prepare_all(w, cfg)
    bench = {m: price_series(b) for m, b in w.benchmarks.items()}
    spec = BacktestSpec(
        profile_id=1,
        start=BT_START,
        end=BT_END,
        universe="sp500",
        strategy=StrategyConfig(min_confidence=0, max_positions=2),
    )
    years = [{"year": 2020, "members": 500, "with_prices": 450, "coverage": 0.9}]
    mem = {"history": True, "years": years, "warning": "Prices are missing for some (test)"}

    def notes(ctx: RunContext) -> dict[str, str]:
        rep = portfolio_report(prepared, w.membership, bench, FxTable(w.fx), spec, cfg, ctx)
        assert ctx.membership is None or rep["coverage"]["membership"] == years  # type: ignore[index]
        return {x["text"]: x["level"] for x in rep["warnings"]}  # type: ignore[attr-defined]

    without = notes(RunContext())
    assert any("aren't included" in t for t in without)
    with_history = notes(RunContext(membership=mem))
    assert any("real past members" in t for t in with_history)
    assert with_history["Prices are missing for some (test)"] == "caution"
