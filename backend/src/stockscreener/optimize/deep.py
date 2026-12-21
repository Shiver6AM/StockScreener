"""The deep search over weights (R10a, docs/MODEL_OPTIMIZATION.md §12).

Explore widely, choose carefully:

1. One knob at a time: every knob swept over its grid, the rest at the current model.
2. Broad search: random points on the grids, then a guided search (one knob at a time,
   keeping whatever helps) from the best of them.
3. Pairs: heatmaps for the knobs that moved results most.
4. Choose: among the best points, the one whose neighbours (each knob one step either way)
   are good too (a plateau, not a peak), then shrunk halfway toward equal weights, then
   only half of the way from the current model to that (one run can't swing the weights),
   with every group kept at a small weight at least (no group is thrown out for good).
5. Walk-forward: how the "pick the best" procedure did on each design year it hadn't seen,
   against the current model (only the unguided points, so later years can't leak in).

Search memory (ADR 0022): with `memory`, the best weightings of earlier runs on the same data
become extra starting points for the guided search, and the knobs that mattered before are
tried first (guided sweeps) and paired. Broad to narrow: the more earlier runs the memory
holds, the more of the random budget goes to points near those weightings (`schedule`,
`nearby`), never more than two thirds, so a third always explores the whole grid. All of
these are guided points: never part of the walk-forward, whose "pick the best from earlier
years" must use unguided points only. The run passes its own best weightings and knob ranges
on (`memory` in the result).

Lessons (`pick="lessons"`, ADR 0026): instead of searching for a peak and moving half way to
it, every knob is set at once to the value that did best moved alone (step 1), and the model
is then tested as it is. The same rule is re-applied for each walk-forward and judge year on
the months known before that year, so the year-by-year record never sees later data. No
random or guided points and no memory: the result doesn't depend on the seed.

Every point is judged by its composite's IC on the design years (validation IC is reported
for a few points, never used to choose). The chosen weighting then goes through the
optimizer's usual rules search and checks, which count every point tried here.
"""

import math
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np
import polars as pl
from scipy.stats import rankdata

from stockscreener.optimize.fast import (
    SEARCH_CATS,
    Layout,
    Point,
    Readings,
    _groups,
    point_of,
)
from stockscreener.optimize.memory import REMEMBER, SearchMemory, pack
from stockscreener.optimize.report import changes_order
from stockscreener.research.config import Splits
from stockscreener.research.stats import MIN_STOCKS
from stockscreener.scoring.catalog import GROUP_BY_KEY, catalog_by_type, signals_in_group
from stockscreener.scoring.config import ModelConfig

W_GRID = (0.0, 0.25, 0.5, 1.0, 1.5, 2.0, 3.0)
SPLIT_GRID = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
SHRINK = 0.5  # halfway toward equal weights
STEP = 0.5  # a run moves the weights this share of the way from the current model
GROUP_FLOOR = 0.25  # every group keeps at least this weight (1 = a normal group)
WF_MIN_T = 1.0  # the walk-forward must favour the search at least this clearly
WF_MIN_YEARS = 4  # design years before the first walk-forward test year
PAIR_KNOBS = 4  # pairs among this many most influential knobs
SEED = 7
MEMORY_STARTS = 2  # extra guided searches, from the best remembered weightings
MORE_STARTS = 3  # ... up to this many more once the memory is mature
MATURE_RUNS = 10  # earlier runs before the search is as narrow as it gets
EXPLORE_FLOOR = 1 / 3  # share of the random budget always spent exploring widely
PICKS = ("plateau", "lessons")
# lessons: a knob moves only when its best value alone beats the model's own value by this
# much (mean daily IC); a flat curve keeps the model's value
LESSON_MIN = 1e-4


@dataclass(frozen=True)
class Effort:
    random: int
    starts: int
    sweeps: int
    top: int


EFFORT = {"quick": Effort(400, 2, 1, 8), "full": Effort(2000, 5, 2, 15)}

Progress = Callable[[float, str], None]


@dataclass(frozen=True)
class Schedule:
    """Broad to narrow (ADR 0022): how a run splits its budget between random points over the
    whole grid (exploring) and points near the plateaus earlier runs found (refining)."""

    maturity: float  # 0 = no memory ... 1 = MATURE_RUNS earlier runs
    random: int  # broad: random points anywhere
    local: int  # narrow: a remembered weighting with one to three knobs one step away
    memory_starts: int  # guided searches from remembered (or nearby) weightings


def schedule(eff: Effort, memory: SearchMemory | None) -> Schedule:
    if memory is None or not memory.points:
        return Schedule(0.0, eff.random, 0, 0)
    m = min(1.0, len(memory.runs) / MATURE_RUNS)
    rnd = round(eff.random * (1 - (1 - EXPLORE_FLOOR) * m))
    return Schedule(round(m, 2), rnd, eff.random - rnd, MEMORY_STARTS + round(MORE_STARTS * m))


@dataclass(frozen=True)
class Knob:
    key: str
    label: str
    kind: str  # split | group | signal | half_life | indicator
    grid: tuple[float, ...]  # for indicator settings: option indexes
    base: float
    labels: tuple[str, ...] | None = None  # indicator settings: each option's value

    def show(self, v: float) -> str:
        return self.labels[round(v)] if self.labels else f"{v:g}"


def knobs(config: ModelConfig, lay: Layout) -> list[Knob]:
    p = point_of(config)
    out = [
        Knob(
            "split",
            "Technical share (vs fundamental)",
            "split",
            tuple(sorted({*SPLIT_GRID, round(p["split"], 4)})),
            round(p["split"], 4),
        )
    ]
    labels = catalog_by_type()
    for g in _groups():
        gl = GROUP_BY_KEY[g.key].label
        k = f"g:{g.key}"
        out.append(Knob(k, f"{gl} (group)", "group", tuple(sorted({*W_GRID, p[k]})), p[k]))
        entries = signals_in_group(g.key)
        if len(entries) > 1:  # with one signal, its weight changes nothing
            for e in entries:
                k = f"s:{e.signal_type}"
                out.append(
                    Knob(
                        k,
                        f"{labels[e.signal_type].label} ({gl})",
                        "signal",
                        tuple(sorted({*W_GRID, p[k]})),
                        p[k],
                    )
                )
        if g.kind == "event":
            k = f"hl:{g.key}"
            out.append(Knob(k, f"{gl} half-life (days)", "half_life", lay.half_lives(g.key), p[k]))
    for ik in lay.indicators:  # R10b
        grid = tuple(float(i) for i in range(len(ik.options)))
        out.append(Knob(ik.key, ik.label, "indicator", grid, float(ik.base), ik.labels))
    return out


class IcPanel:
    """Daily (date x market) rank correlation of any composite with the forward return."""

    def __init__(self, rows: pl.DataFrame, splits: Splits, target: str) -> None:
        dates = rows.get_column("date").to_list()
        periods = [splits.period(d) for d in dates]
        keys = list(zip(dates, rows.get_column("market").to_list(), strict=True))
        uniq = sorted(set(keys))
        kid = {k: i for i, k in enumerate(uniq)}
        sid = {s: i for i, s in enumerate(sorted(set(rows.get_column("security_id").to_list())))}
        self.r = np.array([kid[k] for k in keys])
        self.c = np.array([sid[s] for s in rows.get_column("security_id").to_list()])
        self.shape = (len(uniq), len(sid))
        self.year = np.array([d.year for d, _ in uniq])
        per = {}
        for k, p in zip(keys, periods, strict=True):
            per[k] = p
        self.period = np.array([per[k] for k in uniq])
        y = self._ranked(rows.get_column(target).cast(pl.Float64).to_numpy())
        self.n = np.sum(~np.isnan(y), axis=1)
        self.yc = y - np.nanmean(y, axis=1, keepdims=True)
        self.yss = np.nansum(self.yc**2, axis=1)
        self.design_years = sorted({int(v) for v in self.year[self.period == "design"]})
        self.valid_years = sorted({int(v) for v in self.year[self.period == "validation"]})
        mon = np.array([d.year * 12 + d.month - 1 for d, _ in uniq], dtype=np.int64)
        self.months = np.unique(mon)  # sorted month numbers (year * 12 + month - 1)
        self.month_i = np.searchsorted(self.months, mon)
        self.design_month = np.zeros(self.months.size, dtype=bool)
        self.design_month[self.month_i[self.period == "design"]] = True

    def known_before(self, year: int, purge_days: int) -> np.ndarray:
        """The months whose forward returns were all known before `year` began: a month's
        labels look `purge_days` (calendar) past its last day."""
        first = date(year, 1, 1)
        out = np.zeros(self.months.size, dtype=bool)
        for i, m in enumerate(self.months.tolist()):
            y, mo = divmod(int(m), 12)
            last = date(y + (mo == 11), (mo + 1) % 12 + 1, 1) - timedelta(days=1)
            out[i] = last + timedelta(days=purge_days) < first
        return out

    def _ranked(self, values: np.ndarray) -> np.ndarray:
        m = np.full(self.shape, np.nan)
        m[self.r, self.c] = values
        out: np.ndarray = rankdata(m, axis=1, nan_policy="omit")
        return out

    def ics(self, comp: np.ndarray) -> np.ndarray:
        x = self._ranked(comp)
        xc = x - np.nanmean(x, axis=1, keepdims=True)
        den = np.sqrt(np.nansum(xc**2, axis=1) * self.yss)
        with np.errstate(invalid="ignore", divide="ignore"):
            ic = np.nansum(xc * self.yc, axis=1) / den
        ic[(self.n < MIN_STOCKS) | ~np.isfinite(ic)] = np.nan
        return ic


@dataclass
class Eval:
    design: float  # mean daily IC on the design years (nan if none)
    years: dict[int, float]  # mean daily IC per year (design and validation)
    month_sum: np.ndarray  # daily ICs added up by month (IcPanel.months), for walk-forwards
    month_n: np.ndarray  # ... and how many days each month had

    def before(self, months: np.ndarray) -> float:
        """Mean daily IC over the given months (a bool mask over IcPanel.months)."""
        n = float(self.month_n[months].sum())
        return float(self.month_sum[months].sum()) / n if n else math.nan


def _mean(a: np.ndarray) -> float:
    a = a[~np.isnan(a)]
    return float(a.mean()) if a.size else math.nan


@dataclass
class Search:
    readings: Readings  # all pass-1 rows
    mask: np.ndarray  # the rows the panel uses
    panel: IcPanel
    weights: tuple[float, float]
    cache: dict[tuple[tuple[str, float], ...], Eval] = field(default_factory=dict)

    @staticmethod
    def key(p: Point) -> tuple[tuple[str, float], ...]:
        return tuple(sorted((k, round(v, 4)) for k, v in p.items()))

    def ics(self, p: Point) -> np.ndarray:
        return self.panel.ics(self.readings.composite(p, self.weights)[self.mask])

    def __call__(self, p: Point) -> Eval:
        k = self.key(p)
        hit = self.cache.get(k)
        if hit is not None:
            return hit
        ic = self.ics(p)
        design = _mean(ic[self.panel.period == "design"])
        years = {
            y: _mean(ic[(self.panel.year == y) & (self.panel.period != "gap")])
            for y in self.panel.design_years + self.panel.valid_years
        }
        ok = ~np.isnan(ic)
        mi = self.panel.month_i[ok]
        size = self.panel.months.size
        msum = np.bincount(mi, weights=ic[ok], minlength=size).astype(np.float32)
        mn = np.bincount(mi, minlength=size).astype(np.int32)
        ev = Eval(design, years, msum, mn)
        self.cache[k] = ev
        return ev

    def design(self, p: Point) -> float:
        d = self(p).design
        return d if not math.isnan(d) else -1.0

    def validation(self, p: Point) -> float | None:
        ic = self.ics(p)
        v = _mean(ic[self.panel.period == "validation"])
        return None if math.isnan(v) else round(v, 4)


def _r(v: float | None, nd: int = 4) -> float | None:
    return None if v is None or math.isnan(v) else round(v, nd)


def _with(p: Point, k: str, v: float) -> Point:
    q = dict(p)
    q[k] = v
    return q


def _neighbours(p: Point, ks: list[Knob]) -> list[Point]:
    out = []
    for kn in ks:
        g = kn.grid
        cur = min(range(len(g)), key=lambda i: abs(g[i] - p[kn.key]))
        for j in (cur - 1, cur + 1):
            if 0 <= j < len(g):
                out.append(_with(p, kn.key, g[j]))
    return out


def shrink(p: Point, current: Point, ks: list[Knob]) -> Point:
    """Halfway toward equal weights inside each group and each category (weights switched
    off stay off); the split halfway back toward the current model's."""
    q = dict(p)
    keyset = {k.key for k in ks}
    levels: list[list[str]] = []
    for cat in SEARCH_CATS:
        levels.append([f"g:{g.key}" for g in _groups() if g.category == cat])
    for g in _groups():
        levels.append(
            [
                f"s:{e.signal_type}"
                for e in signals_in_group(g.key)
                if f"s:{e.signal_type}" in keyset
            ]
        )
    for level in levels:
        on = [k for k in level if q.get(k, 0) > 0]
        if len(on) < 2:
            continue
        mean = sum(q[k] for k in on) / len(on)
        for k in on:
            q[k] = round((1 - SHRINK) * q[k] + SHRINK * mean, 4)
    q["split"] = round((1 - SHRINK) * p["split"] + SHRINK * current["split"], 4)
    return q


def settle(p: Point, current: Point) -> Point:
    """Part of the way from the current model to `p` (weights and the split; indicator
    options and half-lives are taken as they are), every group at the floor at least."""
    q = dict(p)
    for k, v in p.items():
        if k == "split" or k.startswith(("g:", "s:")):
            q[k] = round(current.get(k, v) + STEP * (v - current.get(k, v)), 4)
        if k.startswith("g:"):
            q[k] = max(q[k], GROUP_FLOOR)
    return q


def wf_supports(wf: dict[str, Any] | None) -> tuple[bool, str]:
    """Whether the walk-forward backs the search: on design years it hadn't seen, picking the
    best did better than the current model on average, clearly enough."""
    if not wf:
        return False, "too few design years to check the search year by year"
    t, diff = wf.get("t"), wf.get("mean_diff") or 0.0
    if diff <= 0 or t is None or t < WF_MIN_T:
        return False, (
            f"year by year, the search didn't reliably beat the current model (better in "
            f"{wf.get('better_years')} of {len(wf.get('years') or [])} years, t "
            f"{t if t is not None else 'n/a'}; needs {WF_MIN_T:g})"
        )
    return True, ""


def nearby(
    centres: list[Point],
    ks: list[Knob],
    weight: dict[str, float],
    n: int,
    rnd: random.Random,
) -> list[Point]:
    """`n` points near `centres` (best first, picked more often): one to three knobs moved one
    step on their grid, the knobs that mattered most moved most often."""
    if not centres or n <= 0 or not ks:
        return []
    w = [weight.get(kn.key, 0.0) + 1e-4 for kn in ks]
    out = []
    for _ in range(n):
        p = dict(centres[min(int(rnd.expovariate(1.0)), len(centres) - 1)])
        picked: list[Knob] = []
        while len(picked) < min(rnd.randint(1, 3), len(ks)):
            kn = rnd.choices(ks, weights=w)[0]
            if kn not in picked:
                picked.append(kn)
        for kn in picked:
            j = min(range(len(kn.grid)), key=lambda i: abs(kn.grid[i] - p[kn.key]))
            j = min(len(kn.grid) - 1, max(0, j + rnd.choice((-1, 1))))
            p[kn.key] = kn.grid[j]
        out.append(p)
    return out


def recall(p: dict[str, float], ks: list[Knob], base: Point) -> Point:
    """A remembered weighting on this run's knobs: each value snapped to the knob's grid;
    knobs it doesn't know keep the current model's value."""
    out = dict(base)
    for kn in ks:
        if kn.key in p:
            v = float(p[kn.key])
            out[kn.key] = min(kn.grid, key=lambda g: (abs(g - v), g))
    return out


def _changes(p: Point, base: Point, ks: list[Knob]) -> list[dict[str, Any]]:
    return [
        {
            "knob": k.key,
            "label": k.label,
            "kind": k.kind,
            "from": round(base[k.key], 4),
            "to": round(p[k.key], 4),
            "from_label": k.show(base[k.key]),
            "to_label": k.show(p[k.key]),
        }
        for k in ks
        if abs(p[k.key] - base[k.key]) > 1e-9
    ]


def purge_days(h: int) -> int:
    """Calendar days a forward return over `h` sessions can reach past its date (with
    room for holidays)."""
    return math.ceil(h * 365 / 252) + 7


def picks(
    points: list[Point], s: Search, years: list[int], h: int, design_only: bool
) -> dict[int, Point]:
    """For each year: the point with the best mean IC over the months whose forward returns
    were all known before that year began (design months only when `design_only`)."""
    if not points:
        return {}
    evals = [s(p) for p in points]
    out: dict[int, Point] = {}
    for y in years:
        months = s.panel.known_before(y, purge_days(h))
        if design_only:
            months &= s.panel.design_month
        if not months.any():
            continue
        train = [e.before(months) for e in evals]
        ok = [i for i, v in enumerate(train) if not math.isnan(v)]
        if ok:
            out[y] = points[max(ok, key=lambda i: train[i])]
    return out


def lessons(base: Point, ks: list[Knob], s: Search, months: np.ndarray | None = None) -> Point:
    """Every knob at the value that did best moved alone (the rest at `base`), judged on
    `months` (all design months when None); a knob whose best doesn't beat `base` by
    LESSON_MIN keeps its value. Every group at the floor at least."""

    def ic(p: Point) -> float:
        e = s(p)
        return e.design if months is None else e.before(months)

    at_base = ic(base)
    out = dict(base)
    if math.isnan(at_base):
        return out
    for kn in ks:
        tried = [(ic(_with(base, kn.key, v)), v) for v in kn.grid]
        ok = [(i, v) for i, v in tried if not math.isnan(i)]
        if not ok:
            continue
        top, v = max(ok, key=lambda x: x[0])  # the first of equal values
        if top - at_base > LESSON_MIN:
            out[kn.key] = v
    for k in out:
        if k.startswith("g:"):
            out[k] = max(out[k], GROUP_FLOOR)
    return out


def lesson_picks(
    base: Point, ks: list[Knob], s: Search, years: list[int], h: int, design_only: bool
) -> dict[int, Point]:
    """`picks` for lessons: for each year, the lessons on the months whose forward returns
    were all known before it began (design months only when `design_only`)."""
    out: dict[int, Point] = {}
    for y in years:
        months = s.panel.known_before(y, purge_days(h))
        if design_only:
            months &= s.panel.design_month
        if months.any():
            out[y] = lessons(base, ks, s, months)
    return out


def judge_years(s: Search) -> list[int]:
    """The years the walk-forward judge trades: after the first few design years, up to the
    last validation year (never the holdout)."""
    yrs = s.panel.design_years
    if len(yrs) <= WF_MIN_YEARS:
        return []
    return [*yrs[WF_MIN_YEARS:], *s.panel.valid_years]


def walk_forward(
    points: list[Point], s: Search, current: Point, h: int = 0
) -> dict[str, Any] | None:
    """For each design year after the first few: the point with the best mean IC over the
    earlier design years (only the part whose forward returns were known by then), and its
    IC in that year, against the current model's."""
    yrs = s.panel.design_years
    if len(yrs) <= WF_MIN_YEARS or not points:
        return None
    chosen = picks(points, s, yrs[WF_MIN_YEARS:], h, design_only=True)
    return year_by_year(chosen, s, current, len(points))


def year_by_year(
    chosen: dict[int, Point], s: Search, current: Point, points: int
) -> dict[str, Any] | None:
    """Each year's pick's IC in that year, against the current model's."""
    cur = s(current)
    rows = []
    for y, p in chosen.items():
        a, b = s(p).years.get(y, math.nan), cur.years.get(y, math.nan)
        if not (math.isnan(a) or math.isnan(b)):
            rows.append({"year": y, "search_ic": round(a, 4), "current_ic": round(b, 4)})
    if not rows:
        return None
    d = np.array([r["search_ic"] - r["current_ic"] for r in rows])
    t = (
        float(d.mean() / (d.std(ddof=1) / math.sqrt(d.size)))
        if d.size > 1 and d.std() > 0
        else None
    )
    return {
        "years": rows,
        "mean_diff": round(float(d.mean()), 4),
        "t": _r(t, 2),
        "better_years": int((d > 0).sum()),
        "points": points,
    }


MAX_OFF_SHARE = 0.005  # fast composites allowed to differ from score()'s (float rounding)


def agreement(
    rows: pl.DataFrame, readings: Readings, current: ModelConfig, col: str
) -> dict[str, Any]:
    """How closely the fast re-scoring matches score() for the current model (news left
    out), on every pass-1 row."""
    w = (current.category_weight("technical"), current.category_weight("fundamental"))
    fast = readings.composite(point_of(current), w)
    real = rows.get_column(col).cast(pl.Float64).to_numpy()
    d = np.abs(fast - real)
    off = float((d > 0.11).mean()) if d.size else 0.0
    return {
        "rows": int(d.size),
        "max_diff": round(float(d.max()), 2) if d.size else 0.0,
        "share_off": round(off, 5),
        "ok": off <= MAX_OFF_SHARE,
    }


def run(
    rows: pl.DataFrame,
    readings: Readings,
    current: ModelConfig,
    splits: Splits,
    target: str,
    size: str,
    progress: Progress | None = None,
    seed: int = SEED,
    memory: SearchMemory | None = None,
    h: int = 0,
    pick: str = "plateau",
) -> dict[str, Any]:
    """rows: pass 1's sample rows with the captured readings (fast.capture) and `target`
    (the forward return over `h` sessions). `pick`: plateau (search, then move part of the
    way) or lessons (every knob at its best alone; see the module notes)."""
    if pick not in PICKS:
        raise ValueError(f"pick must be one of {PICKS}")
    as_lessons = pick == "lessons"
    if as_lessons:
        memory = None  # lessons come from this run's own sweeps only
    eff = EFFORT.get(size, EFFORT["full"])
    if as_lessons:
        eff = Effort(0, 0, 0, 1)

    def prog(frac: float, stage: str) -> None:
        if progress:
            progress(frac, stage)

    dates = rows.get_column("date").unique().to_list()
    keep = [d for d in dates if splits.period(d) in ("design", "validation")]
    mask = (
        rows.get_column("in_universe").fill_null(False).to_numpy()
        & rows.get_column(target).is_not_null().to_numpy()
        & rows.get_column("date").is_in(keep).to_numpy()
    )
    df = rows.filter(pl.Series(mask))
    design_days = [d for d in keep if splits.period(d) == "design"]
    if df.is_empty() or not df.get_column("date").is_in(design_days).any():
        return {"error": "No design-year rows to search on."}
    weights = (current.category_weight("technical"), current.category_weight("fundamental"))
    if sum(weights) <= 0:
        return {"error": "The model gives technicals and fundamentals no weight."}
    s = Search(readings, mask, IcPanel(df, splits, target), weights)
    ks = knobs(current, readings.lay)
    base = point_of(current)
    base = {k: round(v, 4) for k, v in base.items()}
    rnd = random.Random(seed)  # noqa: S311  (reproducible sampling, not security)

    # 1. one knob at a time
    sens: list[dict[str, Any]] = []
    unguided: list[Point] = [base]
    for i, kn in enumerate(ks):
        pts = [_with(base, kn.key, v) for v in kn.grid]
        unguided += pts
        ic = [_r(s(p).design) for p in pts]
        ok = [v for v in ic if v is not None]
        sens.append(
            {
                "knob": kn.key,
                "label": kn.label,
                "kind": kn.kind,
                "base": kn.base,
                "values": list(kn.grid),
                "labels": [kn.show(v) for v in kn.grid],
                "base_label": kn.show(kn.base),
                "ic": ic,
                "range": round(max(ok) - min(ok), 4) if ok else None,
                "best": kn.grid[ic.index(max(ok))] if ok else None,
                "best_label": kn.show(kn.grid[ic.index(max(ok))]) if ok else None,
            }
        )
        prog(0.15 * (i + 1) / len(ks), f"Deep search: one knob at a time {i + 1}/{len(ks)}")

    # earlier runs' best weightings (search memory), adapted to this run's knobs, and the
    # knobs that mattered (here, one at a time, and in earlier runs)
    plan = schedule(eff, memory)
    prior = memory.influence if memory is not None else {}
    recalled = [recall(m.point, ks, base) for m in (memory.points if memory else [])]
    weight = {x["knob"]: float(x["range"] or 0) + prior.get(x["knob"], 0.0) for x in sens}
    order = sorted(ks, key=lambda kn: -weight.get(kn.key, 0.0))

    # 2a. broad: random points anywhere (fewer as the memory matures, never under a third)
    total = plan.random + plan.local
    for i in range(plan.random):
        p = {kn.key: rnd.choice(kn.grid) for kn in ks}
        unguided.append(p)
        s(p)
        if i % 50 == 0:
            prog(0.15 + 0.3 * i / total, f"Deep search: random points {i}/{plan.random}")
    # 2b. narrow: near the remembered plateaus (the better ones more often), moving the knobs
    # that mattered most often. Guided points: never part of the walk-forward.
    local = nearby(sorted(recalled, key=s.design, reverse=True), order, weight, plan.local, rnd)
    for i, p in enumerate(local):
        s(p)
        if i % 50 == 0:
            prog(
                0.15 + 0.3 * (plan.random + i) / total,
                f"Deep search: near earlier best {i}/{plan.local}",
            )
    starts = sorted(unguided, key=s.design, reverse=True)[: eff.starts]
    taken = {s.key(q) for q in starts}
    mem_starts: list[Point] = []
    for p in sorted([*recalled, *local], key=s.design, reverse=True):
        if len(mem_starts) >= plan.memory_starts:
            break
        if s.key(p) not in taken:
            mem_starts.append(p)
            taken.add(s.key(p))
    all_starts = [*starts, *mem_starts]
    for si, p in enumerate(all_starts):
        cur = dict(p)
        for _ in range(eff.sweeps):
            for kn in order:
                cur = max((_with(cur, kn.key, v) for v in kn.grid), key=s.design)
        prog(
            0.45 + 0.3 * (si + 1) / len(all_starts),
            f"Deep search: guided {si + 1}/{len(all_starts)}",
        )

    # 3. pairs among the most influential knobs (this run and earlier ones)
    ranked: list[dict[str, Any]] = sorted(
        (x for x in sens if weight.get(x["knob"])), key=lambda x: -weight[x["knob"]]
    )[:PAIR_KNOBS]
    by_key = {k.key: k for k in ks}
    pairs = []
    for a in range(len(ranked)):
        for b in range(a + 1, len(ranked)):
            ka, kb = by_key[str(ranked[a]["knob"])], by_key[str(ranked[b]["knob"])]
            z = [
                [_r(s(_with(_with(base, ka.key, va), kb.key, vb)).design) for va in ka.grid]
                for vb in kb.grid
            ]
            pairs.append(
                {
                    "x": ka.label,
                    "y": kb.label,
                    "x_values": list(ka.grid),
                    "y_values": list(kb.grid),
                    "ic": z,
                }
            )
    prog(0.8, "Deep search: pairs")

    # 4. choose: plateau among the best, then shrink
    seen = {s.key(p): p for p in [*unguided, *[dict(k) for k in s.cache]]}
    best = (
        [lessons(base, ks, s)]
        if as_lessons
        else sorted(seen.values(), key=s.design, reverse=True)[: eff.top]
    )
    plateau: dict[tuple[tuple[str, float], ...], float] = {}
    for i, p in enumerate(best):
        vals = [s.design(q) for q in [p, *_neighbours(p, ks)]]
        plateau[s.key(p)] = sum(vals) / len(vals)
        prog(0.8 + 0.15 * (i + 1) / len(best), f"Deep search: plateau {i + 1}/{len(best)}")
    peak = max(best, key=lambda p: plateau[s.key(p)])
    if as_lessons:
        chosen = peak
        yrs = s.panel.design_years
        wf = (
            year_by_year(
                lesson_picks(base, ks, s, yrs[WF_MIN_YEARS:], h, design_only=True),
                s,
                base,
                len(unguided),
            )
            if len(yrs) > WF_MIN_YEARS
            else None
        )
        folds = lesson_picks(base, ks, s, judge_years(s), h, design_only=False)
    else:
        chosen = settle(shrink(peak, base, ks), base)
        wf = walk_forward(unguided, s, base, h)  # unguided only: never the remembered points
        # the walk-forward judge's weightings: one per year, re-picked on the years before
        # it (validation years included once they are past; unguided points only)
        folds = picks(unguided, s, judge_years(s), h, design_only=False)
    supported, why_not = wf_supports(wf)
    prog(1.0, "Deep search: done")

    top = [
        {
            "rank": i + 1,
            "design_ic": _r(s(p).design),
            "plateau_ic": _r(plateau[s.key(p)]),
            "validation_ic": s.validation(p),
            "changes": len(_changes(p, base, ks)),
            "biggest": [c["label"] for c in changes_order(_changes(p, base, ks))[:3]],
        }
        for i, p in enumerate(best)
    ]
    return {
        "knobs": sorted(sens, key=lambda x: -(x["range"] or 0)),
        "pairs": pairs,
        "top": top,
        "current": {"design_ic": _r(s(base).design), "validation_ic": s.validation(base)},
        "peak": {
            "design_ic": _r(s(peak).design),
            "plateau_ic": _r(plateau[s.key(peak)]),
            "validation_ic": s.validation(peak),
        },
        "chosen": {
            "design_ic": _r(s(chosen).design),
            "validation_ic": s.validation(chosen),
            "changes": _changes(chosen, base, ks),
        },
        "walk_forward": wf,
        "supported": supported,
        "why_not": why_not,
        "seed": seed,
        "pick": pick,
        "evaluated": len(s.cache),
        "knob_count": len(ks),
        "point": chosen,
        "folds": folds,  # popped by the pipeline (not stored)
        # passed on to later runs: design-year numbers only
        "memory": {
            **pack([(p, s.design(p), plateau[s.key(p)]) for p in best[:REMEMBER]]),
            "influence": {str(x["knob"]): x["range"] for x in sens if x["range"] is not None},
        },
        "recalled": {
            "runs": list(memory.runs) if memory else [],
            "points": len(recalled),
            "starts": len(mem_starts),
            "maturity": plan.maturity,
            "random": plan.random,
            "local": len(local),
            "best_recalled_ic": _r(max((s.design(p) for p in recalled), default=None)),
            "best_random_ic": _r(s.design(starts[0])) if starts else None,
            "peak_recalled": any(s.key(peak) == s.key(p) for p in recalled),
            "best_local_ic": _r(max((s.design(p) for p in local), default=None)),
        },
    }
