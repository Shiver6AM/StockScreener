"""Look-ahead suite for the walk-forward judge (ADR 0023, CLAUDE.md rule 1).

For each test year the judge picks a weighting and sets its cutoffs. Those may depend only on
what was known before the year began: readings dated before it, and forward returns that had
fully played out by then. Changing everything later (readings from that year on, and every
forward return still running at the turn of the year) must leave the pick and the cutoffs
exactly the same.
"""

from datetime import date, timedelta
from typing import Any

import numpy as np
import polars as pl

from stockscreener.optimize import deep, judge
from stockscreener.optimize.search import Windows
from stockscreener.research.config import ResearchSpec, Splits

H = 21  # forward return over 21 sessions
POINTS = [{"w": w} for w in (0.0, 0.25, 0.5, 0.75, 1.0)]


def _world(seed: int = 1) -> pl.DataFrame:
    """Weekly rows 2008-2021, 30 stocks: signal a predicts returns until 2014, b after."""
    rnd = np.random.default_rng(seed)
    days = [date(2008, 1, 7) + timedelta(days=7 * i) for i in range(14 * 52)]
    n = 30
    rows: dict[str, list[Any]] = {k: [] for k in ("date", "market", "security_id", "a", "b")}
    fwd: list[float] = []
    for d in days:
        a, b = rnd.normal(50, 10, n), rnd.normal(50, 10, n)
        good = a if d.year <= 2014 else b
        fwd += list(0.002 * (good - 50) + rnd.normal(0, 0.05, n))
        rows["date"] += [d] * n
        rows["market"] += ["US"] * n
        rows["security_id"] += list(range(n))
        rows["a"] += list(a)
        rows["b"] += list(b)
    return pl.DataFrame({**rows, "fwd": fwd, "in_universe": [True] * len(fwd)})


class FakeReadings:
    def __init__(self, rows: pl.DataFrame) -> None:
        self.a = rows.get_column("a").to_numpy()
        self.b = rows.get_column("b").to_numpy()

    def composite(self, p: dict[str, float], weights: tuple[float, float]) -> np.ndarray:
        out: np.ndarray = self.a * (1 - p["w"]) + self.b * p["w"]
        return out


def _search(rows: pl.DataFrame) -> deep.Search:
    splits = Splits(
        date(2008, 1, 2), date(2021, 12, 31), ResearchSpec(design_end=2016, validation_end=2020), H
    )
    keep = rows.get_column("date").map_elements(
        lambda d: splits.period(d) in ("design", "validation"), return_dtype=pl.Boolean
    )
    mask = keep.to_numpy()
    panel = deep.IcPanel(rows.filter(keep), splits, "fwd")
    return deep.Search(FakeReadings(rows), mask, panel, (1.0, 1.0))  # type: ignore[arg-type]


def _later_changed(rows: pl.DataFrame, year: int, seed: int) -> pl.DataFrame:
    """Readings from `year` on, and forward returns still running when it began, changed."""
    rnd = np.random.default_rng(100 + seed)
    first = date(year, 1, 1)
    d = rows.get_column("date")
    running = (d + timedelta(days=deep.purge_days(H))) >= first
    later = d >= first
    n = rows.height
    return rows.with_columns(
        pl.when(running)
        .then(pl.Series(rnd.normal(0, 0.2, n)))
        .otherwise(pl.col("fwd"))
        .alias("fwd"),
        pl.when(later).then(pl.Series(rnd.normal(50, 30, n))).otherwise(pl.col("a")).alias("a"),
        pl.when(later).then(pl.Series(rnd.normal(50, 30, n))).otherwise(pl.col("b")).alias("b"),
    )


def _fold(rows: pl.DataFrame, year: int) -> tuple[dict[str, float], float, float]:
    s = _search(rows)
    picks = deep.picks(POINTS, s, [year], H, design_only=False)
    win = Windows((date(2008, 1, 2), date(2016, 12, 31)), (date(2017, 1, 1), date(2020, 12, 31)))
    (f,) = judge.folds(rows, FakeReadings(rows), picks, (1.0, 1.0), win)  # type: ignore[arg-type]
    return picks[year], f.entry, f.exit


def test_each_years_pick_and_cutoffs_use_only_what_was_known() -> None:
    rows = _world()
    for year in (2013, 2016, 2019):
        base = _fold(rows, year)
        for seed in (1, 2):
            assert _fold(_later_changed(rows, year, seed), year) == base


def test_the_judge_follows_the_market_as_it_changes() -> None:
    """Teeth: the picks do move with the data (a predicts until 2014, b after)."""
    s = _search(_world())
    picks = deep.picks(POINTS, s, deep.judge_years(s), H, design_only=False)
    assert picks[2013]["w"] == 0.0
    assert picks[2020]["w"] > 0.0
    # and the design-only version (used to choose) never reads validation months
    design = deep.picks(POINTS, s, [2020], H, design_only=True)
    s2 = _search(_later_changed(_world(), 2017, 3))
    assert deep.picks(POINTS, s2, [2020], H, design_only=True) == design


def test_folds_stop_at_the_validation_years() -> None:
    rows = _world()
    s = _search(rows)
    years = deep.judge_years(s)
    assert years[0] == s.panel.design_years[deep.WF_MIN_YEARS]
    assert max(years) == 2020  # never the holdout
    picks = deep.picks(POINTS, s, years, H, design_only=False)
    win = Windows((date(2008, 1, 2), date(2016, 12, 31)), (date(2017, 1, 1), date(2020, 12, 31)))
    fs = judge.folds(rows, FakeReadings(rows), picks, (1.0, 1.0), win)  # type: ignore[arg-type]
    assert all(f.frame.get_column("date").max() <= date(2020, 12, 31) for f in fs)  # type: ignore[operator]


KNOB = [deep.Knob("w", "w", "signal", tuple(p["w"] for p in POINTS), 0.5)]


def _lesson(rows: pl.DataFrame, year: int) -> dict[str, float]:
    return deep.lesson_picks({"w": 0.5}, KNOB, _search(rows), [year], H, design_only=False)[year]


def test_each_years_lessons_use_only_what_was_known() -> None:
    """Lessons (ADR 0026) re-derived for each judge year read only earlier months."""
    rows = _world()
    for year in (2013, 2016, 2019):
        base = _lesson(rows, year)
        for seed in (1, 2):
            assert _lesson(_later_changed(rows, year, seed), year) == base
    # teeth: they follow the market (a predicts until 2014, b after)
    assert _lesson(rows, 2013)["w"] == 0.0
    assert _lesson(rows, 2020)["w"] > _lesson(rows, 2013)["w"]
