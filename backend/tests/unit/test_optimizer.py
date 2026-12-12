"""Optimizer: overfitting checks, plateau choice, grids, cutoffs, random portfolios,
weight candidates, and an end-to-end run on a small synthetic market."""

from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from stockscreener.backtest.history import ScoreSeries, price_series
from stockscreener.backtest.simulate import SimSecurity
from stockscreener.optimize.checks import (
    bootstrap,
    deflated_sharpe,
    expected_max_sharpe,
    leave_year_out,
    pbo,
    percentile_rank,
    sharpe,
)
from stockscreener.optimize.config import (
    OptimizerSpec,
    Rules,
    cutoff_grid,
    rule_axes,
    rule_grid,
)
from stockscreener.optimize.pipeline import run_offline
from stockscreener.optimize.report import build_report, build_summary
from stockscreener.optimize.rules import choose, heatmap, plateau, shuffled
from stockscreener.optimize.search import (
    final_config,
    for_history,
    permissive,
    recommended_strategy,
)
from stockscreener.optimize.weights import candidates
from stockscreener.research.report import size
from stockscreener.scoring.config import ModelConfig, long_term_default, swing_default
from stockscreener.scoring.pit import SecurityRef
from tests.optimize_helpers import big_world, context

# --- checks ---------------------------------------------------------------------------


def test_sharpe_and_expected_max() -> None:
    rng = np.random.default_rng(1)
    r = rng.normal(0.001, 0.01, 2000)
    s = sharpe(r)
    assert s is not None and 1.0 < s < 2.5
    assert sharpe(np.zeros(10)) is None
    # more trials -> a higher bar
    few = expected_max_sharpe(rng.normal(0, 0.02, 5))
    many = expected_max_sharpe(rng.normal(0, 0.02, 500))
    assert many > few > 0


def test_deflated_sharpe_punishes_many_trials() -> None:
    rng = np.random.default_rng(2)
    r = rng.normal(0.0015, 0.01, 1500)
    calm = deflated_sharpe(r, np.full(3, 0.01) + rng.normal(0, 0.001, 3))
    wild = deflated_sharpe(r, rng.normal(0, 0.06, 300))
    assert calm is not None and wild is not None
    assert calm > 0.9
    assert wild < calm


def test_pbo_noise_vs_real_edge() -> None:
    rng = np.random.default_rng(3)
    noise = rng.normal(0, 0.01, (2000, 20))
    p = pbo(noise)["pbo"]
    assert p is not None and 0.25 < p < 0.75  # pure luck: the winner is a coin flip
    edge = noise.copy()
    edge[:, 0] += 0.003  # one setting genuinely better everywhere
    q = pbo(edge)["pbo"]
    assert q is not None and q < 0.1
    assert pbo(noise[:50])["pbo"] is None


def test_bootstrap_and_leave_year_out() -> None:
    rng = np.random.default_rng(4)
    r = rng.normal(0.0005, 0.01, 756)
    b = bootstrap(r, n=200)
    assert b["sharpe"] is not None and b["sharpe"][0] < b["sharpe"][1]
    assert bootstrap(r[:30])["sharpe"] is None
    days = [date(2020, 1, 1) + timedelta(days=i * 365 // 252) for i in range(756)]
    lyo = leave_year_out(days, r)
    assert set(lyo) >= {"2020", "2021"} or set(map(str, lyo)) >= {"2020", "2021"}


def test_percentile_rank() -> None:
    assert percentile_rank(5, [1, 2, 3, 4]) == 1.0
    assert percentile_rank(0, [1, 2, 3, 4]) == 0.0
    assert percentile_rank(1, []) is None


# --- plateau --------------------------------------------------------------------------


def _rules(pos: int, hold: int) -> Rules:
    return Rules(pos, 1, None, hold, 60.0, 50.0)


def test_plateau_prefers_a_broad_hill_over_a_lone_peak() -> None:
    grid = [_rules(p, h) for p in (10, 20, 30) for h in (20, 63, 126)]
    scores: dict[str, float | None] = {r.key(): 0.0 for r in grid}
    scores[_rules(10, 20).key()] = 2.0  # lone spike in a corner
    for p, h in ((20, 63), (30, 63), (20, 126), (30, 126), (20, 20)):
        scores[_rules(p, h).key()] = 1.0
    scores[_rules(30, 126).key()] = 1.2
    pick = choose(grid, scores, axes=("positions", "max_hold"))
    assert pick is not None and pick.key() != _rules(10, 20).key()
    smooth = plateau(grid, scores, axes=("positions", "max_hold"))
    assert smooth[_rules(10, 20).key()] < 2.0
    hm = heatmap(grid, scores, "max_hold", "positions")
    assert hm["x_values"] == [20, 63, 126] and len(hm["z"]) == 3


def test_choose_skips_missing_scores() -> None:
    grid = [_rules(10, 20), _rules(20, 20)]
    assert choose(grid, {grid[0].key(): None, grid[1].key(): 0.5}).key() == grid[1].key()  # type: ignore[union-attr]
    assert choose(grid, {}) is None


# --- grids, cutoffs -------------------------------------------------------------------


@pytest.mark.parametrize("horizon", ["swing", "long_term"])
def test_grids(horizon: str) -> None:
    quick = rule_grid(horizon, "quick", 60.0, 50.0)
    full = rule_grid(horizon, "full", 60.0, 50.0)
    assert len(quick) == 16
    assert len(full) == 3 * 3 * 3 * 4
    assert len({r.key() for r in full}) == len(full)
    assert set(rule_axes(horizon, "full")) == {"positions", "rebalance", "stop", "max_hold"}
    cut = cutoff_grid(quick[0], [55.0, 60.0, 65.0], [50.0, 58.0])
    assert all(r.exit < r.entry for r in cut)
    assert len(cut) == 5


def test_rules_to_strategy_keeps_costs_and_vetoes() -> None:
    spec = OptimizerSpec(slippage_bps=10, commission=1, fx_fee_pct=0.2)
    r = Rules(20, 5, None, 63, 62.5, 51.0)
    s = r.strategy(spec, "swing", cost_factor=2)
    assert s.entry_ratings == ["Buy", "Strong Buy"]  # the model's rules still hold buys back
    assert s.min_entry_score == 62.5 and s.exit_below_score == 51.0
    assert s.slippage_bps == 20 and s.commission == 2 and s.fx_fee_pct == 0.4
    rec = recommended_strategy(r, spec, "swing")
    assert rec.exit_ratings == ["Strong Sell", "Sell"] and rec.max_positions == 20
    # the risk rules the search kept and the dividend tax reach the saved strategy
    spec15 = OptimizerSpec(us_dividend_withholding_pct=15)
    risky = replace(r, market_filter=200, sector_cap=3, min_hold=63)
    rec2 = recommended_strategy(risky, spec15, "long_term")
    assert rec2.market_filter_days == 200 and rec2.max_per_sector == 3
    assert rec2.min_hold_sessions == 63 and rec2.us_dividend_withholding_pct == 15


def test_long_term_grid_trades_slowly() -> None:
    """Long-term rules review monthly or quarterly with a few holdings: a fixed commission
    and currency conversion make frequent trading expensive."""
    full = rule_axes("long_term", "full")
    assert max(full["positions"]) <= 20  # type: ignore[type-var]
    assert min(full["rebalance"]) >= 5  # type: ignore[type-var]
    assert min(full["max_hold"]) >= 126  # type: ignore[type-var]
    assert all(r >= 21 for r in rule_axes("long_term", "quick")["rebalance"])  # type: ignore[operator]


def test_strategy_uses_the_champions_cash() -> None:
    from stockscreener.backtest.config import StrategyConfig

    r = Rules(10, 21, None, 252, 60.0, 50.0)
    assert r.strategy(OptimizerSpec(), "long_term").initial_capital == 100_000
    champ = StrategyConfig(initial_capital=50_000)
    spec = OptimizerSpec(champion_strategy=champ)
    assert r.strategy(spec, "long_term").initial_capital == 50_000


@pytest.mark.parametrize("make", [swing_default, long_term_default])
def test_permissive_and_final_config_are_valid(make) -> None:  # type: ignore[no-untyped-def]
    cfg: ModelConfig = make()
    lo = permissive(cfg, [cfg.thresholds.buy - 8, cfg.thresholds.buy + 5])
    assert lo.thresholds.buy == cfg.thresholds.buy - 8
    ModelConfig.model_validate(lo.model_dump())
    for entry, exit_ in ((cfg.thresholds.buy + 20, 40.0), (cfg.thresholds.buy - 5, 99.0)):
        fin = final_config(cfg, Rules(10, 1, None, 20, entry, exit_), "(optimizer)")
        t = fin.thresholds
        assert t.strong_sell <= t.sell < t.buy <= t.strong_buy
        assert t.buy == round(entry, 1)
        assert fin.categories == cfg.categories
        assert fin.categories == cfg.categories  # live keeps its news weight
    hist = for_history(cfg)
    assert hist.category_weight("news") == 0 and lo.category_weight("news") == 0
    assert hist.rules == cfg.rules  # the confidence rule still applies
    assert hist.category_weight("technical") == cfg.category_weight("technical")


# --- random portfolios ----------------------------------------------------------------


def test_shuffled_keeps_each_days_scores() -> None:
    days = [date(2024, 1, 2) + timedelta(days=i) for i in range(6)]
    secs = []
    for j in range(4):
        n = 6 if j else 4  # one stock misses the last two days
        comp = np.arange(n, dtype=float) + 10 * j
        sc = ScoreSeries(
            days[:n],
            comp,
            np.full(n, 50, dtype=np.int16),
            [f"r{j}"] * n,
            np.zeros((n, 1)),
            np.zeros((n, 1)),
            [None] * n,
        )
        ref = SecurityRef(j + 1, f"S{j}", "US", "USD")
        secs.append(SimSecurity(ref, ref.symbol, price_series_empty(), sc, None))
    out = shuffled(secs, seed=5)
    for i, d in enumerate(days):
        before = sorted(s.scores.composite[s.scores.index[d]] for s in secs if d in s.scores.index)
        after = sorted(s.scores.composite[s.scores.index[d]] for s in out if d in s.scores.index)
        assert before == after
        assert [d in s.scores.index for s in out] == [d in s.scores.index for s in secs]
        _ = i
    assert any(
        not np.array_equal(a.scores.composite, b.scores.composite)
        for a, b in zip(secs, out, strict=True)
    )


def test_shuffled_pairings_last_a_block() -> None:
    """Random portfolios trade on another stock's scores for a block of sessions, so they
    trade at a pace like the real strategy's (not a new deal every day)."""
    n_days, n_secs = 30, 6
    days = [date(2024, 1, 2) + timedelta(days=i) for i in range(n_days)]
    secs = []
    for j in range(n_secs):
        comp = np.full(n_days, float(j))  # each stock's own constant score
        sc = ScoreSeries(
            days,
            comp,
            np.full(n_days, 50, dtype=np.int16),
            ["Hold"] * n_days,
            np.zeros((n_days, 1)),
            np.zeros((n_days, 1)),
            [None] * n_days,
        )
        ref = SecurityRef(j + 1, f"S{j}", "US", "USD")
        secs.append(SimSecurity(ref, ref.symbol, price_series_empty(), sc, None))
    out = shuffled(secs, seed=3, block=10)
    for s in out:
        c = s.scores.composite
        for b0 in range(0, n_days, 10):
            assert len(set(c[b0 : b0 + 10].tolist())) == 1  # one source per block
    # each day still a permutation of the real scores
    for i in range(n_days):
        assert sorted(s.scores.composite[i] for s in out) == list(map(float, range(n_secs)))
    assert any(len(set(s.scores.composite.tolist())) > 1 for s in out)  # pairings change


def price_series_empty():  # type: ignore[no-untyped-def]
    import polars as pl

    from stockscreener.providers.base import BAR_SCHEMA

    return price_series(pl.DataFrame(schema=BAR_SCHEMA))


# --- candidates -----------------------------------------------------------------------


def test_candidates() -> None:
    cur = swing_default()
    sug = cur.model_copy(update={"description": "suggested"})
    c = candidates(cur, sug)
    keys = [x.key for x in c]
    assert keys[0] == "current" and "research" in keys
    assert len(keys) == len(set(keys))
    assert any(x.kind == "stress" and not x.selectable for x in c)
    for x in c:
        ModelConfig.model_validate(x.config.model_dump())
        # stress tests and leaving a group out are reported, never chosen (groups stay in
        # play, ADR 0019)
        assert x.selectable == (x.kind not in ("stress", "drop_group"))
    assert "research" not in [x.key for x in candidates(cur, None)]


# --- end to end -----------------------------------------------------------------------


def test_offline_run_end_to_end() -> None:
    w = big_world()
    ctx = context(w, swing_default())
    steps: list[float] = []
    res = run_offline(ctx, w.inputs, progress=lambda f, s: steps.append(f))
    assert "error" not in res, res.get("error")
    assert res["weights"]["chosen"] in res["weights"]["candidates"]
    assert res["rules"]["grid_size"] == 16
    assert res["trials"] >= 16 + len(res["weights"]["candidates"])
    assert len(res["acceptance"]) == 8
    ModelConfig.model_validate(res["suggested"].model_dump())
    assert res["strategy"].entry_ratings == ["Buy", "Strong Buy"]
    ck = res["checks"]
    assert "validation" in ck and "random" in ck
    assert steps and steps[-1] <= 1.0
    summary = build_summary(res, ctx.spec.model_dump(mode="json"), "Swing", 40)
    assert size(summary) < 30_000
    report = build_report(res, "Swing", date(2026, 1, 1), 40)
    assert "not investment advice" in report


def _news_heavy() -> ModelConfig:
    cfg = swing_default()
    cats = dict(cfg.categories)
    cats["news"] = cats["news"].model_copy(update={"weight": 3.0})
    return cfg.model_copy(update={"categories": cats})


def test_confidence_ignores_missing_news_history() -> None:
    """Regression: past years have no news, so counting news made confidence fall under the
    model's minimum and every Buy became Hold (no trades: "No trading-rules setting produced
    a result"). Confidence is now measured on technicals and fundamentals for past years."""
    w = big_world()
    w = replace(w, inputs=[replace(inp, news=[]) for inp in w.inputs])
    cfg = _news_heavy()
    res = run_offline(context(w, cfg), w.inputs)
    assert "error" not in res, res.get("error")
    assert res["checks"]["design"]["trades"]
    assert res["suggested"].category_weight("news") == 3.0
    assert res["suggested"].rules.min_confidence == cfg.rules.min_confidence


def test_missing_fundamentals_still_count_against_confidence() -> None:
    """The long-term model is mostly fundamentals; with none at all (this synthetic world has
    no filings) confidence stays low, nothing is rated Buy, and the error says so."""
    w = big_world()
    w = replace(w, inputs=[replace(inp, news=[]) for inp in w.inputs])
    res = run_offline(context(w, long_term_default()), w.inputs)
    assert "stock-days were rated Buy" in res.get("error", "")


def test_no_trades_message() -> None:
    from stockscreener.optimize.pipeline import no_trades
    from stockscreener.optimize.rules import SimData
    from stockscreener.optimize.search import Windows

    days = [date(2020, 1, 2) + timedelta(days=i) for i in range(3)]
    sc = ScoreSeries(
        days,
        np.full(3, 50.0),
        np.full(3, 10, dtype=np.int16),
        ["Hold"] * 3,
        np.zeros((3, 1)),
        np.zeros((3, 0)),
        [None] * 3,
    )
    ref = SecurityRef(1, "A", "US", "USD")
    data = SimData([SimSecurity(ref, "A", price_series_empty(), sc, None)], [], {}, [], "CAD")
    msg = no_trades(data, Windows((days[0], days[-1]), None))
    assert "0 of 3 stock-days" in msg


def test_no_trades_explains_unfilled_buys() -> None:
    """With no USD/CAD rates a CAD account can't buy US stocks: the message says so."""
    from stockscreener.optimize.pipeline import Chosen, no_trades, sim_data
    from stockscreener.optimize.search import windows

    w = big_world()
    ctx = context(w, swing_default())
    from stockscreener.optimize.panel import daily_series

    ctx.pass1()
    chosen = Chosen({}, ctx.current, [ctx.current.thresholds.buy - 10], [40.0])
    s2 = chosen.pass2(ctx)
    daily = [d for inp in w.inputs if (d := daily_series(inp, w.membership.get(inp.ref.id), s2))]
    data = sim_data(ctx, {inp.ref.id: inp.ref for inp in w.inputs}, daily)
    data.fx, data.fx_table = [], None  # no exchange rates at all
    probe = Rules(10, 1, None, 63, 55.0, 42.0).strategy(ctx.spec, ctx.horizon)
    msg = no_trades(data, windows(ctx.splits, ctx.start, ctx.end), probe)
    assert "stock-days were rated Buy" in msg and "Their scores:" in msg
    assert "unfilled: no_fx" in msg  # (the TSX stocks need no exchange rate)
