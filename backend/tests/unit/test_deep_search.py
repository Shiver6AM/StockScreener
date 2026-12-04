"""The deep search (R10a): the fast re-scoring must equal score(), and the search must work
end to end."""

import random
from datetime import date

import numpy as np
import polars as pl
import pytest

from stockscreener.markets import sessions
from stockscreener.optimize.config import OptimizerSpec
from stockscreener.optimize.deep import IcPanel, agreement, knobs, shrink
from stockscreener.optimize.fast import Readings, config_of, layout, point_of
from stockscreener.optimize.panel import CHECK_COL, Shared, sample_rows
from stockscreener.optimize.pipeline import run_offline
from stockscreener.optimize.report import build_report, build_summary
from stockscreener.optimize.search import for_history
from stockscreener.research.config import ResearchSpec, Splits
from stockscreener.research.report import size
from stockscreener.research.stats import ic_series
from stockscreener.scoring.config import ModelConfig, long_term_default, swing_default
from stockscreener.scoring.pit import FxObs
from tests.backtest_helpers import BT_END, BT_START, fx_frame
from tests.optimize_helpers import big_world, context


def _variants(base: ModelConfig, n: int, seed: int) -> list[ModelConfig]:
    """Random weightings on the knobs' grids (half-lives among those captured)."""
    lay = layout(base)
    ks = knobs(base, lay)
    rnd = random.Random(seed)  # noqa: S311
    out = []
    for _ in range(n):
        p = point_of(base)
        for k in ks:
            p[k.key] = rnd.choice(k.grid)
        out.append(config_of(base, p))
    return out


def _rows(base: ModelConfig, configs: dict[str, ModelConfig]) -> pl.DataFrame:
    w = big_world()
    fx: list[FxObs] = w.fx
    days = {m: sessions(m, BT_START, BT_END)[::3] for m in ("US", "TSX")}
    shared = Shared(
        w.benchmarks,
        fx_frame(fx),
        fx,
        BT_START,
        BT_END,
        days,
        5,
        {k: for_history(c) for k, c in configs.items()},
        base,
        layout(base),
        for_history(base),
    )
    frames = [sample_rows(inp, w.membership.get(inp.ref.id), shared) for inp in w.inputs]
    return pl.concat([f for f in frames if f is not None], how="diagonal_relaxed")


@pytest.mark.parametrize("make", [swing_default, long_term_default])
def test_fast_composite_equals_score(make) -> None:  # type: ignore[no-untyped-def]
    base = make()
    variants = {f"v{i}": c for i, c in enumerate(_variants(base, 6, seed=3))}
    rows = _rows(base, variants)
    readings = Readings(rows, layout(base))
    weights = (base.category_weight("technical"), base.category_weight("fundamental"))
    assert agreement(rows, readings, base, CHECK_COL)["ok"]
    for key, cfg in variants.items():
        fast = readings.composite(point_of(cfg), weights)
        real = rows.get_column(f"c:{key}").to_numpy()
        off = np.abs(fast - real) > 0.11
        assert off.mean() <= 0.002, (key, float(np.abs(fast - real).max()))
        assert np.std(real) > 0  # the readings really vary


def test_config_round_trip_and_news_kept() -> None:
    base = swing_default()
    again = config_of(base, point_of(base))
    assert point_of(again) == pytest.approx(point_of(base))
    assert again.categories["news"] == base.categories["news"]
    p = point_of(base)
    p["split"] = 0.8
    moved = config_of(base, p)
    t, f = moved.category_weight("technical"), moved.category_weight("fundamental")
    assert t / (t + f) == pytest.approx(0.8, abs=1e-3)
    assert t + f == pytest.approx(0.7, abs=1e-3)  # news keeps its share
    assert moved.thresholds == base.thresholds and moved.rules == base.rules


def test_ic_panel_matches_ic_series() -> None:
    rnd = np.random.default_rng(1)
    d = [date(2015, 1, 5 + i) for i in range(5)]
    rows = pl.DataFrame(
        {
            "date": [x for x in d for _ in range(12)],
            "market": ["US"] * 60,
            "security_id": list(range(12)) * 5,
            "s": np.round(rnd.normal(50, 5, 60), 1),
            "fwd": rnd.normal(0, 0.05, 60),
        }
    )
    splits = Splits(date(2008, 1, 2), date(2025, 12, 31), ResearchSpec(), 1)
    ours = IcPanel(rows, splits, "fwd").ics(rows.get_column("s").to_numpy())
    theirs = ic_series(rows, "s", "fwd").get_column("ic").to_numpy()
    assert ours == pytest.approx(theirs, abs=1e-9)


def test_shrink_moves_halfway_and_keeps_zeros() -> None:
    base = swing_default()
    ks = knobs(base, layout(base))
    cur = point_of(base)
    p = dict(cur)
    p["g:trend"], p["g:momentum"], p["g:volume"] = 3.0, 0.0, 0.25
    p["split"] = 0.9
    q = shrink(p, cur, ks)
    assert q["g:momentum"] == 0.0
    assert q["g:trend"] < 3.0 and q["g:volume"] > 0.25
    assert q["split"] == pytest.approx((0.9 + cur["split"]) / 2, abs=1e-4)


def test_knobs_cover_technical_and_fundamental_only() -> None:
    base = swing_default()
    ks = {k.key: k for k in knobs(base, layout(base))}
    assert "split" in ks and "g:momentum" in ks and "s:momentum.rsi14" in ks
    assert "hl:candles" in ks and base.group("technical", "candles").half_life_days in (
        ks["hl:candles"].grid
    )
    assert not any("news" in k or "sentiment" in k for k in ks)
    assert all(k.base in k.grid for k in ks.values())


def test_deep_search_end_to_end() -> None:
    w = big_world()
    spec = OptimizerSpec(
        size="quick",
        design_end=2023,
        validation_end=2024,
        random_portfolios=5,
        sample_step=2,
        horizon=5,
        deep=True,
    )
    ctx = context(w, swing_default(), spec)
    res = run_offline(ctx, w.inputs)
    assert "error" not in res, res.get("error")
    deep = res["deep"]
    assert "error" not in deep, deep
    assert deep["check"]["ok"]
    assert "deep" in res["weights"]["candidates"]
    assert deep["evaluated"] > 400
    assert res["trials"] >= deep["evaluated"]
    assert deep["knobs"] and deep["pairs"] and deep["top"]
    assert deep["walk_forward"] is None  # one design year: nothing to walk forward over
    summary = build_summary(res, spec.model_dump(mode="json"), "Swing", 40)
    assert size(summary) < 30_000 and "deep" in summary
    report = build_report(res, "Swing", date(2026, 1, 1), 40)
    assert "Deep search" in report
