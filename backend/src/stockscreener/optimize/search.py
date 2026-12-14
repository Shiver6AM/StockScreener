"""The optimizer's stages, independent of the database (see service.py for the job).

1. Weights: judge each candidate's composite by IC on the design years (weights.judge).
2. Rules: simulate the rules grid on the design years with the chosen weights; pick from a
   plateau; then the Buy/Sell cutoffs around it, also from a plateau.
3. Checks: validation years vs the current model and both benchmarks; costs x2; random picks;
   deflated Sharpe and PBO over every rules trial; bootstrap; each year left out.
Nothing after the design years influences a choice.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
import polars as pl

from stockscreener.backtest.config import StrategyConfig, default_strategy
from stockscreener.optimize.checks import (
    ANNUAL,
    bootstrap,
    deflated_sharpe,
    leave_year_out,
    pbo,
    percentile_rank,
    sharpe,
)
from stockscreener.optimize.config import (
    ENTRY_QUANTILES,
    EXIT_QUANTILES,
    OVERLAY_MARGIN,
    OptimizerSpec,
    Rules,
    cutoff_grid,
    overlay_grid,
    rule_axes,
    rule_grid,
)
from stockscreener.optimize.rules import (
    Job,
    Outcome,
    Runner,
    choose,
    heatmap,
    objective,
    plateau,
    trial_matrix,
)
from stockscreener.optimize.weights import comp_col
from stockscreener.research.config import Splits
from stockscreener.scoring.catalog import NO_HISTORY_CATEGORIES
from stockscreener.scoring.config import ModelConfig, Thresholds

Progress = Callable[[float, str], None]


@dataclass
class Windows:
    design: tuple[date, date]
    validation: tuple[date, date] | None


def windows(splits: Splits, start: date, end: date) -> Windows:
    d_end = min(date(splits.design_end, 12, 31), end)
    v_start = date(splits.design_end + 1, 1, 1)
    v_end = min(date(splits.validation_end, 12, 31), end)
    return Windows((start, d_end), (v_start, v_end) if v_start < v_end else None)


def cutoff_levels(
    rows: pl.DataFrame, key: str, splits: Splits, config: ModelConfig
) -> tuple[list[float], list[float]]:
    """Buy and Sell cutoffs to try: the model's own, and score levels that the top 20/10/5%
    (buy) or the top half / top 30% (sell) of design-year scores reached."""
    col = comp_col(key)
    dates = rows.get_column("date").unique().to_list()
    design_days = [d for d in dates if splits.period(d) == "design"]
    design = rows.filter(pl.col("in_universe") & pl.col("date").is_in(design_days))
    vals = design.get_column(col).drop_nulls().to_numpy()
    th = config.thresholds
    entries = {round(th.buy, 1)}
    exits = {round(th.sell, 1)}
    if vals.size:
        entries |= {round(float(np.quantile(vals, q)), 1) for q in ENTRY_QUANTILES}
        exits |= {round(float(np.quantile(vals, q)), 1) for q in EXIT_QUANTILES}
    return sorted(entries), sorted(exits)


def for_history(config: ModelConfig) -> ModelConfig:
    """The model as used on past years: news left out. News only exists from when the app
    started collecting it, so in past years the news category was always missing and the
    confidence (the share of the model's data present) was understated, and the
    low-confidence rule turned nearly every Buy into Hold. With news at weight 0, confidence
    is measured on technicals and fundamentals where they exist, and the rule still applies.
    The composite is unchanged (a missing category already counts for nothing). The
    suggested model keeps its news weights for live use."""
    cats = dict(config.categories)
    changed = False
    for cat in NO_HISTORY_CATEGORIES:  # social likewise (Reddit posts are kept from now on)
        if config.category_weight(cat) > 0:
            cats[cat] = cats[cat].model_copy(update={"weight": 0.0})
            changed = True
    return config.model_copy(update={"categories": cats}) if changed else config


def permissive(config: ModelConfig, entries: list[float]) -> ModelConfig:
    """The chosen weights with a Buy cutoff low enough for every entry level to be tried;
    each trial then sets its own level (min_entry_score), and the model's liquidity and
    earnings-blackout rules still hold buys back as live (see `for_history`)."""
    config = for_history(config)
    th = config.thresholds
    buy = min([*entries, th.buy])
    sell = min(th.sell, buy - 0.5)
    new = Thresholds(
        strong_buy=max(th.strong_buy, buy),
        buy=buy,
        sell=sell,
        strong_sell=min(th.strong_sell, sell),
    )
    return config.model_copy(update={"thresholds": new})


def final_config(config: ModelConfig, rules: Rules, note: str) -> ModelConfig:
    """The chosen weights with the chosen cutoffs as its ratings (Buy at or above the entry
    level; Sell at or below the exit level)."""
    th = config.thresholds
    buy = round(rules.entry, 1)
    sell = round(min(rules.exit, buy - 0.5), 1)
    new = Thresholds(
        strong_buy=max(th.strong_buy, buy),
        buy=buy,
        sell=sell,
        strong_sell=min(th.strong_sell, sell),
    )
    desc = f"{config.description} {note}".strip()[:1000]
    return ModelConfig.model_validate(
        {**config.model_dump(), "thresholds": new.model_dump(), "description": desc}
    )


def recommended_strategy(rules: Rules, spec: OptimizerSpec, horizon: str) -> StrategyConfig:
    """The rules to use with the saved model version (in the Backtest Lab, later paper)."""
    return StrategyConfig.model_validate(
        {
            **default_strategy(horizon).model_dump(),
            "entry_ratings": ["Buy", "Strong Buy"],
            "exit_ratings": ["Sell", "Strong Sell"],
            "min_entry_score": None,
            "exit_below_score": None,
            "min_confidence": 0,
            "max_positions": rules.positions,
            "rebalance_every": rules.rebalance,
            "stop_loss_pct": rules.stop,
            "trailing_stop_pct": None,
            "take_profit_pct": None,
            "max_hold_sessions": rules.max_hold,
            # the risk rules the search kept (A2) and the dividend tax it assumed
            "market_filter_days": rules.market_filter,
            "max_per_sector": rules.sector_cap,
            "min_hold_sessions": rules.min_hold,
            "us_dividend_withholding_pct": spec.us_dividend_withholding_pct,
            "commission": spec.commission,
            "slippage_bps": spec.slippage_bps,
            "fx_fee_pct": spec.fx_fee_pct,
        }
    )


def _r(v: float | None, nd: int = 3) -> float | None:
    return round(v, nd) if v is not None else None


def years_of(o: Outcome) -> float:
    return len(o.returns) / ANNUAL


def trades_per_year(o: Outcome) -> float | None:
    """Round trips (a buy and its sale) a year."""
    t, y = o.stats.get("trades"), years_of(o)
    return None if t is None or y <= 0 else float(t) / y


def _brief(o: Outcome) -> dict[str, Any]:
    s = o.stats
    st = s["strategy"]
    return {
        "sharpe": st.get("sharpe"),
        "cagr": st.get("cagr"),
        "max_drawdown": st.get("max_drawdown"),
        "trades": s.get("trades"),
        "years": _r(years_of(o), 2),
        "trades_per_year": _r(trades_per_year(o), 1),
        "avg_hold": s.get("avg_hold"),
        "turnover": s.get("turnover"),
        "bench_max_drawdown": s["benchmark"].get("max_drawdown"),
        "bench_sharpe": s["benchmark"].get("sharpe"),
        "bench_cagr": s["benchmark"].get("cagr"),
        "ew_sharpe": s["benchmark_ew"].get("sharpe"),
        "ew_cagr": s["benchmark_ew"].get("cagr"),
        "excess_cagr": s.get("excess_cagr"),
        "excess_cagr_ew": s.get("excess_cagr_ew"),
    }


def rules_stage(
    runner: Runner,
    spec: OptimizerSpec,
    horizon: str,
    win: Windows,
    entries: list[float],
    exits: list[float],
    base_entry: float,
    base_exit: float,
    progress: Progress | None = None,
) -> dict[str, Any]:
    start, end = win.design
    grid = rule_grid(horizon, spec.size, base_entry, base_exit)

    def strategy(r: Rules) -> StrategyConfig:
        return r.strategy(spec, horizon)

    def prog(lo: float, hi: float, label: str) -> Callable[[int, int], None]:
        def f(i: int, n: int) -> None:
            if progress:
                progress(lo + (hi - lo) * i / n, f"{label}: {i}/{n}")

        return f

    outs = runner.run(
        [Job(r.key(), strategy(r), start, end) for r in grid], prog(0.0, 0.7, "Rules grid")
    )
    scores = {o.key: objective(o) for o in outs}
    pace = {o.key: trades_per_year(o) for o in outs}
    limit = spec.max_trades_per_year

    def within(keys: dict[str, float | None]) -> dict[str, float | None]:
        """Scores of the settings that keep to the trading pace (the others can't be
        chosen; if none do, all can, and the checks report the pace)."""
        if limit is None:
            return keys
        ok = {k: v for k, v in keys.items() if (pace.get(k) or 0.0) <= limit}
        if not any(v is not None for v in ok.values()):
            return keys
        return {k: (v if k in ok else None) for k, v in keys.items()}

    best = choose(grid, within(scores))
    if best is None:
        return {"error": "No trading-rules setting produced a result."}
    cut = [r for r in cutoff_grid(best, entries, exits) if r.key() not in scores]
    outs2 = runner.run(
        [Job(r.key(), strategy(r), start, end) for r in cut], prog(0.7, 0.85, "Buy/sell cutoffs")
    )
    for o in outs2:
        scores[o.key] = objective(o)
        pace[o.key] = trades_per_year(o)
    cut_all = cutoff_grid(best, entries, exits)
    chosen = choose(cut_all, within(scores), axes=("entry", "exit")) or best
    # risk rules on top (A2): each combination on the design years; one is kept only if it
    # beats the plain rules by a margin, so noise doesn't add rules
    over = [r for r in overlay_grid(chosen, horizon) if r.key() not in scores]
    outs3 = runner.run(
        [Job(r.key(), strategy(r), start, end) for r in over], prog(0.85, 1.0, "Risk rules")
    )
    for o in outs3:
        scores[o.key] = objective(o)
        pace[o.key] = trades_per_year(o)
    allowed = within(scores)
    plain = scores.get(chosen.key())
    risk_rows = []
    best_over = chosen
    for r in overlay_grid(chosen, horizon):
        s = scores.get(r.key())
        risk_rows.append(
            {
                "key": r.key(),
                "rules": r.overlays() or ["none"],
                "sharpe": _r(s, 2),
                "trades_per_year": _r(pace.get(r.key()), 1),
            }
        )
        if (
            s is not None
            and allowed.get(r.key()) is not None
            and plain is not None
            and r is not chosen
            and s > plain + OVERLAY_MARGIN
            and s > (scores.get(best_over.key()) or -99)
        ):
            best_over = r
    chosen = best_over
    all_outs = outs + outs2 + outs3
    by_key = {o.key: o for o in all_outs}
    smooth = plateau(grid, scores)
    table = sorted(
        (
            {
                "key": r.key(),
                "positions": r.positions,
                "rebalance": r.rebalance,
                "stop": r.stop,
                "max_hold": r.max_hold,
                "entry": r.entry,
                "exit": r.exit,
                "sharpe": _r(scores.get(r.key()), 2),
                "plateau": _r(smooth.get(r.key()), 2),
                "cagr": by_key[r.key()].stats["strategy"].get("cagr"),
                "max_drawdown": by_key[r.key()].stats["strategy"].get("max_drawdown"),
                "trades": by_key[r.key()].stats.get("trades"),
                "trades_per_year": _r(pace.get(r.key()), 1),
                "within_pace": limit is None or (pace.get(r.key()) or 0.0) <= limit,
            }
            for r in [*grid, *cut, *over]
        ),
        key=lambda x: -(x["sharpe"] or -99),
    )
    return {
        "grid_size": len(grid),
        "max_trades_per_year": limit,
        "cutoff_trials": len(cut),
        "risk_trials": len(over),
        "risk_rules": risk_rows,
        "axes": {k: list(v) for k, v in rule_axes(horizon, spec.size).items()},
        "entries": entries,
        "exits": exits,
        "best_rules": best,
        "chosen": chosen,
        "outcomes": all_outs,
        "scores": scores,
        "table": table,
        "heatmaps": [
            heatmap(grid, scores, "max_hold", "positions"),
            heatmap(grid, scores, "rebalance", "stop"),
        ],
    }


def checks_stage(
    runner: Runner,
    spec: OptimizerSpec,
    horizon: str,
    win: Windows,
    chosen: Rules,
    outcomes: list[Outcome],
    progress: Progress | None = None,
) -> dict[str, Any]:
    key = chosen.key()
    design_out = next(o for o in outcomes if o.key == key)
    mat = trial_matrix(outcomes)
    daily = np.array([sharpe(mat[:, j], annualize=False) or 0.0 for j in range(mat.shape[1])])
    out: dict[str, Any] = {
        "design": _brief(design_out),
        "trials": len(outcomes),
        "prior_trials": spec.prior_trials,
        "deflated_sharpe": _r(
            deflated_sharpe(design_out.returns.astype(float), daily, spec.prior_trials)
        ),
        "pbo": pbo(mat),
        "bootstrap": bootstrap(design_out.returns.astype(float)),
        "leave_year_out": leave_year_out(design_out.dates, design_out.returns.astype(float)),
    }
    current = baseline_strategy(spec, horizon)
    out["baseline"] = "champion" if spec.champion is not None else "start"
    jobs = [Job("current_design", current, *win.design, which="current")]
    if win.validation is not None:
        v0, v1 = win.validation
        jobs += [
            Job("chosen_validation", chosen.strategy(spec, horizon), v0, v1),
            Job("chosen_validation_costs2", chosen.strategy(spec, horizon, 2.0), v0, v1),
            Job("current_validation", current, v0, v1, which="current"),
        ]
        jobs += [
            Job(f"random_{i}", chosen.strategy(spec, horizon), v0, v1, shuffle_seed=1000 + i)
            for i in range(spec.random_portfolios)
        ]

    def prog(i: int, n: int) -> None:
        if progress:
            progress(i / n, f"Checks: {i}/{n} simulations")

    res = {o.key: o for o in runner.run(jobs, prog)}
    out["current_design"] = _brief(res["current_design"])
    if win.validation is not None:
        val = res["chosen_validation"]
        out["validation"] = _brief(val)
        out["validation_costs2"] = _brief(res["chosen_validation_costs2"])
        out["current_validation"] = _brief(res["current_validation"])
        rand = [objective(o) for k, o in res.items() if k.startswith("random_")]
        rand_ok = [r for r in rand if r is not None]
        own = objective(val)
        out["random"] = {
            "runs": len(rand_ok),
            "median_sharpe": _r(float(np.median(rand_ok)), 2) if rand_ok else None,
            "p95_sharpe": _r(float(np.percentile(rand_ok, 95)), 2) if rand_ok else None,
            "beats": _r(percentile_rank(own, rand_ok), 3) if own is not None else None,
        }
    return out


def baseline_strategy(spec: OptimizerSpec, horizon: str) -> StrategyConfig:
    """What the chosen model is compared with: the champion's own rules (Autopilot), else the
    default rules for the horizon; either with this run's costs and cash."""
    if spec.champion_strategy is not None:
        base = spec.champion_strategy.model_copy(
            update={"us_dividend_withholding_pct": spec.us_dividend_withholding_pct}
        )
    else:
        base = default_strategy(horizon).model_copy(
            update={"min_confidence": 0}  # like the chosen rules: the model's own rule decides
        )
    return base.model_copy(
        update={
            "commission": spec.commission,
            "slippage_bps": spec.slippage_bps,
            "fx_fee_pct": spec.fx_fee_pct,
        }
    )


def acceptance(
    checks: dict[str, Any], weights: dict[str, Any], max_trades_per_year: float | None = None
) -> list[dict[str, Any]]:
    """docs/MODEL_OPTIMIZATION.md §6, as far as this run can tell (US or TSX alone; the final
    holdout is never looked at here)."""
    v = checks.get("validation") or {}
    c2 = checks.get("validation_costs2") or {}
    chosen = weights["candidates"][weights["chosen"]]["validation"]
    rand = (checks.get("random") or {}).get("beats")
    pbo_v = (checks.get("pbo") or {}).get("pbo")
    dsr = checks.get("deflated_sharpe")

    def ge(a: Any, b: Any) -> bool | None:
        return None if a is None or b is None else bool(a >= b)

    def gt0(a: Any) -> bool | None:
        return None if a is None else bool(a > 0)

    rows = [
        (
            "Validation excess return vs the index (after costs)",
            gt0(v.get("excess_cagr")),
            v.get("excess_cagr"),
        ),
        (
            "Validation excess return vs equal-weighted stocks",
            gt0(v.get("excess_cagr_ew")),
            v.get("excess_cagr_ew"),
        ),
        (
            "Validation Sharpe at least the index's",
            ge(v.get("sharpe"), v.get("bench_sharpe")),
            v.get("sharpe"),
        ),
        ("Beats at least 95% of random portfolios", None if rand is None else rand >= 0.95, rand),
        (
            "Composite IC on validation above 0.02 with t above 2",
            None
            if chosen.get("ic") is None
            else bool(chosen["ic"] > 0.02 and (chosen.get("t") or 0) > 2),
            chosen.get("ic"),
        ),
        ("Deflated Sharpe probability at least 0.95", None if dsr is None else dsr >= 0.95, dsr),
        (
            "Probability of overfitting (PBO) below 0.2",
            None if pbo_v is None else pbo_v < 0.2,
            pbo_v,
        ),
        (
            "With costs doubled, Sharpe still at least the index's",
            ge(c2.get("sharpe"), c2.get("bench_sharpe")),
            c2.get("sharpe"),
        ),
    ]
    if max_trades_per_year is not None:
        tpy = v.get("trades_per_year")
        rows.append(
            (
                f"Validation trades a year at most {max_trades_per_year:g} (low costs)",
                None if tpy is None else bool(tpy <= max_trades_per_year),
                tpy,
            )
        )
    return [{"check": a, "passed": b, "value": c} for a, b, c in rows]
