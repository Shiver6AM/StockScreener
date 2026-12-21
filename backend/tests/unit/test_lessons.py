"""Lessons (ADR 0026): every knob at the value that did best moved alone, tested as it is."""

from datetime import date, timedelta
from typing import Any

import numpy as np
import polars as pl

from stockscreener.optimize import deep
from stockscreener.optimize.config import OptimizerSpec
from stockscreener.optimize.pipeline import run_offline
from stockscreener.research.config import ResearchSpec, Splits
from stockscreener.scoring.config import swing_default
from tests.optimize_helpers import big_world, context

H = 5
GRID = (0.0, 0.5, 1.0, 2.0, 3.0)
KEYS = ("s:good", "g:bad", "s:unused")


def _rows(seed: int = 1) -> pl.DataFrame:
    """Weekly rows 2008-2016, 40 stocks: `good` predicts returns, `bad` predicts them the
    wrong way round."""
    rnd = np.random.default_rng(seed)
    days = [date(2008, 1, 7) + timedelta(days=7 * i) for i in range(9 * 52)]
    n = 40
    out: dict[str, list[Any]] = {k: [] for k in ("date", "market", "security_id", "good", "bad")}
    fwd: list[float] = []
    for d in days:
        good, bad = rnd.normal(0, 1, n), rnd.normal(0, 1, n)
        fwd += list(0.02 * good - 0.02 * bad + rnd.normal(0, 0.05, n))
        out["date"] += [d] * n
        out["market"] += ["US"] * n
        out["security_id"] += list(range(n))
        out["good"] += list(good)
        out["bad"] += list(bad)
    return pl.DataFrame({**out, "fwd": fwd})


class FakeReadings:
    def __init__(self, rows: pl.DataFrame) -> None:
        self.good = rows.get_column("good").to_numpy()
        self.bad = rows.get_column("bad").to_numpy()

    def composite(self, p: dict[str, float], weights: tuple[float, float]) -> np.ndarray:
        out: np.ndarray = p["s:good"] * self.good + p["g:bad"] * self.bad
        return out


def _search(rows: pl.DataFrame) -> deep.Search:
    splits = Splits(
        date(2008, 1, 2), date(2016, 12, 31), ResearchSpec(design_end=2014, validation_end=2016), H
    )
    keep = rows.get_column("date").map_elements(
        lambda d: splits.period(d) in ("design", "validation"), return_dtype=pl.Boolean
    )
    panel = deep.IcPanel(rows.filter(keep), splits, "fwd")
    return deep.Search(FakeReadings(rows), keep.to_numpy(), panel, (1.0, 1.0))  # type: ignore[arg-type]


KS = [deep.Knob(k, k, "signal", GRID, 1.0) for k in KEYS]
BASE = dict.fromkeys(KEYS, 1.0)


def test_each_knob_goes_to_its_best_value_alone() -> None:
    s = _search(_rows())
    p = deep.lessons(BASE, KS, s)
    assert p["s:good"] == 3.0  # more of what predicts
    assert p["g:bad"] == deep.GROUP_FLOOR  # as little as allowed of what misleads
    assert p["s:unused"] == 1.0  # a flat curve keeps the model's value


def test_year_by_year_lessons_use_earlier_months_only() -> None:
    s = _search(_rows())
    picks = deep.lesson_picks(BASE, KS, s, [2013, 2015], H, design_only=False)
    assert set(picks) == {2013, 2015}
    assert picks[2013]["s:good"] == 3.0


def test_lessons_run_end_to_end_and_are_tested_as_they_are() -> None:
    w = big_world()
    spec = OptimizerSpec(
        size="quick",
        design_end=2023,
        validation_end=2024,
        random_portfolios=5,
        sample_step=2,
        horizon=5,
        deep=True,
        deep_pick="lessons",
    )
    res = run_offline(context(w, swing_default(), spec), w.inputs)
    assert "error" not in res, res.get("error")
    d = res["deep"]
    assert "error" not in d, d
    assert d["pick"] == "lessons"
    assert d["recalled"]["random"] == 0  # no random points: the seed doesn't matter
    assert "deep" in res["weights"]["candidates"]
    again = run_offline(context(w, swing_default(), spec.model_copy(update={"seed": 99})), w.inputs)
    assert again["deep"]["chosen"] == d["chosen"]
