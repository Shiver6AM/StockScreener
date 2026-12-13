"""Walk-forward judge (ADR 0023): how the search itself would have done, year by year.

One set of test years (validation) says little: a few years, one market mood. Here every year
from the fifth design year up to the last validation year is a test. For each such year:

1. the deep search's weighting with the best IC on what was known before that year began
   (`deep.picks`: earlier months only, the last weeks dropped while their forward returns
   were still running; random and one-at-a-time points only, never ones guided by later
   years),
2. its Buy and Sell cutoffs from the earlier years' scores (top 10% / top 30%),
3. a year of trading with fixed, plain rules (`RULES`: nothing tuned, so the rules can't
   have learned the year), with the run's costs, against the index.

The result is a track record of the method, re-tuned every year as it would have been,
over about fifteen years instead of four. The holdout is never used. Scores between two
sample days are the earlier day's (stale by a few days, never from the future); the model's
liquidity, earnings and confidence rules hold buys back on the days they did in the run's
own simulation.
"""

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import numpy as np
import polars as pl

from stockscreener.backtest.history import ScoreSeries
from stockscreener.backtest.simulate import SimSecurity
from stockscreener.optimize.config import OptimizerSpec, Rules
from stockscreener.optimize.fast import Point, Readings
from stockscreener.optimize.rules import Job, SimData, run_job
from stockscreener.optimize.search import Windows

# plain rules, the middle of the optimizer's grid (entry and exit set per year)
RULES = {
    "long_term": Rules(15, 21, None, 378, 0.0, 0.0, min_hold=63),
    "swing": Rules(20, 5, None, 63, 0.0, 0.0),
}
ENTRY_Q = 0.90  # buy in the top 10% of the earlier years' scores
EXIT_Q = 0.70  # sell below the top 30%
LEAD_DAYS = 45  # sample days kept before each year, so it starts with scores
MIN_YEARS = 5  # fewer test years: no verdict
MIN_T = 1.0
BUYS = ("Buy", "Strong Buy")


@dataclass
class Fold:
    year: int
    start: date
    end: date
    entry: float
    exit: float
    frame: pl.DataFrame  # security_id, date, composite: sample days in (and just before) the year


def folds(
    rows: pl.DataFrame,
    readings: Readings,
    chosen: dict[int, Point],
    weights: tuple[float, float],
    win: Windows,
) -> list[Fold]:
    """Each test year's composites (sample days) and cutoffs. `rows` are pass 1's rows;
    years past the validation window are never included."""
    last = (win.validation or win.design)[1]
    dates = rows.get_column("date")
    member = rows.get_column("in_universe").fill_null(False)
    out = []
    for y, p in sorted(chosen.items()):
        start, end = date(y, 1, 1), min(date(y, 12, 31), last)
        if start > end:
            continue
        comp = pl.Series("composite", readings.composite(p, weights))
        before = comp.filter((dates < start) & member).drop_nulls().drop_nans().to_numpy()
        if before.size == 0:
            continue
        keep = (dates >= start - timedelta(days=LEAD_DAYS)) & (dates <= end)
        frame = (
            pl.DataFrame({"security_id": rows.get_column("security_id"), "date": dates})
            .with_columns(comp)
            .filter(keep)
            .drop_nulls()
            .filter(pl.col("composite").is_not_nan())
            .sort("security_id", "date")
        )
        out.append(
            Fold(
                y,
                start,
                end,
                round(float(np.quantile(before, ENTRY_Q)), 1),
                round(float(np.quantile(before, EXIT_Q)), 1),
                frame,
            )
        )
    return out


def fold_scores(
    sc: ScoreSeries, days: list[date], values: np.ndarray, entry: float, buy_line: float
) -> ScoreSeries:
    """A security's daily series with the fold's composite (the latest sample day's, NaN
    before the first), rated Buy at or above `entry` unless the run's own series held a buy
    back that day (rated below Buy although at or above `buy_line`, its Buy cutoff)."""
    n = len(sc.dates)
    comp = np.full(n, np.nan)
    if days:
        idx = (
            np.searchsorted(
                np.array(days, dtype="datetime64[D]"),
                np.array(sc.dates, dtype="datetime64[D]"),
                side="right",
            )
            - 1
        )
        have = idx >= 0
        comp[have] = values[idx[have]]
    ratings = []
    for k in range(n):
        held = sc.composite[k] >= buy_line and sc.ratings[k] not in BUYS
        ratings.append("Buy" if comp[k] >= entry and not held else "Hold")
    return ScoreSeries(
        sc.dates, comp, sc.confidence, ratings, sc.cat_score, sc.grp_points, sc.top_group
    )


def fold_data(fold: Fold, data: SimData, buy_line: float) -> SimData:
    by_sec = {int(k[0]): g for k, g in fold.frame.partition_by("security_id", as_dict=True).items()}
    secs = []
    for s in data.model:
        g = by_sec.get(s.ref.id)
        if g is None:
            continue
        sc = fold_scores(
            s.scores,
            g.get_column("date").to_list(),
            g.get_column("composite").to_numpy(),
            fold.entry,
            buy_line,
        )
        secs.append(SimSecurity(s.ref, s.label, s.prices, sc, s.membership, s.sector))
    return SimData(secs, [], data.benchmarks, data.fx, data.base_currency, data.fx_table)


def run(
    fs: list[Fold], data: SimData, spec: OptimizerSpec, horizon: str, buy_line: float
) -> dict[str, Any] | None:
    """Trades each fold's year with the plain rules; the track record and its verdict."""
    if not fs:
        return None
    base = RULES["long_term" if horizon == "long_term" else "swing"]
    years = []
    for f in fs:
        rules = Rules(
            base.positions,
            base.rebalance,
            base.stop,
            base.max_hold,
            f.entry,
            min(f.exit, f.entry - 0.5),
            min_hold=base.min_hold,
        )
        out = run_job(
            fold_data(f, data, buy_line),
            Job(str(f.year), rules.strategy(spec, horizon), f.start, f.end),
        )
        st = out.stats
        strat, bench = st.get("strategy") or {}, st.get("benchmark") or {}
        if st.get("excess_cagr") is None:
            continue
        years.append(
            {
                "year": f.year,
                "excess": st["excess_cagr"],
                "return": strat.get("cagr"),
                "index": bench.get("cagr"),
                "trades": st.get("trades"),
                "entry": f.entry,
                "exit": rules.exit,
            }
        )
    return verdict(years, base)


def verdict(years: list[dict[str, Any]], rules: Rules) -> dict[str, Any]:
    ex = np.array([float(y["excess"]) for y in years])
    n = int(ex.size)
    t = float(ex.mean() / (ex.std(ddof=1) / math.sqrt(n))) if n > 1 and ex.std(ddof=1) > 0 else None
    mean = round(float(ex.mean()), 2) if n else None
    beat = int((ex > 0).sum())
    return {
        "years": years,
        "mean_excess": mean,
        "beat_years": beat,
        "t": None if t is None else round(t, 2),
        "rules": rules.key().replace("_in0.0_out0.0", ""),
        "enough": n >= MIN_YEARS,
    }


def checks(wf: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The walk-forward judge's checks (all must pass for "beats the index")."""
    wf = wf or {}
    yrs = wf.get("years") or []
    n = len(yrs)
    enough = bool(wf.get("enough"))
    mean, t, beat = wf.get("mean_excess"), wf.get("t"), wf.get("beat_years")
    return [
        {
            "check": f"Year by year (re-tuned each year on earlier years only), beat the index "
            f"on average after costs over at least {MIN_YEARS} years",
            "passed": None if not enough or mean is None else bool(mean > 0),
            "value": mean,
        },
        {
            "check": "Year by year, beat the index in at least half the years",
            "passed": None if not enough or beat is None else bool(beat * 2 >= n),
            "value": None if not n else f"{beat} of {n}",
        },
        {
            "check": f"Year by year, the lead is steady (t at least {MIN_T:g})",
            "passed": None if not enough or t is None else bool(t >= MIN_T),
            "value": t,
        },
    ]
