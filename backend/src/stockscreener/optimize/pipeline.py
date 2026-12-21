"""Glue between the scoring passes and the search stages. `run_offline` does everything in
this process from in-memory inputs (tests, and small runs); service.py does the same from the
database with worker processes."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import polars as pl

from stockscreener.backtest.config import StrategyConfig
from stockscreener.backtest.history import PriceSeries, ScoreSeries, SecurityInputs, price_series
from stockscreener.backtest.service import Membership
from stockscreener.backtest.simulate import FxTable, SimSecurity, simulate
from stockscreener.optimize import deep as deep_search
from stockscreener.optimize import judge as wf_judge
from stockscreener.optimize import ml as ml_train
from stockscreener.optimize.config import OptimizerSpec, Rules
from stockscreener.optimize.fast import Layout, Readings, config_of, layout
from stockscreener.optimize.panel import CHECK_COL, Shared, daily_series, sample_rows
from stockscreener.optimize.rules import Runner, SimData
from stockscreener.optimize.search import (
    Windows,
    acceptance,
    checks_stage,
    cutoff_levels,
    final_config,
    for_history,
    permissive,
    recommended_strategy,
    rules_stage,
    windows,
)
from stockscreener.optimize.weights import Candidate, candidates, comp_col, judge
from stockscreener.research.config import ResearchError, Splits
from stockscreener.research.dataset import fwd_col, sample_days
from stockscreener.scoring.config import ModelConfig
from stockscreener.scoring.pit import FxObs, SecurityRef

Progress = Callable[[float, str], None]


@dataclass
class Context:
    spec: OptimizerSpec
    current: ModelConfig
    suggested: ModelConfig | None
    start: date
    end: date
    markets: set[str]
    membership: dict[int, Membership]
    benchmarks: dict[str, pl.DataFrame]
    fx_frame: pl.DataFrame
    fx_obs: list[FxObs]
    cands: list[Candidate] = field(default_factory=list)
    deep: dict[str, Any] | None = None  # the deep search's results (R10a), when asked for
    ml: dict[str, Any] | None = None  # the machine-learning model's training (A3)
    folds: list[wf_judge.Fold] = field(default_factory=list)  # the walk-forward judge's years

    @property
    def horizon(self) -> str:
        return self.current.horizon

    @property
    def h(self) -> int:
        return self.spec.main_horizon(self.current)

    def layout(self) -> Layout:
        return layout(self.current, self.spec.deep_indicators)

    @property
    def splits(self) -> Splits:
        return Splits(self.start, self.end, self.spec.research_spec(), self.h)

    def pass1(self) -> Shared:
        if self.spec.ml:
            # the model is trained after this pass; it is compared with the current model
            self.cands = [Candidate("current", "Current model", self.current, "base")]
        elif self.current.ml is not None:
            raise ResearchError(
                "This is a machine-learning model: its weights aren't used, so there's "
                'nothing to search. Tick "Machine-learning model" to retrain it, or pick a '
                "weighted model."
            )
        else:
            self.cands = candidates(self.current, self.suggested)
        days = {
            m: sample_days(m, self.start, self.end, self.spec.sample_step) for m in self.markets
        }
        return Shared(
            self.benchmarks,
            self.fx_frame,
            self.fx_obs,
            self.start,
            self.end,
            days,
            self.h,
            {c.key: c.config for c in self.cands},
            self.current,
            self.layout() if self.spec.deep else None,
            for_history(self.current) if self.spec.deep else None,
            features=self.spec.ml,
        )


@dataclass
class Chosen:
    weights: dict[str, Any]
    config: ModelConfig  # chosen weights, model's own cutoffs
    entries: list[float]
    exits: list[float]

    def pass2(self, ctx: Context) -> Shared:
        return Shared(
            ctx.benchmarks,
            ctx.fx_frame,
            ctx.fx_obs,
            ctx.start,
            ctx.end,
            {},
            ctx.h,
            {
                "model": permissive(self.config, self.entries),
                # the checks compare with the champion when Autopilot names one
                "current": for_history(ctx.spec.champion or ctx.current),
            },
            ctx.current,
        )


def run_deep(ctx: Context, rows: pl.DataFrame, progress: Progress | None = None) -> pl.DataFrame:
    """The deep search (R10a): adds its weighting as the candidate "deep" (with its
    composite as a column of `rows`), or records why it couldn't run."""
    readings = Readings(rows, ctx.layout())
    check = deep_search.agreement(rows, readings, ctx.current, CHECK_COL)
    if not check["ok"]:
        ctx.deep = {
            "error": "The fast re-scoring didn't match the scoring engine "
            f"({check['share_off']:.2%} of rows differ; largest gap {check['max_diff']} "
            "points), so the deep search was skipped.",
            "check": check,
        }
        return rows
    res = deep_search.run(
        rows,
        readings,
        ctx.current,
        ctx.splits,
        fwd_col(ctx.h),
        ctx.spec.size,
        progress,
        seed=ctx.spec.seed,
        memory=ctx.spec.memory,
        h=ctx.h,
        pick=ctx.spec.deep_pick,
    )
    res["check"] = check
    picks = res.pop("folds", None) or {}
    if "error" in res:
        ctx.deep = res
        return rows
    point = res.pop("point")
    lessons = ctx.spec.deep_pick == "lessons"
    cfg = config_of(
        ctx.current,
        point,
        "Lessons of the deep search (ADR 0026)." if lessons else "Deep search (R10a).",
    )
    # chosen only if the year-by-year check backs it (else reported, not used); lessons are
    # always tested as they are: the year-by-year judge and the checks decide (ADR 0026)
    ctx.cands.append(
        Candidate(
            "deep",
            "Lessons of the deep search" if lessons else "Deep search",
            cfg,
            "base",
            selectable=lessons or res["supported"],
        )
    )
    ctx.deep = res
    w = (ctx.current.category_weight("technical"), ctx.current.category_weight("fundamental"))
    ctx.folds = wf_judge.folds(rows, readings, picks, w, windows(ctx.splits, ctx.start, ctx.end))
    return rows.with_columns(pl.Series(comp_col("deep"), readings.composite(point, w)))


def run_ml(ctx: Context, rows: pl.DataFrame, progress: Progress | None = None) -> pl.DataFrame:
    """Trains the model on the design years and adds it as the candidate "ml"."""
    if progress:
        progress(0.0, "Training the machine-learning model")
    try:
        model = ml_train.train(rows, ctx.splits, fwd_col(ctx.h), ctx.h)
    except ml_train.TrainingError as exc:
        raise ResearchError(str(exc)) from exc
    cfg = ml_train.ml_config(ctx.current, model)
    ctx.cands.append(Candidate("ml", "Machine-learning model", cfg, "base"))
    ctx.ml = ml_train.describe(model)
    return rows.with_columns(ml_train.composites(rows, model).alias(comp_col("ml")))


def after_pass1(
    ctx: Context, frames: list[pl.DataFrame], progress: Progress | None = None
) -> Chosen:
    rows = pl.concat(frames, how="diagonal_relaxed")
    if ctx.spec.deep:
        rows = run_deep(ctx, rows, progress)
    if ctx.spec.ml:
        rows = run_ml(ctx, rows, progress)
    w = judge(rows, ctx.cands, ctx.splits, fwd_col(ctx.h), ctx.h, ctx.spec.sample_step)
    if ctx.spec.ml:
        # the run tests the trained model, whatever its design-year IC (which is in-sample:
        # it learned from those years); the validation years judge it
        w["chosen"] = "ml"
        w["why"] = (
            "this run tests a machine-learning model; its design-year IC is in-sample (it "
            "was trained on those years), so only the validation years judge it"
        )
    if ctx.deep and "supported" in ctx.deep and not ctx.deep["supported"]:
        w["why"] += f"; the deep search's weights weren't used: {ctx.deep['why_not']}"
    cfg = next(c.config for c in ctx.cands if c.key == w["chosen"])
    entries, exits = cutoff_levels(rows, w["chosen"], ctx.splits, cfg)
    return Chosen(w, cfg, entries, exits)


def sim_data(
    ctx: Context,
    refs: dict[int, SecurityRef],
    daily: list[tuple[int, PriceSeries, dict[str, ScoreSeries]]],
    sectors: dict[int, str | None] | None = None,
) -> SimData:
    model, current = [], []
    sectors = sectors or {}
    for sid, prices, series in daily:
        ref = refs[sid]
        m = ctx.membership.get(sid)
        sec = sectors.get(sid)
        model.append(SimSecurity(ref, ref.symbol, prices, series["model"], m, sec))
        current.append(SimSecurity(ref, ref.symbol, prices, series["current"], m, sec))
    bench = {k: price_series(v) for k, v in ctx.benchmarks.items()}
    return SimData(model, current, bench, ctx.fx_obs, ctx.spec.base_currency)


def no_trades(data: SimData, win: Windows, probe: StrategyConfig | None = None) -> str:
    """Why no rules setting produced a result: the design years' ratings and scores, and
    (with `probe`) what one simulation did with them."""
    a, b = win.design
    n = buys = 0
    comps: list[float] = []
    for sec in data.model:
        sc = sec.scores
        for k, d in enumerate(sc.dates):
            if a <= d <= b and sec.member(d):
                n += 1
                if sc.ratings[k] in ("Buy", "Strong Buy"):
                    buys += 1
                    comps.append(float(sc.composite[k]))
    if n == 0:
        return (
            f"No stock had a score on a day it was in the index during the design years "
            f"({a} to {b}). Check that price history and index lists have been downloaded."
        )
    msg = (
        f"No trading-rules setting made any trades on the design years ({a} to {b}): "
        f"{buys} of {n} stock-days were rated Buy or Strong Buy."
    )
    if comps:
        p5, p50, p95 = np.percentile(comps, [5, 50, 95])
        msg += f" Their scores: 5% {p5:.1f}, median {p50:.1f}, 95% {p95:.1f}."
        if p5 == p95 == 50.0:
            return msg + (
                " Every score is exactly 50 (neutral): this model's weights leave out every "
                "signal that has history (often a research suggestion where nothing passed). "
                "Pick another version, or roll back on the Models page (Versions tab)."
            )
    if probe is not None:
        res = simulate(data.model, *_sim_args(data), probe, a, b, data.base_currency)
        buys_ordered = sum(1 for o in res.orders if o.side == "buy")
        msg += (
            f" One simulation (buy at {probe.min_entry_score}, "
            f"{probe.max_positions} stocks) placed {buys_ordered} buy orders"
        )
        msg += (
            "; unfilled: " + ", ".join(f"{k} {v}" for k, v in res.unfilled.items())
            if res.unfilled
            else ""
        )
        msg += f"; {len(res.trades)} trades."
    return msg


def _sim_args(data: SimData) -> tuple[Any, FxTable]:
    return data.benchmarks, data.table()


def finish(
    ctx: Context, chosen: Chosen, data: SimData, workers: int, progress: Progress | None = None
) -> dict[str, Any]:
    """Rules search and checks. Returns everything the report needs."""
    win = windows(ctx.splits, ctx.start, ctx.end)
    th = chosen.config.thresholds
    runner = Runner(data, workers)

    def sub(lo: float, hi: float) -> Progress:
        def f(frac: float, stage: str) -> None:
            if progress:
                progress(lo + (hi - lo) * frac, stage)

        return f

    try:
        rs = rules_stage(
            runner,
            ctx.spec,
            ctx.horizon,
            win,
            chosen.entries,
            chosen.exits,
            round(th.buy, 1),
            round(th.sell, 1),
            sub(0.0, 0.7),
        )
        if "error" in rs:
            probe = Rules(10, 1, None, 63, round(th.buy, 1), round(th.sell, 1))
            return {
                "error": no_trades(data, win, probe.strategy(ctx.spec, ctx.horizon)),
                "weights": chosen.weights,
                "deep": ctx.deep,
            }
        ck = checks_stage(
            runner, ctx.spec, ctx.horizon, win, rs["chosen"], rs["outcomes"], sub(0.7, 0.95)
        )
    finally:
        runner.close()
    if progress and ctx.folds:
        progress(0.95, "Walk-forward judge: a year at a time")
    buy_line = permissive(chosen.config, chosen.entries).thresholds.buy
    judged = wf_judge.run(ctx.folds, data, ctx.spec, ctx.horizon, buy_line)
    accept = acceptance(ck, chosen.weights, ctx.spec.max_trades_per_year)
    if judged is not None:
        accept += wf_judge.checks(judged)
    rules = rs["chosen"]
    label = chosen.weights["candidates"][chosen.weights["chosen"]]["label"]
    suggested = final_config(chosen.config, rules, f"Optimized: {label}; {rules.key()}.")
    return {
        "weights": chosen.weights,
        "rules": {k: v for k, v in rs.items() if k not in ("outcomes", "scores")},
        "checks": ck,
        "acceptance": accept,
        "judge": judged,
        "suggested": suggested,
        "strategy": recommended_strategy(rules, ctx.spec, ctx.horizon),
        "windows": win,
        "trials": len(ctx.cands) + len(rs["outcomes"]) + deep_trials(ctx),
        "deep": ctx.deep,
        "ml": ctx.ml,
    }


def deep_trials(ctx: Context) -> int:
    """Every weighting the deep search tried counts as a trial."""
    return int((ctx.deep or {}).get("evaluated", 0))


def run_offline(
    ctx: Context, inputs: list[SecurityInputs], workers: int = 1, progress: Progress | None = None
) -> dict[str, Any]:
    s1 = ctx.pass1()
    frames = [
        f
        for inp in inputs
        if (f := sample_rows(inp, ctx.membership.get(inp.ref.id), s1)) is not None
    ]
    chosen = after_pass1(ctx, frames)
    s2 = chosen.pass2(ctx)
    daily = [d for inp in inputs if (d := daily_series(inp, ctx.membership.get(inp.ref.id), s2))]
    data = sim_data(
        ctx, {inp.ref.id: inp.ref for inp in inputs}, daily, {i.ref.id: i.sector for i in inputs}
    )
    return finish(ctx, chosen, data, workers, progress)
