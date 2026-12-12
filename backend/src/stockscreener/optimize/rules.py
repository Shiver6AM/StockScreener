"""Trading-rules search: every grid point is a full day-by-day simulation (the backtester's
`simulate`) on the design years, with costs. The winner is chosen from a plateau: each
setting is judged by the average of itself and its neighbours (one step away on one axis),
so a lone lucky peak doesn't win.
"""

import multiprocessing
from collections.abc import Callable, Sequence
from concurrent.futures import Executor, ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np

from stockscreener.backtest.config import StrategyConfig
from stockscreener.backtest.history import PriceSeries, ScoreSeries
from stockscreener.backtest.metrics import summary
from stockscreener.backtest.simulate import FxTable, SimSecurity, simulate
from stockscreener.optimize.checks import sharpe
from stockscreener.optimize.config import Rules
from stockscreener.resources import background_priority
from stockscreener.scoring.pit import FxObs

AXIS_NAMES = ("positions", "rebalance", "stop", "max_hold")


@dataclass
class SimData:
    """Everything a simulation needs; sent once to each worker process."""

    model: list[SimSecurity]  # the chosen weights, permissive cutoffs (see service)
    current: list[SimSecurity]  # the current model as it is
    benchmarks: dict[str, PriceSeries]
    fx: list[FxObs]
    base_currency: str
    fx_table: FxTable | None = field(default=None, repr=False)

    def table(self) -> FxTable:
        if self.fx_table is None:
            self.fx_table = FxTable(self.fx)
        return self.fx_table


@dataclass(frozen=True)
class Job:
    key: str
    strategy: StrategyConfig
    start: date
    end: date
    which: str = "model"  # model | current
    shuffle_seed: int | None = None  # random-pick portfolio


@dataclass
class Outcome:
    key: str
    dates: list[date]
    returns: np.ndarray  # daily, float32
    stats: dict[str, Any]


SHUFFLE_BLOCK = 63  # sessions a random pairing lasts (about three months)


def shuffled(secs: list[SimSecurity], seed: int, block: int = SHUFFLE_BLOCK) -> list[SimSecurity]:
    """Same stocks, same rules, but scores dealt out at random: each stock trades on another
    stock's scores, paired at random for `block` sessions at a time. What picking at random
    from the same universe would have done, at the same trading pace (scores reshuffled
    every day would make random portfolios sell almost every day and pay costs no real
    strategy pays)."""
    rng = np.random.default_rng(seed)
    all_days = sorted({d for s in secs for d in s.scores.dates})
    di = {d: i for i, d in enumerate(all_days)}
    n_days, n_secs = len(all_days), len(secs)
    owner = np.full((n_days, n_secs), -1, dtype=np.int64)
    for j, s in enumerate(secs):
        for k, d in enumerate(s.scores.dates):
            owner[di[d], j] = k
    comp = [s.scores.composite.copy() for s in secs]
    conf = [s.scores.confidence.copy() for s in secs]
    rat = [list(s.scores.ratings) for s in secs]
    perm = np.arange(n_secs)
    for i in range(n_days):
        if i % block == 0:
            perm = rng.permutation(n_secs)
        have = owner[i] >= 0
        if int(have.sum()) < 2:
            continue
        for j in np.flatnonzero(have).tolist():
            # follow the pairing past stocks without a score that day: still one source per
            # stock (the permutation's cycles end back at a stock that has one)
            src = int(perm[j])
            while not have[src]:
                src = int(perm[src])
            kk, ks = int(owner[i, j]), int(owner[i, src])
            comp[j][kk] = secs[src].scores.composite[ks]
            conf[j][kk] = secs[src].scores.confidence[ks]
            rat[j][kk] = secs[src].scores.ratings[ks]
    out = []
    for j, s in enumerate(secs):
        sc = s.scores
        new = ScoreSeries(
            sc.dates, comp[j], conf[j], rat[j], sc.cat_score, sc.grp_points, sc.top_group
        )
        out.append(SimSecurity(s.ref, s.label, s.prices, new, s.membership, s.sector))
    return out


def run_job(data: SimData, job: Job) -> Outcome:
    secs = data.model if job.which == "model" else data.current
    if job.shuffle_seed is not None:
        secs = shuffled(secs, job.shuffle_seed)
    res = simulate(
        secs, data.benchmarks, data.table(), job.strategy, job.start, job.end, data.base_currency
    )
    eq = np.array([p.equity for p in res.equity], dtype=float)
    rets = (eq[1:] / eq[:-1] - 1) if eq.size > 1 else np.zeros(0)
    s = summary(res, job.strategy.initial_capital)
    keep = (
        "strategy",
        "benchmark",
        "benchmark_ew",
        "excess_cagr",
        "excess_cagr_ew",
        "turnover",
        "exposure",
    )
    stats: dict[str, Any] = {k: s[k] for k in keep}
    trades = s["trades"]
    stats["trades"] = trades.get("trades") if isinstance(trades, dict) else None
    stats["win_rate"] = trades.get("win_rate") if isinstance(trades, dict) else None
    stats["avg_hold"] = trades.get("avg_hold") if isinstance(trades, dict) else None
    return Outcome(job.key, [p.date for p in res.equity][1:], rets.astype(np.float32), stats)


_DATA: SimData | None = None


def _pool_init(data: SimData) -> None:
    """A pool worker: lower priority (see resources.background_priority), then the data."""
    background_priority()
    _init(data)


def _init(data: SimData) -> None:
    global _DATA
    _DATA = data


def _run(job: Job) -> Outcome:
    if _DATA is None:
        raise RuntimeError("worker not initialised")
    return run_job(_DATA, job)


class Runner:
    """Runs jobs in worker processes (or here, with workers=1)."""

    def __init__(self, data: SimData, workers: int) -> None:
        self.data = data
        self.ex: Executor | None = None
        if workers > 1:
            self.ex = ProcessPoolExecutor(
                max_workers=workers,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=_pool_init,
                initargs=(data,),
            )

    def run(
        self, jobs: Sequence[Job], progress: Callable[[int, int], None] | None = None
    ) -> list[Outcome]:
        out: list[Outcome] = []
        if self.ex is None:
            for i, j in enumerate(jobs):
                out.append(run_job(self.data, j))
                if progress:
                    progress(i + 1, len(jobs))
            return out
        for i, o in enumerate(self.ex.map(_run, jobs)):
            out.append(o)
            if progress:
                progress(i + 1, len(jobs))
        return out

    def close(self) -> None:
        if self.ex is not None:
            self.ex.shutdown(cancel_futures=True)


def objective(o: Outcome) -> float | None:
    """What the search maximises: the yearly Sharpe ratio after costs."""
    return sharpe(o.returns.astype(float))


def _axis_values(rules: list[Rules]) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for a in AXIS_NAMES:
        vals = {getattr(r, a) for r in rules}
        out[a] = sorted(vals, key=lambda v: (v is not None, v if v is not None else 0))
    return out


def plateau(
    rules: list[Rules], scores: dict[str, float | None], axes: Sequence[str] = AXIS_NAMES
) -> dict[str, float | None]:
    """Each setting's score averaged with its neighbours' (one step on one axis)."""
    vals: dict[str, list[Any]] = {}
    for a in axes:
        got = {getattr(r, a) for r in rules}
        vals[a] = sorted(got, key=lambda v: (v is not None, v if v is not None else 0))
    by_pos = {tuple(vals[a].index(getattr(r, a)) for a in axes): r for r in rules}
    out: dict[str, float | None] = {}
    for pos, r in by_pos.items():
        own = scores.get(r.key())
        if own is None:
            out[r.key()] = None
            continue
        group = [own]
        for i in range(len(axes)):
            for step in (-1, 1):
                q = list(pos)
                q[i] += step
                nb = by_pos.get(tuple(q))
                if nb is not None and scores.get(nb.key()) is not None:
                    group.append(scores[nb.key()])  # type: ignore[arg-type]
        out[r.key()] = float(np.mean(group))
    return out


def choose(
    rules: list[Rules], scores: dict[str, float | None], axes: Sequence[str] = AXIS_NAMES
) -> Rules | None:
    smooth = plateau(rules, scores, axes)
    ok = [r for r in rules if smooth.get(r.key()) is not None]
    if not ok:
        return None
    return max(ok, key=lambda r: (smooth[r.key()], scores[r.key()] or 0.0))


def heatmap(rules: list[Rules], scores: dict[str, float | None], x: str, y: str) -> dict[str, Any]:
    """Average score over the other settings for each (x, y) pair."""
    vals = _axis_values(rules)
    z: list[list[float | None]] = []
    for yv in vals[y]:
        row: list[float | None] = []
        for xv in vals[x]:
            cell = [
                scores[r.key()]
                for r in rules
                if getattr(r, x) == xv and getattr(r, y) == yv and scores.get(r.key()) is not None
            ]
            row.append(round(float(np.mean(cell)), 3) if cell else None)  # type: ignore[arg-type]
        z.append(row)
    return {"x": x, "y": y, "x_values": vals[x], "y_values": vals[y], "z": z}


def trial_matrix(outcomes: list[Outcome]) -> np.ndarray:
    """(sessions x trials) daily returns on a common calendar (missing = 0)."""
    days = sorted({d for o in outcomes for d in o.dates})
    idx = {d: i for i, d in enumerate(days)}
    m = np.zeros((len(days), len(outcomes)), dtype=float)
    for j, o in enumerate(outcomes):
        for d, r in zip(o.dates, o.returns, strict=True):
            m[idx[d], j] = r
    return m
